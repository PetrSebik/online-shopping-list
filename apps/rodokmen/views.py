from pathlib import Path

from django.http import FileResponse, Http404, HttpResponse

from . import tree
from .models import ShareLink, TreeVersion

# Animated timeline page of the Šebík family (copied unchanged from the rodokmen project, folder osa/).
OSA_DIR = Path(__file__).resolve().parent / "osa"

EMPTY = """<!DOCTYPE html><html lang="cs"><meta charset="utf-8"><title>Rodokmen</title>
<body style="font:16px system-ui;padding:40px">Rodokmen zatím není nahraný.</body></html>"""


# Only the Šebík tree has the animated timeline (osa/).
TIMELINE_TREE = "sebik"


def _link(token):
    # No login: access is by knowing the secret link. Unknown or revoked token → 404.
    link = ShareLink.objects.filter(token=token).first()
    if not link:
        raise Http404
    return link


def _check_timeline(token):
    if _link(token).tree != TIMELINE_TREE:
        raise Http404


def _current_data(link):
    version = TreeVersion.current(link.tree)
    return version.data if version else None


def _private(response):
    # keep the page out of search engines and shared caches
    response["X-Robots-Tag"] = "noindex, nofollow"
    response["Cache-Control"] = "private, no-cache"
    response["Referrer-Policy"] = "no-referrer"
    return response


def tree_view(request, token):
    link = _link(token)
    data = _current_data(link)
    html = tree.render_html(data, timeline=link.tree == TIMELINE_TREE) if data else EMPTY
    return _private(HttpResponse(html))


def public_tree_view(request):
    """Public page /sebikove/: the historical Šebík family tree, no token needed.

    Built from the same uploaded data, but reduced to the family view (no root, no living people,
    no other lines) and without links to the private tree or the timeline.
    """
    version = TreeVersion.current("sebik")
    html = tree.render_public_html(version.data) if version else None
    response = HttpResponse(html or EMPTY)
    response["Cache-Control"] = "public, max-age=300"
    response["Referrer-Policy"] = "no-referrer"
    return response


def gedcom_view(request, token):
    data = _current_data(_link(token))
    if not data:
        raise Http404
    response = HttpResponse(tree.render_gedcom(data), content_type="text/plain; charset=utf-8")
    response["Content-Disposition"] = 'attachment; filename="rodokmen.ged"'
    return _private(response)


def timeline_view(request, token):
    _check_timeline(token)
    return _private(HttpResponse((OSA_DIR / "index.html").read_text(encoding="utf-8")))


def timeline_image_view(request, token, name):
    _check_timeline(token)
    # only plain file names that exist in osa/img – no paths
    images = {p.name: p for p in (OSA_DIR / "img").glob("*.jpg")}
    if name not in images:
        raise Http404
    response = _private(FileResponse(images[name].open("rb"), content_type="image/jpeg"))
    response["Cache-Control"] = "private, max-age=86400"
    return response
