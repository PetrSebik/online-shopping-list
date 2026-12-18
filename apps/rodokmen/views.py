import json
import re
import secrets
from pathlib import Path

from django.core.cache import cache
from django.db.models import F
from django.http import FileResponse, Http404, HttpResponse, HttpResponseRedirect, JsonResponse
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt

from . import build, plna, tree
from .models import OutsideTreePeople, ShareLink, TimelinePage, VisitEvent, ShortLink, TreeVersion

# Animated timeline page of the Šebík family (copied unchanged from the rodokmen project, folder osa/).
OSA_DIR = Path(__file__).resolve().parent / "osa"
# Public map of the historical Šebíks (mapa-verejna.html from the rodokmen project, built by `nastroje/mapa.py --verejna`,
# copied here unchanged as mapa/index.html). Contains no living people.
MAPA_FILE = Path(__file__).resolve().parent / "mapa" / "index.html"

UVOD_FILE = Path(__file__).resolve().parent / "uvod.html"
FAKTA_FILE = Path(__file__).resolve().parent / "mapa" / "fakta.json"   # souhrnná čísla z mapy (nastroje/mapa.py --verejna)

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


def public_map_view(request):
    """Public page /sebikove/mapa/: where the historical Šebíks lived, over time. No token, no living people."""
    if not MAPA_FILE.exists():
        raise Http404
    response = HttpResponse(MAPA_FILE.read_text(encoding="utf-8"))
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
    page = TimelinePage.current()
    if page:
        return _private(HttpResponse(page.html))
    legacy = OSA_DIR / "index.html"   # local development only: the file is not in git (it names living people)
    if legacy.exists():
        return _private(HttpResponse(legacy.read_text(encoding="utf-8")))
    raise Http404


def timeline_image_view(request, token, name):
    _check_timeline(token)
    # only plain file names that exist in osa/img – no paths
    images = {p.name: p for p in (OSA_DIR / "img").glob("*.jpg")}
    if name not in images:
        raise Http404
    response = _private(FileResponse(images[name].open("rb"), content_type="image/jpeg"))
    response["Cache-Control"] = "private, max-age=86400"
    return response


# ---- short links to the public map ----
# Letters without look-alikes (no 0/o, 1/l/i); 8 of 31 → ~850 billion codes.
CODE_ALPHABET = "23456789abcdefghjkmnpqrstuvwxyz"
CODE_LEN = 8
STATE_KEYS = {"m", "r", "k", "o", "tr", "ts", "tu", "tk", "tv"}   # what the map writes after '#'
STATE_CHARS = re.compile(r"^[A-Za-z0-9_\-.,|=&%~:+]+$")
MAX_STATE = 3000
NEW_PER_HOUR = 60   # new short links one address may create per hour (opening existing ones is not limited)
BOT_WORDS = ("bot", "crawl", "spider", "preview", "facebookexternalhit", "slackbot", "whatsapp", "telegram", "curl", "python")


def _valid_state(state):
    if not isinstance(state, str) or not 3 <= len(state) <= MAX_STATE or not STATE_CHARS.match(state):
        return False
    keys = [part.split("=", 1)[0] for part in state.split("&")]
    return all(k in STATE_KEYS for k in keys) and len(keys) == len(set(keys))


def _new_code():
    while True:
        code = "".join(secrets.choice(CODE_ALPHABET) for _ in range(CODE_LEN))
        if not ShortLink.objects.filter(code=code).exists():
            return code


def _client_ip(request):
    return (request.META.get("HTTP_X_FORWARDED_FOR", "").split(",")[0].strip() or request.META.get("REMOTE_ADDR", ""))


def _short_create(request):
    origin = request.headers.get("Origin")
    if origin and origin.split("://", 1)[-1] != request.get_host():
        return JsonResponse({"error": "cizí původ"}, status=403)
    try:
        state = (json.loads(request.body.decode("utf-8")) or {}).get("s")
    except (ValueError, UnicodeDecodeError, AttributeError):
        return JsonResponse({"error": "neplatný požadavek"}, status=400)
    if not _valid_state(state):
        return JsonResponse({"error": "neplatný stav mapy"}, status=400)
    link = ShortLink.objects.filter(state=state).first()   # stejný stav = stejný kód
    if not link:
        key = "short-new:" + _client_ip(request)
        n = cache.get(key, 0)
        if n >= NEW_PER_HOUR:
            return JsonResponse({"error": "příliš mnoho odkazů, zkus to později"}, status=429)
        cache.set(key, n + 1, 3600)
        link = ShortLink.objects.create(code=_new_code(), state=state)
    return JsonResponse({"code": link.code, "url": request.build_absolute_uri(link.get_absolute_url())})


def _short_open(request, code):
    link = ShortLink.objects.filter(code=code.lower()).first()
    if not link:
        raise Http404
    ua = request.headers.get("User-Agent", "").lower()
    if request.method == "GET" and not any(w in ua for w in BOT_WORDS):   # náhledy z chatů a roboti se nepočítají
        ShortLink.objects.filter(pk=link.pk).update(hits=F("hits") + 1, last_opened_at=timezone.now())
    response = HttpResponseRedirect(link.target_url())
    response["Cache-Control"] = "no-store"
    response["Referrer-Policy"] = "no-referrer"
    response["X-Robots-Tag"] = "noindex"
    return response


@csrf_exempt
def short_view(request, code=None):
    """/sebikove/short/?<code> (or /sebikove/short/<code>/) redirects to the saved map state; POST {"s": state} makes one."""
    if request.method == "POST":
        return _short_create(request)
    code = code or (request.GET.get("k") or request.META.get("QUERY_STRING", "")).strip()
    if not re.fullmatch(r"[A-Za-z0-9]{%d}" % CODE_LEN, code or ""):
        raise Http404
    return _short_open(request, code)


def _tree_facts(data):
    """Counts from the public (historical, no living people) tree for the intro page."""
    if not data:
        return {}
    total = sum(1 for p in data.get("people", {}).values() if not p.get("hidden"))   # celá databáze včetně žijících
    public = build.public_data(data)
    if not public:
        return {"celkem": total}
    people = public.get("people", {})
    years = [y for y in (build._birth_year(p) for p in people.values()) if y]
    depth = {}

    def gen(i, seen=()):
        if i in depth:
            return depth[i]
        p = people.get(i) or {}
        ups = [gen(x, seen + (i,)) for x in (p.get("father"), p.get("mother")) if x in people and x not in seen]
        depth[i] = 1 + max(ups, default=0)
        return depth[i]

    for i in people:
        gen(i)
    return {"celkem": total, "generaci": max(depth.values(), default=0), "nejstarsi": min(years, default=None)}


def _fact(number, text, small=""):
    from django.utils.html import format_html

    return format_html('<div class="fact"><b>{}</b><span>{}</span>{}</div>', number, text,
                       format_html("<small>{}</small>", small) if small else "")


def _num(n):
    return f"{n:,}".replace(",", "\u00a0")


def public_home_view(request):
    """Public intro page /sebikove/: who runs the site, what is on it, a few numbers. Links to the map and the tree."""
    version = TreeVersion.current("sebik")
    t = _tree_facts(version.data if version else None)
    try:
        m = json.loads(FAKTA_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        m = {}
    cards = []
    if t.get("celkem"):
        cards.append(_fact(_num(t["celkem"]), "osob v databázi", "předci, příbuzní i dnes žijící"))
    if t.get("generaci", 0) > 1:
        cards.append(_fact(t["generaci"], "generací", "od nejstarší doložené osoby po dnešek"))
    if t.get("nejstarsi"):
        cards.append(_fact(t["nejstarsi"], "rok narození nejstarší doložené osoby", "podle data narození nebo křtu"))
    if m.get("nejstarsi_zminka"):
        cards.append(_fact(m["nejstarsi_zminka"], "nejstarší zmínka o jménu Šebík", f"z {m['zminek']} písemných zmínek před rokem 1700" if m.get("zminek") else ""))
    if m.get("okresu_kdy"):
        cards.append(_fact(m["okresu_kdy"], "okresů, kde Šebíkové žili nebo žijí", f"z {m.get('okresu_celkem', 77)} okresů v Česku"))
    if m.get("nositelu_2016"):
        top = f"nejvíc v okrese {m['nejvic_okres']}" if m.get("nejvic_okres") else ""
        cards.append(_fact(_num(m["nositelu_2016"]), "nositelů příjmení v Česku", f"podle MV ČR z roku 2016; {top}".strip("; ")))
    html = UVOD_FILE.read_text(encoding="utf-8").replace("{{FACTS}}", "".join(str(c) for c in cards))
    response = HttpResponse(html)
    response["Cache-Control"] = "public, max-age=300"
    response["Referrer-Policy"] = "no-referrer"
    return response


_SID_RE = re.compile(r"^[a-z0-9]{8,20}$")
_HOST_RE = re.compile(r"^[A-Za-z0-9.-]{1,100}$")
TRACK_BOTS = BOT_WORDS + ("monitor", "uptime", "headless", "lighthouse", "wget", "go-http")


@csrf_exempt
def track_view(request):
    """POST /sebikove/t/: anonymous event from a public page (see VisitEvent). Always answers 204; bad input is dropped."""
    out = HttpResponse(status=204)
    try:
        if request.method != "POST" or len(request.body) > 1000 or request.user.is_authenticated:
            return out
        if any(w in request.headers.get("User-Agent", "").lower() for w in TRACK_BOTS):
            return out
        origin = request.headers.get("Origin")
        if origin and origin.split("://", 1)[-1] != request.get_host():
            return out
        d = json.loads(request.body.decode("utf-8"))
        sid, page, kind = d.get("sid", ""), d.get("page"), d.get("kind")
        if not _SID_RE.match(sid) or page not in dict(VisitEvent.PAGES) or kind not in dict(VisitEvent.KINDS):
            return out
        key = "track:" + sid   # nejvýš 300 událostí na relaci za hodinu a 20 000 celkem za hodinu
        n = cache.get(key, 0)
        total = cache.get("track-all", 0)
        if n >= 300 or total >= 20000:
            return out
        cache.set(key, n + 1, 3600)
        cache.set("track-all", total + 1, 3600)
        ref = str(d.get("ref") or "")
        VisitEvent.objects.create(sid=sid, page=page, kind=kind, detail=str(d.get("detail") or "")[:160], mobile=bool(d.get("mobile")),
                                  referrer=ref if _HOST_RE.match(ref) and ref != request.get_host().split(":")[0] else "")
    except Exception:
        pass
    return out


def mapa_plna_view(request):
    """GET /sebikove/mapa/plna/: uncensored data for the public map, ONLY for logged-in users.

    Anonymous visitors get the same 404 as for any unknown URL (no redirect to a login page, no hint that the URL exists).
    The answer is never cacheable by shared caches.
    """
    if request.method != "GET" or not request.user.is_authenticated or not request.user.is_active:
        raise Http404
    version = TreeVersion.current("sebik")
    data = plna.full_overlay(version.data, timezone.localdate().year) if version else {"osoby": {}, "zdroje": {}}
    extra = OutsideTreePeople.current()
    if extra:   # people outside the tree: only name + date, never overriding a person from the tree
        for pid, e in ((extra.data or {}).get("osoby") or {}).items():
            if isinstance(e, dict) and isinstance(e.get("n"), str):
                data["osoby"].setdefault(pid, {"n": e["n"], "ex": e.get("ex") if isinstance(e.get("ex"), str) else None})
    response = JsonResponse(data, json_dumps_params={"ensure_ascii": False})
    response["Cache-Control"] = "private, no-store"
    response["Vary"] = "Cookie"
    response["X-Robots-Tag"] = "noindex, nofollow"
    response["Referrer-Policy"] = "no-referrer"
    return response
