import asyncio
import logging
import signal

from asgiref.sync import sync_to_async
from django.core.management.base import BaseCommand
from django.db import DatabaseError, close_old_connections
from websockets.asyncio.server import serve

from apps.dum3d import live
from apps.dum3d.models import House, HouseLink, HouseLook, HouseMessage, HouseVisit

logger = logging.getLogger(__name__)
known = set()


@sync_to_async
def link_exists(token):
    close_old_connections()
    try:
        exists = HouseLink.objects.filter(token=token, house=House.MAIN, shared=True).exists()
    except DatabaseError:   # e.g. locked during a migration: keep running walks, refuse unknown links
        logger.exception("link check failed")
        return token in known
    (known.add if exists else known.discard)(token)
    return exists


@sync_to_async
def load_look():
    close_old_connections()
    try:
        return live.clean_state(HouseLook.current())
    except DatabaseError:   # the walk starts with the original colours
        logger.exception("loading the look failed")
        return {}


@sync_to_async
def start_visit(token, name):
    close_old_connections()
    try:
        return HouseVisit.objects.create(link=HouseLink.objects.filter(token=token).first(), name=name).pk
    except DatabaseError:   # the walk goes on, only without a recording
        logger.exception("starting a visit failed")
        return None


@sync_to_async
def save_part(visit_id, number, data, seconds):
    close_old_connections()
    HouseVisit.objects.filter(pk=visit_id).update(seconds=seconds)
    # the visit may have been deleted in the admin while it was going on
    if data and HouseVisit.objects.filter(pk=visit_id).exists():
        HouseVisit(pk=visit_id).parts.create(number=number, data=data)


@sync_to_async
def save_chat(visit_id, messages):
    close_old_connections()
    visit = HouseVisit.objects.filter(pk=visit_id).select_related("link").first()
    if visit:   # it may have been deleted in the admin while it was going on
        HouseMessage.objects.bulk_create(
            HouseMessage(link=visit.link, visit=visit, name=visit.name, written_at=at, is_note=note, text=text)
            for at, note, text in messages
        )


class Command(BaseCommand):
    help = "WebSocket server of shared walks through the 3D house (nginx sends /dum/<token>/live here)."

    def add_arguments(self, parser):
        parser.add_argument("--host", default="127.0.0.1")
        parser.add_argument("--port", type=int, default=8001)

    def handle(self, *args, **options):
        asyncio.run(self.serve(options["host"], options["port"]))

    async def serve(self, host, port):
        stop = asyncio.Event()
        for name in (signal.SIGTERM, signal.SIGINT):
            asyncio.get_running_loop().add_signal_handler(name, stop.set)
        server = live.Server(link_exists, load_look, start_visit, save_part, save_chat)
        # leaving the block disconnects everybody, which also saves their recordings
        async with serve(server.handle, host, port, process_request=server.check_request,
                         max_size=live.MAX_MESSAGE, close_timeout=2):
            self.stdout.write(f"listening on {host}:{port}")
            work = asyncio.create_task(server.run())
            await asyncio.wait([work, asyncio.create_task(stop.wait())], return_when=asyncio.FIRST_COMPLETED)
            if work.done():
                work.result()   # a bug: end with the error, systemd starts the server again
            work.cancel()
