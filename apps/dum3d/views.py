import gzip
import json
import logging
import re
from functools import wraps

from django.contrib.auth.views import redirect_to_login
from django.db import DatabaseError, transaction
from django.http import Http404, HttpResponse, JsonResponse
from django.middleware.csrf import get_token
from django.shortcuts import get_object_or_404
from django.views.decorators.http import require_http_methods, require_safe

from . import archive, live
from .models import House, HouseFile, HouseLink, HouseLook, HouseOpening, HouseVariant, HouseVersion, HouseVisit

logger = logging.getLogger(__name__)

EMPTY = """<!DOCTYPE html><html lang="cs"><meta charset="utf-8"><title>3D dům</title>
<body style="font:16px system-ui;padding:40px">Model zatím není nahraný.</body></html>"""


def _private(response, cache="private, no-cache"):
    # keep the page out of search engines and shared caches, and the secret address out of referrers
    response["X-Robots-Tag"] = "noindex, nofollow"
    response["Cache-Control"] = cache
    response["Referrer-Policy"] = "no-referrer"
    return response


# programs that open a link by themselves, e.g. to show its preview in a chat
ROBOTS = re.compile(r"bot|crawl|spider|preview|scan|facebookexternalhit|whatsapp|curl|python", re.I)


def _log_opening(request, link):
    """Note the time somebody opened the link; the owner and robots do not count."""
    agent = request.headers.get("User-Agent", "")
    if request.method != "GET" or not agent or ROBOTS.search(agent) or "prefetch" in request.headers.get("Sec-Purpose", ""):
        return
    if request.user.is_superuser:
        return
    try:
        with transaction.atomic():
            HouseOpening.objects.create(link=link)
    except DatabaseError:   # a busy database must not keep the visitor out
        logger.exception("saving an opening failed")


@require_safe
def file_view(request, token, name="index.html", shared=True):
    """The 3D house of the link and its files. No login: access is by knowing the secret link. Unknown or revoked token → 404."""
    link = get_object_or_404(HouseLink, token=token, shared=shared)
    response = _file(request, name, link.house)
    if name == "index.html":
        _log_opening(request, link)
    return response


def _file(request, name, house=House.MAIN):
    version = HouseVersion.current(house)
    if not version and name == "index.html":
        return _private(HttpResponse(EMPTY))
    file = HouseFile.objects.filter(version=version, name=name).first()
    if not file:
        raise Http404
    data, encoded = bytes(file.data), False
    if file.gzipped:
        encoded = "gzip" in request.headers.get("Accept-Encoding", "")
        data = data if encoded else gzip.decompress(data)
    response = HttpResponse(data, content_type=archive.CONTENT_TYPES[archive.extension(name)])
    if encoded:
        response["Content-Encoding"] = "gzip"
    if file.gzipped:
        response["Vary"] = "Accept-Encoding"
    # names in assets/ contain a hash of the content, so browsers never have to ask for them again
    return _private(response, "private, max-age=31536000, immutable" if name.startswith("assets/") else "private, no-cache")


@require_http_methods(["GET", "HEAD", "POST"])
def look_view(request, token, shared=True):
    """Saved colours of the house. Everybody with the link reads them, only a superuser changes them, on a shared link.

    The page is a static file without a Django template, so a superuser gets the CSRF token here.
    """
    if not HouseLink.objects.filter(token=token, house=House.MAIN, shared=shared).exists():
        raise Http404
    admin = shared and request.user.is_superuser
    if request.method == "POST":
        if not admin:
            return _private(JsonResponse({"error": "jen pro správce"}, status=403), "private, no-store")
        try:
            sent = json.loads(request.body)
        except ValueError:
            sent = None
        changes = live.clean_state(sent)
        if not changes or changes != sent or len(HouseLook.current().keys() | changes.keys()) > live.MAX_KEYS:
            return _private(JsonResponse({"error": "neplatné barvy"}, status=400), "private, no-store")
        HouseLook.change(changes, request.user)
    data = {"look": HouseLook.current(), "admin": admin}
    if admin:
        data["csrf"] = get_token(request)
    return _private(JsonResponse(data), "private, no-store")


PLACE = re.compile(r"[a-z0-9.]{1,16}")
IMAGE = re.compile(r"data:image/jpeg;base64,[A-Za-z0-9+/]+={0,2}")
MAX_IMAGE = 60_000


def _variant_values(sent):
    """Checked fields of a sent variant, or None. Only the fields that were sent are returned."""
    values = {}
    if "name" in sent:
        values["name"] = live.clean_text(sent["name"], 40)
        if not values["name"]:
            return None
    if "note" in sent:
        values["note"] = live.clean_text(sent["note"], 200)
    if "place" in sent:
        if not isinstance(sent["place"], str) or not PLACE.fullmatch(sent["place"]):
            return None
        values["place"] = sent["place"]
    if "state" in sent:
        values["state"] = live.clean_state(sent["state"])
        if not values["state"] or values["state"] != sent["state"] or len(values["state"]) > live.MAX_KEYS:
            return None
    if "view" in sent:
        values["view"] = live.clean_numbers(sent["view"], 5)
    if "image" in sent:
        image = sent["image"]
        if not isinstance(image, str) or len(image) > MAX_IMAGE or (image and not IMAGE.fullmatch(image)):
            return None
        values["image"] = image
    return values


@require_http_methods(["GET", "HEAD", "POST"])
def variants_view(request, token):
    """Saved variants. Everybody with the link reads them; a superuser adds, changes ("id") and deletes ("delete") them."""
    if not HouseLink.objects.filter(token=token, house=House.MAIN, shared=True).exists():
        raise Http404
    saved = None
    if request.method == "POST":
        if not request.user.is_superuser:
            return _private(JsonResponse({"error": "jen pro správce"}, status=403), "private, no-store")
        try:
            sent = json.loads(request.body)
        except ValueError:
            sent = None
        pk = sent.get("id") if isinstance(sent, dict) else None
        values = _variant_values(sent) if isinstance(sent, dict) else None
        if values is None or (pk is not None and type(pk) is not int):
            return _private(JsonResponse({"error": "neplatná varianta"}, status=400), "private, no-store")
        if pk is None:
            if not {"name", "place", "state"} <= values.keys() or HouseVariant.objects.count() >= HouseVariant.MAX_COUNT:
                return _private(JsonResponse({"error": "neplatná varianta"}, status=400), "private, no-store")
            saved = HouseVariant.objects.create(**values, updated_by=request.user).pk
        elif sent.get("delete") is True:
            HouseVariant.objects.filter(pk=pk).delete()
        else:
            variant = get_object_or_404(HouseVariant, pk=pk)
            for key, value in values.items():
                setattr(variant, key, value)
            variant.updated_by = request.user
            variant.save()
            saved = pk
    data = {"variants": [v.public() for v in HouseVariant.objects.all()], "saved": saved}
    return _private(JsonResponse(data), "private, no-store")


def superuser_only(view):
    """Anonymous visitors are sent to log in, everybody else gets 404, so the page does not even reveal the visit exists."""

    @wraps(view)
    def wrapper(request, *args, **kwargs):
        if not request.user.is_authenticated:
            return redirect_to_login(request.get_full_path())
        if not request.user.is_superuser:
            raise Http404
        return view(request, *args, **kwargs)

    return wrapper


@require_safe
@superuser_only
def replay_view(request, pk, name="index.html"):
    """The same 3D page under the address of a visit; the page sees the address and plays the recording."""
    get_object_or_404(HouseVisit, pk=pk)
    return _file(request, name)


@require_safe
@superuser_only
def replay_data_view(request, pk):
    visit = get_object_or_404(HouseVisit, pk=pk)
    lines = [gzip.decompress(part.data).decode() for part in visit.parts.all()]
    head = {"name": visit.name, "started": visit.started_at.isoformat(), "seconds": visit.seconds}
    body = f'{{"visit":{json.dumps(head)},"events":[{",".join(chr(10).join(lines).splitlines())}]}}'
    response = HttpResponse(gzip.compress(body.encode(), 5), content_type="application/json")
    response["Content-Encoding"] = "gzip"
    return _private(response, "private, no-store")
