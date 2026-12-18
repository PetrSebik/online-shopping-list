"""Full (uncensored) data for logged-in users of the public map /sebikove/mapa/.

The public map is a static page in which people born 1925 or later (and living people) are shortened to an initial and an age
decade and carry a hashed id. This module builds, from the uploaded rodokmen.json, the real names, exact dates, descriptions and
all sources (including social-media links) for exactly those people, keyed by the same hashed id. The view that serves it
(views.mapa_plna_view) answers only logged-in users; everybody else gets a plain 404, so nothing here ever reaches a public page.
No street addresses are included.
"""
import hashlib
import hmac
import re

from django.conf import settings

NAME_FROM = 1925          # same threshold as nastroje/mapa.py (NAME_FROM)


def map_id(pid):
    """The id a person has in the public map (people born from 1925 / living are hashed there).

    HMAC with a secret key (settings.RODOKMEN_ID_SECRET, never in git) and the same key in nastroje/mapa.py: without the key the
    id cannot be turned back into a name and birth year by guessing "surname-given-year". Without a key nothing is served.
    """
    key = getattr(settings, "RODOKMEN_ID_SECRET", "") or ""
    if len(key) < 32:
        return None
    return "z" + hmac.new(key.encode(), pid.encode(), hashlib.sha256).hexdigest()[:8]


def _year(ev):
    s = str((ev or {}).get("date") or "")[:4]
    return int(s) if s.isdigit() else None


def _cz_date(value):
    """'1955-08-28' -> '28. 8. 1955', '1955-08' -> '8/1955', '1955' -> '1955', ranges and anything else unchanged."""
    s = str(value or "")
    m = re.fullmatch(r"(\d{4})-(\d{2})-(\d{2})", s)
    if m:
        return f"{int(m[3])}. {int(m[2])}. {m[1]}"
    m = re.fullmatch(r"(\d{4})-(\d{2})", s)
    if m:
        return f"{int(m[2])}/{m[1]}"
    return s.replace("/", "–")


def _is_register(src):
    return src.get("type") in ("parish", "civil") or (src.get("type") == "register" and re.search(r"matrik", src.get("title") or "", re.I) is not None)


def _citations(pid, person, unions, sources):
    out, seen = [], set()

    def add(event, cites):
        for c in cites or []:
            sid = c.get("source")
            if sid not in sources:
                continue
            key = (event, sid, c.get("where"))
            if key not in seen:
                seen.add(key)
                out.append([event, sid, c.get("where") or ""])

    for ev in ("birth", "baptism", "death", "burial"):
        add(ev, (person.get(ev) or {}).get("cite"))
    add("general", person.get("cite"))
    for u in unions:
        if pid in [x for x in u.get("partners", []) if isinstance(x, str)]:
            add("marriage", (u.get("marriage") or {}).get("cite"))
    for f in ("occupation", "residence"):
        for o in person.get(f) or []:
            if isinstance(o, dict):
                add(f, o.get("cite"))
    return out


def full_overlay(data, today_year):
    """{'osoby': {map_id: {...}}, 'zdroje': {source_id: {...}}} for every protected person of the uploaded data."""
    if map_id("x") is None:   # no secret configured: the ids cannot be matched, so serve nothing rather than guess
        return {"osoby": {}, "zdroje": {}}
    people = {k: v for k, v in (data.get("people") or {}).items() if not v.get("hidden")}
    sources = data.get("sources") or {}
    unions = data.get("unions") or []
    osoby, used = {}, set()
    for pid, p in people.items():
        b = _year(p.get("birth") or p.get("baptism"))
        living = not p.get("death")
        if not (b is None or b >= NAME_FROM or (living and b > today_year - 100)):
            continue   # older than the protection window: the public map already shows everything
        given = re.sub(r"\s*\(.*?\)", "", p.get("given") or "").strip()
        sur = p.get("marriedSurname") or p.get("surname") or ""
        e = {"n": f"{given} {sur}".strip() if given else f"(jméno neznámé) {sur}".strip()}
        maiden = p.get("surname") if p.get("marriedSurname") and (p.get("surname") or "").strip("?() ") and p["marriedSurname"] != p["surname"] else None
        if maiden:
            e["roz"] = maiden
        birth, death = p.get("birth") or p.get("baptism") or {}, p.get("death") or {}
        text = f"* {_cz_date(birth.get('date'))}" if birth.get("date") else ""
        if death.get("date") or (p.get("death") and not living):
            text = (text + " · " if text else "") + f"† {_cz_date(death.get('date')) or '?'}"
        if text:
            e["ex"] = text
        if p.get("summary"):
            e["sum"] = p["summary"]
        notes = p.get("notes")
        notes = [notes] if isinstance(notes, str) else [n for n in (notes or []) if isinstance(n, str)]
        if notes:
            e["pozn"] = "\n\n".join(notes)
        occ = p.get("occupation") or []
        occ = [o.get("text") if isinstance(o, dict) else o for o in (occ if isinstance(occ, list) else [occ])]
        if any(occ):
            e["prace"] = [o for o in occ if o]
        c = _citations(pid, p, unions, sources)
        if c:
            e["c"] = c
            used.update(x[1] for x in c)
        osoby[map_id(pid)] = e
    zdroje = {}
    for sid in used:
        s = sources[sid]
        url = s.get("url") or ""
        zdroje[sid] = {"s": s.get("short") or s.get("title") or sid, "a": s.get("archive"), "y": s.get("type"), "m": _is_register(s),
                       "u": url if re.match(r"https?://", url) else None, "t": s.get("title")}
    return {"osoby": osoby, "zdroje": zdroje}
