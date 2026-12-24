"""Recording of one visit, so the owner can replay it from the visitor's point of view (admin → Návštěvy).

A recording is a list of events [seconds since the start, kind, ...]:
  "start", {state, people, color}   what the visitor found in the house
  "me", position, mark              the visitor moved or pointed at something
  "view", [...]                     field of view and the camera when looking from above
  "others", {id: [position, mark]}  other people in the house moved
  "join", {...} / "leave", id       other people came or left
  "chat", {id, name, color, text, note}   somebody wrote a message (note: changed something), the visitor included
  "s", {key: value}                 the house changed, no matter who did it
"""

import asyncio
import gzip
import json
import logging
import time

logger = logging.getLogger(__name__)
MAX_BYTES = 40 * 1024 * 1024     # of JSON in one visit (many hours of walking)


class Recorder:
    """Collects events in memory; `save(visit_id, number, data, seconds)` is an async function storing one part."""

    def __init__(self, visit_id, save):
        self.visit_id, self.save = visit_id, save
        self.started = time.monotonic()
        self.lines, self.size, self.number = [], 0, 0
        self.lock = asyncio.Lock()

    @property
    def seconds(self):
        return round(time.monotonic() - self.started, 2)

    def add(self, *event):
        if self.size > MAX_BYTES:
            return
        line = json.dumps([self.seconds, *event], separators=(",", ":"))
        self.size += len(line)
        self.lines.append(line)

    async def flush(self):
        async with self.lock:
            lines, self.lines = self.lines, []
            try:
                await self.save(self.visit_id, self.number, gzip.compress("\n".join(lines).encode()) if lines else None,
                                self.seconds)
                self.number += bool(lines)
            except Exception:   # a busy database must not break the walk; the events wait for the next flush
                logger.exception("saving a visit failed")
                self.lines = lines + self.lines
