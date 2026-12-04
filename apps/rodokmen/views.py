from django.http import Http404, HttpResponse

from . import tree
from .models import ShareLink, TreeVersion

EMPTY = """<!DOCTYPE html><html lang="cs"><meta charset="utf-8"><title>Rodokmen</title>
<body style="font:16px system-ui;padding:40px">Rodokmen zatím není nahraný.</body></html>"""


def _current_data(token):
    # No login: access is by knowing the secret link. Unknown or revoked token → 404.
    if not ShareLink.objects.filter(token=token).exists():
        raise Http404
    version = TreeVersion.current()
    return version.data if version else None


def _private(response):
    # keep the page out of search engines and shared caches
    response["X-Robots-Tag"] = "noindex, nofollow"
    response["Cache-Control"] = "private, no-cache"
    response["Referrer-Policy"] = "no-referrer"
    return response


def tree_view(request, token):
    data = _current_data(token)
    return _private(HttpResponse(tree.render_html(data) if data else EMPTY))


def gedcom_view(request, token):
    data = _current_data(token)
    if not data:
        raise Http404
    response = HttpResponse(tree.render_gedcom(data), content_type="text/plain; charset=utf-8")
    response["Content-Disposition"] = 'attachment; filename="rodokmen.ged"'
    return _private(response)
