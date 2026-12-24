"""Shared walks: people with the same link see each other and share one state of the house.

Runs as its own process (`manage.py dum3d_live`), because gunicorn/WSGI cannot hold open connections. The state of the
house is kept in memory only. Every visit is recorded (recorder.py) and can be replayed in the admin.

Messages are JSON objects with the type in "t":
  client → server
    {"t": "hello", "name": "Petr"}                      first message
    {"t": "p", "p": [x, y, z, yaw, pitch], "m": [x, y, z] | null}   position and the spot the person points at
    {"t": "s", "s": {key: value}}                       changed parts of the house
    {"t": "v", "v": [fov, from above 0/1, camera x, y, z, target x, y, z]}   only recorded, others do not get it
  server → client
    {"t": "welcome", "id", "fresh", "state", "people": [...]}   fresh = nobody has changed or kept this house yet
    {"t": "join", "who": {...}}, {"t": "leave", "id"}
    {"t": "p", "l": {id: [position, mark]}}             positions that changed since the last tick
    {"t": "s", "from": id, "s": {...}}                  sent to everybody including the author, so all agree on the order
The server does not know what the keys mean, it only limits their shape; the page checks the values.
"""

import asyncio
import json
import math
import re
import time
from dataclasses import dataclass, field
from urllib.parse import urlsplit

from websockets.asyncio.server import broadcast
from websockets.exceptions import ConnectionClosed

from .recorder import Recorder

PATH = re.compile(r"^/dum/([0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12})/live$")
KEY = re.compile(r"^[a-z0-9]{1,16}(\.[A-Za-z0-9_.\-]{1,20})?$")
COLORS = ["#e4572e", "#2e86de", "#f2b705", "#8e44ad", "#17a589", "#e84393", "#7f8c1f", "#5d6d7e"]
MAX_PEOPLE = 5           # at once on the whole server (a Raspberry Pi), all links together
MAX_KEYS = 300
MAX_MESSAGE = 16 * 1024
MESSAGES_PER_SECOND = 60
TICK = 1 / 15
KEEP_EMPTY = 3600        # seconds an abandoned house keeps its state
SAVE_EVERY = 20          # seconds between saving recordings
RECHECK_LINKS = 60       # seconds; people are disconnected when their link is deleted


def clean_name(value):
    name = " ".join("".join(c if c.isprintable() else " " for c in value).split())[:20] if isinstance(value, str) else ""
    return name or "Host"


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
    recorder: Recorder | None = None

    def public(self):
        return {"id": self.id, "name": self.name, "color": self.color, "p": self.position, "m": self.mark}


@dataclass(eq=False)
class Room:
    state: dict = field(default_factory=dict)
    people: dict = field(default_factory=dict)
    empty_since: float = 0

    def record(self, *event, skip=None):
        for person in self.people.values():
            if person is not skip and person.recorder:
                person.recorder.add(*event)

    def send(self, message, skip=None):
        broadcast([p.socket for p in self.people.values() if p is not skip], json.dumps(message, separators=(",", ":")))


class Server:
    """`link_exists` is an async function token → bool.

    `start_visit(token, name)` → id and `save_part` (see Recorder) are async functions that store the recordings.
    """

    def __init__(self, link_exists, start_visit, save_part):
        self.link_exists, self.start_visit, self.save_part = link_exists, start_visit, save_part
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
            if sum(len(r.people) for r in self.rooms.values()) >= MAX_PEOPLE:
                await socket.close(4003, "full")
                return
            fresh = token not in self.rooms
            room = self.rooms.setdefault(token, Room())
            self.last_id += 1
            used = [p.color for p in room.people.values()]
            person = Person(self.last_id, name, min(COLORS, key=used.count), socket)
            welcome = {"t": "welcome", "id": person.id, "color": person.color, "fresh": fresh, "state": room.state,
                       "people": [p.public() for p in room.people.values()]}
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
                room.empty_since = time.monotonic()
                await self.save(person)

    async def save(self, person):
        if person.recorder and person.recorder.visit_id:
            await person.recorder.flush()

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

    def forget_abandoned(self):
        now = time.monotonic()
        for token in [t for t, r in self.rooms.items() if not r.people and now - r.empty_since > KEEP_EMPTY]:
            del self.rooms[token]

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
                self.forget_abandoned()
                await self.close_deleted_links()
