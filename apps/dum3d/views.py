import gzip

from django.http import Http404, HttpResponse
from django.views.decorators.http import require_safe

from . import archive
from .models import HouseFile, HouseLink, HouseVersion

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
