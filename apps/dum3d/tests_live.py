import asyncio
import gzip
import json
import uuid
from contextlib import asynccontextmanager
from unittest import mock

from django.test import SimpleTestCase
from websockets.asyncio.client import connect
from websockets.asyncio.server import serve
from websockets.exceptions import ConnectionClosed, InvalidStatus

from . import live
from .recorder import Recorder

TOKEN, OTHER = str(uuid.uuid4()), str(uuid.uuid4())


class LiveTests(SimpleTestCase):
    def setUp(self):
        self.links = {TOKEN, OTHER}
        self.visits = []
        self.look = {}
        self.chat, self.chat_fails = [], 0

    @asynccontextmanager
    async def running(self):
        async def link_exists(token):
            return token in self.links

        async def load_look():
            return self.look

        async def start_visit(token, name):
            self.visits.append((token, name, []))
            return len(self.visits)

        async def save_part(visit_id, number, data, seconds):
            events = self.visits[visit_id - 1][2]
            if data:
                events += [json.loads(line) for line in gzip.decompress(data).decode().splitlines()]

        async def save_chat(visit_id, messages):
            if self.chat_fails:
                self.chat_fails -= 1
                raise OSError("busy")
            self.chat += [(self.visits[visit_id - 1][1], note, text) for _, note, text in messages]

        self.server = live.Server(link_exists, load_look, start_visit, save_part, save_chat)
        async with serve(self.server.handle, "127.0.0.1", 0, process_request=self.server.check_request,
                         max_size=live.MAX_MESSAGE, close_timeout=2) as s:
            self.port = s.sockets[0].getsockname()[1]
            work = asyncio.create_task(self.server.run())
            yield
            work.cancel()

    def url(self, token=TOKEN):
        return f"ws://127.0.0.1:{self.port}/dum/{token}/live"

    async def join(self, name, token=TOKEN):
        ws = await connect(self.url(token))
        await self.send(ws, t="hello", name=name)
        return ws, await self.get(ws, "welcome")

    async def send(self, ws, **message):
        await ws.send(json.dumps(message))

    async def get(self, ws, kind):
        async with asyncio.timeout(3):
            while (message := json.loads(await ws.recv()))["t"] != kind:
                pass
            return message

    async def test_two_people_see_each_other_and_share_the_house(self):
        async with self.running():
            a, wa = await self.join("  Petr\n ")
            self.assertTrue(wa["fresh"])
            await self.send(a, t="s", s={"dvere.D1": 1, "hour": 21.5, "fire": True})
            await self.get(a, "s")
            await self.send(a, t="p", p=[1, 2, 1.6, 0.5, 0], m=[3, 1, 2])
            await self.get(a, "p")
            b, wb = await self.join("Bratr")
            self.assertFalse(wb["fresh"])
            self.assertEqual(wb["state"], {"dvere.D1": 1, "hour": 21.5, "fire": True})
            self.assertEqual((wb["people"][0]["name"], wb["people"][0]["p"]), ("Petr", [1, 2, 1.6, 0.5, 0]))
            self.assertEqual((await self.get(a, "join"))["who"]["name"], "Bratr")
            self.assertNotEqual(wa["color"], wb["color"])
            await self.send(b, t="s", s={"dvere.D1": 0})
            # the author gets the change too: everybody applies changes in the same order
            for ws in (a, b):
                self.assertEqual(await self.get(ws, "s"), {"t": "s", "from": wb["id"], "s": {"dvere.D1": 0}})
            await self.send(b, t="p", p=[5, 6, 1.6, 0, 0], m=None)
            self.assertEqual((await self.get(a, "p"))["l"], {str(wb["id"]): [[5, 6, 1.6, 0, 0], None]})
            await b.close()
            self.assertEqual((await self.get(a, "leave"))["id"], wb["id"])
            await a.close()

    async def test_links_do_not_mix(self):
        async with self.running():
            a, _ = await self.join("A")
            await self.send(a, t="s", s={"fire": True})
            await self.get(a, "s")
            b, welcome = await self.join("B", OTHER)
            self.assertEqual((welcome["state"], welcome["people"], welcome["fresh"]), ({}, [], True))
            await a.close()
            await b.close()

    async def test_new_walk_starts_with_saved_colours_and_forgets_visitors(self):
        self.look = {"terasa": 3}
        async with self.running():
            a, wa = await self.join("A")
            self.assertEqual((wa["state"], wa["fresh"]), ({"terasa": 3}, True))
            await self.send(a, t="s", s={"terasa": 1, "fire": True})
            await self.get(a, "s")
            b, wb = await self.join("B")
            await a.close()   # the walk goes on as long as somebody is there
            await self.get(b, "leave")
            a, wa = await self.join("A")
            self.assertEqual((wa["state"], wa["fresh"]), ({"terasa": 1, "fire": True}, False))
            await a.close()
            await b.close()
            async with asyncio.timeout(3):
                while self.server.rooms:
                    await asyncio.sleep(0.01)
            c, welcome = await self.join("A")
            self.assertEqual((welcome["state"], welcome["fresh"]), ({"terasa": 3}, True))
            self.assertEqual(self.look, {"terasa": 3})
            await c.close()

    async def test_unknown_link_and_foreign_site_are_refused(self):
        async with self.running():
            for kwargs in ({"uri": self.url(uuid.uuid4())}, {"uri": self.url(), "origin": "https://example.org"},
                           {"uri": f"ws://127.0.0.1:{self.port}/"}):
                with self.assertRaises(InvalidStatus) as e:
                    await connect(**kwargs)
                self.assertEqual(e.exception.response.status_code, 404)
            async with connect(self.url(), origin=f"http://127.0.0.1:{self.port}"):
                pass

    async def test_deleted_link_disconnects(self):
        async with self.running():
            a, _ = await self.join("A")
            self.links.discard(TOKEN)
            await self.server.close_deleted_links()
            with self.assertRaises(ConnectionClosed) as e:
                await self.get(a, "nothing")
            self.assertEqual(e.exception.rcvd.code, 4004)

    async def test_nonsense_is_ignored(self):
        async with self.running():
            a, _ = await self.join({"x": 1})
            await self.send(a, t="p", p=["a"] * 5)
            await self.send(a, t="p", p=[1e9, 0, 0, 0, 0])
            await self.send(a, t="s", s={"<b>": 1, "ok": "text", "x" * 50: 1, "obj": {}, "fire": True})
            self.assertEqual((await self.get(a, "s"))["s"], {"fire": True})
            self.assertEqual([p.name for p in self.server.rooms[TOKEN].people.values()], ["Host"])
            await a.send("not json")
            with self.assertRaises(ConnectionClosed):
                await self.get(a, "nothing")

    async def test_limits(self):
        async with self.running():
            with mock.patch.object(live, "MAX_PEOPLE", 1):
                a, _ = await self.join("A")
                with self.assertRaises(ConnectionClosed) as e:
                    await self.join("B", OTHER)   # the limit is common for all links
                self.assertEqual(e.exception.rcvd.code, 4003)
                self.assertEqual(len(self.server.rooms[TOKEN].people), 1)
            with self.assertRaises(ConnectionClosed) as e:
                for _ in range(live.MESSAGES_PER_SECOND * 2 + 5):
                    await self.send(a, t="s", s={"fire": True})
                await self.get(a, "nothing")
            self.assertEqual(e.exception.rcvd.code, 4008)

    async def test_visit_is_recorded_from_the_visitors_view(self):
        async with self.running():
            a, _ = await self.join("A")
            await self.send(a, t="s", s={"fire": True})
            await self.get(a, "s")
            b, wb = await self.join("B")
            await self.send(b, t="v", v=[68, 0, 0, 0, 0, 0, 0, 0])
            await self.send(b, t="p", p=[1, 2, 1.6, 0, 0], m=None)
            await self.get(a, "p")
            await self.send(b, t="s", s={"dvere.D1": 1})
            await self.get(a, "s")
            await self.get(b, "p")   # own position
            await self.send(a, t="p", p=[3, 4, 1.6, 0, 0], m=[1, 1, 1])
            await self.get(b, "p")
            await a.close()
            await self.get(b, "leave")
            await b.close()
            while self.server.rooms or not self.visits[1][2]:
                await asyncio.sleep(0.01)
        token, name, events = self.visits[1]
        self.assertEqual((token, name), (TOKEN, "B"))
        self.assertEqual([e[1] for e in events], ["start", "view", "me", "s", "others", "leave"])
        self.assertEqual(events[0][2]["state"], {"fire": True})
        self.assertEqual(events[0][2]["people"][0]["name"], "A")
        self.assertEqual(events[4][2], {str(wb["id"] - 1): [[3, 4, 1.6, 0, 0], [1, 1, 1]]})
        self.assertEqual([e[1] for e in self.visits[0][2]][:3], ["start", "s", "join"])

    async def test_chat_reaches_everybody_and_newcomers_get_history(self):
        async with self.running():
            a, wa = await self.join("Petr")
            self.assertEqual(wa["chat"], [])
            b, _ = await self.join("Bratr")
            other, _ = await self.join("Cizí", OTHER)
            await self.send(a, t="c", text="  <b>Ahoj</b>\n tady 👍 ")
            for ws in (a, b):
                said = await self.get(ws, "c")
                self.assertEqual((said["id"], said["name"], said["text"]), (wa["id"], "Petr", "<b>Ahoj</b> tady 👍"))
            c, wc = await self.join("Nový")
            age, said = wc["chat"][0]
            self.assertEqual((len(wc["chat"]), said["text"]), (1, "<b>Ahoj</b> tady 👍"))
            self.assertLess(age, 3)
            _, wo = await self.join("Druhý cizí", OTHER)
            self.assertEqual(wo["chat"], [])
            await b.close()
            await a.close()
            await self.get(c, "leave")
        for name, _, events in ((v[1], v[0], v[2]) for v in self.visits if v[1] in ("Petr", "Bratr")):
            self.assertEqual([e[2]["text"] for e in events if e[1] == "chat"], ["<b>Ahoj</b> tady 👍"], name)

    async def test_chat_limits(self):
        with mock.patch.object(live, "MESSAGES_PER_SECOND", 1000):
            async with self.running():
                a, _ = await self.join("Petr")
                for bad in (None, 5, "", " \n ", ["x"]):
                    await self.send(a, t="c", text=bad)
                await self.send(a, t="c", text="x" * 1000)
                self.assertEqual(len((await self.get(a, "c"))["text"]), live.MAX_CHAT_TEXT)
                for i in range(live.CHAT_PER_MINUTE + 20):
                    await self.send(a, t="c", text=str(i))
                await self.send(a, t="s", s={"fire": True})
                await self.get(a, "s")
                self.assertEqual(len(self.server.rooms[TOKEN].chat), live.CHAT_PER_MINUTE)
                await self.send(a, t="c", text="Koberec → Terakota", note=True)     # has its own limit
                said = await self.get(a, "c")
                self.assertEqual((said["text"], said["note"]), ("Koberec → Terakota", True))

    async def test_chat_is_stored_even_after_a_failed_save(self):
        self.chat_fails = 1
        with mock.patch.object(live, "SAVE_EVERY", 0.2), self.assertLogs("apps.dum3d.live", "ERROR"):
            async with self.running():
                a, _ = await self.join("Petr")
                await self.send(a, t="c", text="Ahoj")
                await self.send(a, t="c", text="Koberec → Terakota", note=True)
                await asyncio.sleep(0.8)
                self.assertEqual(self.chat, [("Petr", False, "Ahoj"), ("Petr", True, "Koberec → Terakota")])
                await self.send(a, t="c", text="Čau")
                await self.get(a, "c")
                await a.close()
                await asyncio.sleep(0.3)
        self.assertEqual(self.chat[2:], [("Petr", False, "Čau")])

    async def test_failed_save_is_retried(self):
        calls = []

        async def save(visit_id, number, data, seconds):
            calls.append(number)
            if len(calls) == 1:
                raise OSError("database is locked")

        recorder = Recorder(1, save)
        recorder.add("me", [1], None)
        with self.assertLogs("apps.dum3d.recorder", "ERROR"):
            await recorder.flush()
        await recorder.flush()
        self.assertEqual((calls, recorder.lines, recorder.number), ([0, 0], [], 1))
