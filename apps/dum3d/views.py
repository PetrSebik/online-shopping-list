import gzip
import json
from functools import wraps

from django.contrib.auth.views import redirect_to_login
from django.http import Http404, HttpResponse, JsonResponse
from django.middleware.csrf import get_token
from django.shortcuts import get_object_or_404
from django.views.decorators.http import require_http_methods, require_safe

from . import archive, live
from .models import HouseFile, HouseLink, HouseLook, HouseVersion, HouseVisit

EMPTY = """<!DOCTYPE html><html lang="cs"><meta charset="utf-8"><title>3D dům</title>
<body style="font:16px system-ui;padding:40px">Model zatím není nahraný.</body></html>"""


def _private(response, cache="private, no-cache"):
    # keep the page out of search engines and shared caches, and the secret address out of referrers
    response["X-Robots-Tag"] = "noindex, nofollow"
    response["Cache-Control"] = cache
    response["Referrer-Policy"] = "no-referrer"
    return response


@require_safe
def file_view(request, token, name="index.html"):
    """The 3D walk and its files. No login: access is by knowing the secret link. Unknown or revoked token → 404."""
    if not HouseLink.objects.filter(token=token).exists():
        raise Http404
    return _file(request, name)


def _file(request, name):
    version = HouseVersion.current()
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
def look_view(request, token):
    """Saved colours of the house. Everybody with the link reads them, only a superuser changes them.

    The page is a static file without a Django template, so a superuser gets the CSRF token here.
    """
    if not HouseLink.objects.filter(token=token).exists():
        raise Http404
    admin = request.user.is_superuser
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
