"""Shared walks: people with the same link see each other and share one state of the house.

Runs as its own process (`manage.py dum3d_live`), because gunicorn/WSGI cannot hold open connections. The state of the
house is kept in memory only, until the last person leaves, and so is the chat shown
to the people (all of it is also stored for the admin); a new walk starts with the colours the owner saved
(HouseLook). Every visit is recorded (recorder.py) and can be replayed in the admin.

Messages are JSON objects with the type in "t":
  client → server
    {"t": "hello", "name": "Petr"}                      first message
    {"t": "p", "p": [x, y, z, yaw, pitch], "m": [x, y, z] | null}   position and the spot the person points at
    {"t": "s", "s": {key: value}}                       changed parts of the house
    {"t": "c", "text": "...", "note": true}             chat message; note = the page describes what the person changed
    {"t": "v", "v": [fov, from above 0/1, camera x, y, z, target x, y, z]}   only recorded, others do not get it
  server → client
    {"t": "welcome", "id", "fresh", "state", "people": [...], "chat": [[age in seconds, message], ...]}
                                                        fresh = first person, the state holds only the saved colours
    {"t": "join", "who": {...}}, {"t": "leave", "id"}
    {"t": "p", "l": {id: [position, mark]}}             positions that changed since the last tick
    {"t": "s", "from": id, "s": {...}}                  sent to everybody including the author, so all agree on the order
    {"t": "c", "id", "name", "color", "text", "note"}   chat message, also sent to its author
The server does not know what the keys mean, it only limits their shape; the page checks the values.
"""

import asyncio
import json
import logging
import math
import re
import time
from collections import deque
from dataclasses import dataclass, field
from datetime import UTC, datetime
from urllib.parse import urlsplit

from websockets.asyncio.server import broadcast
from websockets.exceptions import ConnectionClosed

from .recorder import Recorder

logger = logging.getLogger(__name__)
PATH = re.compile(r"^/dum/([0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12})/live$")
KEY = re.compile(r"^[a-z0-9]{1,16}(\.[A-Za-z0-9_.\-]{1,20})?$")
COLORS = ["#e4572e", "#2e86de", "#f2b705", "#8e44ad", "#17a589", "#e84393", "#7f8c1f", "#5d6d7e"]
MAX_PEOPLE = 5           # at once on the whole server (a Raspberry Pi), all links together
MAX_KEYS = 600           # the whole house has about 460
MAX_MESSAGE = 16 * 1024
MAX_CHAT_TEXT = 300
MAX_CHAT_HISTORY = 200
CHAT_PER_MINUTE = 40     # per person, more is ignored; notes are counted separately
MESSAGES_PER_SECOND = 60
TICK = 1 / 15
SAVE_EVERY = 20          # seconds between saving recordings
RECHECK_LINKS = 60       # seconds; people are disconnected when their link is deleted


def clean_text(value, length):
    if not isinstance(value, str):
        return ""
    return " ".join("".join(c if c.isprintable() or c == "\u200d" else " " for c in value).split())[:length]


def clean_name(value):
    return clean_text(value, 20) or "Host"


def clean_numbers(value, count):
    if not isinstance(value, list) or len(value) != count:
        return None
    if not all(type(v) in (int, float) and math.isfinite(v) and abs(v) < 1000 for v in value):
        return None
    return [round(v, 3) for v in value]


def clean_state(value):
    if not isinstance(value, dict):
        return {}
    return {
        k: v for k, v in value.items()
        if KEY.match(k) and (type(v) is bool or (type(v) in (int, float) and math.isfinite(v) and abs(v) < 1000))
    }


@dataclass(eq=False)
class Person:
    id: int
    name: str
    color: str
    socket: object
    position: list | None = None
    mark: list | None = None
    moved: bool = False
    chat_times: deque = field(default_factory=lambda: deque(maxlen=CHAT_PER_MINUTE))
    note_times: deque = field(default_factory=lambda: deque(maxlen=CHAT_PER_MINUTE))
    recorder: Recorder | None = None
    unsaved: list = field(default_factory=list)   # chat: (datetime, is note, text)

    def public(self):
        return {"id": self.id, "name": self.name, "color": self.color, "p": self.position, "m": self.mark}


@dataclass(eq=False)
class Room:
    state: dict = field(default_factory=dict)
    people: dict = field(default_factory=dict)
    chat: deque = field(default_factory=lambda: deque(maxlen=MAX_CHAT_HISTORY))   # (time, message)

    def record(self, *event, skip=None):
        for person in self.people.values():
            if person is not skip and person.recorder:
                person.recorder.add(*event)

    def send(self, message, skip=None):
        broadcast([p.socket for p in self.people.values() if p is not skip], json.dumps(message, separators=(",", ":")))


class Server:
    """`link_exists` is an async function token → bool, `load_look` an async function → state a new walk starts with.

    `start_visit(token, name)` → id and `save_part` (see Recorder) are async functions that store the recordings,
    `save_chat(visit_id, [(datetime, is note, text), ...])` stores what the visitor wrote and changed.
    """

    def __init__(self, link_exists, load_look, start_visit, save_part, save_chat):
        self.link_exists, self.load_look = link_exists, load_look
        self.start_visit, self.save_part, self.save_chat = start_visit, save_part, save_chat
        self.rooms = {}
        self.last_id = 0

    async def check_request(self, connection, request):
        """Reject unknown links and pages from other sites before the connection is opened."""
        match = PATH.match(request.path)
        origin = request.headers.get("Origin")
        if not match or (origin and urlsplit(origin).netloc != request.headers.get("Host")):
            return connection.respond(404, "Not found\n")
        if not await self.link_exists(match[1]):
            return connection.respond(404, "Not found\n")
        return None

    async def handle(self, socket):
        token = PATH.match(socket.request.path)[1]
        person = room = None
        try:
            hello = json.loads(await asyncio.wait_for(socket.recv(), 10))
            if not isinstance(hello, dict) or hello.get("t") != "hello":
                return
            name = clean_name(hello.get("name"))
            look = {} if token in self.rooms else await self.load_look()
            if sum(len(r.people) for r in self.rooms.values()) >= MAX_PEOPLE:
                await socket.close(4003, "full")
                return
            fresh = token not in self.rooms
            room = self.rooms.setdefault(token, Room(state=dict(look)))
            self.last_id += 1
            used = [p.color for p in room.people.values()]
            person = Person(self.last_id, name, min(COLORS, key=used.count), socket)
            welcome = {"t": "welcome", "id": person.id, "color": person.color, "fresh": fresh, "state": room.state,
                       "people": [p.public() for p in room.people.values()],
                       "chat": [[round(time.monotonic() - at, 1), message] for at, message in room.chat]}
            room.people[person.id] = person
            # broadcast (not send) keeps the welcome ahead of anything the room sends next
            broadcast([socket], json.dumps(welcome))
            room.send({"t": "join", "who": person.public()}, skip=person)
            room.record("join", person.public(), skip=person)
            start = {k: welcome[k] for k in ("color", "people")} | {"state": dict(room.state)}
            # events are recorded from now on, the database is asked only after the visitor is let in
            person.recorder = Recorder(None, self.save_part)
            person.recorder.add("start", start)
            person.recorder.visit_id = await self.start_visit(token, name)
            window, count = time.monotonic(), 0
            async for raw in socket:
                now = time.monotonic()
                if now - window > 1:
                    window, count = now, 0
                count += 1
                if count > MESSAGES_PER_SECOND:
                    await socket.close(4008, "too fast")
                    return
                self.receive(room, person, json.loads(raw))
        except (ConnectionClosed, TimeoutError, ValueError, RecursionError):
            pass
        finally:
            if person and room.people.pop(person.id, None):
                room.send({"t": "leave", "id": person.id})
                room.record("leave", person.id)
                if not room.people and self.rooms.get(token) is room:
                    del self.rooms[token]   # changes of visitors are not kept, only the owner's saved colours
                await self.save(person)

    async def save(self, person):
        if person.recorder and person.recorder.visit_id:
            await person.recorder.flush()
            messages, person.unsaved = person.unsaved, []
            if messages:
                try:
                    await self.save_chat(person.recorder.visit_id, messages)
                except Exception:   # a busy database must not break the walk; they wait for the next save
                    logger.exception("saving the chat failed")
                    person.unsaved = messages + person.unsaved

    def receive(self, room, person, message):
        if not isinstance(message, dict):
            return
        if message.get("t") == "p":
            position = clean_numbers(message.get("p"), 5)
            if position:
                person.position, person.mark, person.moved = position, clean_numbers(message.get("m"), 3), True
                person.recorder.add("me", person.position, person.mark)
        elif message.get("t") == "v":
            view = clean_numbers(message.get("v"), 8)
            if view:
                person.recorder.add("view", view)
        elif message.get("t") == "c":
            text, now, note = clean_text(message.get("text"), MAX_CHAT_TEXT), time.monotonic(), message.get("note") is True
            times = person.note_times if note else person.chat_times
            if text and not (len(times) == CHAT_PER_MINUTE and now - times[0] < 60):
                times.append(now)
                said = {"id": person.id, "name": person.name, "color": person.color, "text": text, "note": note}
                room.chat.append((now, said))
                person.unsaved.append((datetime.now(UTC), note, text))
                room.send({"t": "c"} | said)
                room.record("chat", said)
        elif message.get("t") == "s":
            changes = clean_state(message.get("s"))
            if changes and len(room.state.keys() | changes.keys()) <= MAX_KEYS:
                room.state.update(changes)
                room.send({"t": "s", "from": person.id, "s": changes})
                room.record("s", changes)

    def send_positions(self):
        for room in self.rooms.values():
            moved = [p for p in room.people.values() if p.moved]
            if moved:
                room.send({"t": "p", "l": {p.id: [p.position, p.mark] for p in moved}})
                for person in room.people.values():
                    others = {p.id: [p.position, p.mark] for p in moved if p is not person}
                    if others and person.recorder:
                        person.recorder.add("others", others)
                for p in moved:
                    p.moved = False

    async def close_deleted_links(self):
        for token, room in list(self.rooms.items()):
            if not await self.link_exists(token):
                self.rooms.pop(token, None)
                for person in list(room.people.values()):
                    await person.socket.close(4004, "link deleted")

    async def run(self):
        """Background work; runs until cancelled."""
        checked = saved = time.monotonic()
        while True:
            await asyncio.sleep(TICK)
            self.send_positions()
            if time.monotonic() - saved > SAVE_EVERY:
                saved = time.monotonic()
                self.saving = asyncio.gather(*[self.save(p) for r in self.rooms.values() for p in r.people.values()])
            if time.monotonic() - checked > RECHECK_LINKS:
                checked = time.monotonic()
                await self.close_deleted_links()
