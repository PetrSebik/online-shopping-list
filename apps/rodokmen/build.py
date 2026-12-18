#!/usr/bin/env python3
"""Zkontroluje rodokmen.json a vygeneruje z něj rodokmen.html a rodokmen.ged.

Použití:  python3 nastroje/build.py            (kontrola + sestavení)
          python3 nastroje/build.py --check    (jen kontrola, nic nezapíše)

Chyby (ERROR) sestavení zastaví, varování (WARN) ne.
"""
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "rodokmen.json"
TEMPLATE = ROOT / "nastroje" / "sablona.html"
OUT_HTML = ROOT / "rodokmen.html"
OUT_GED = ROOT / "rodokmen.ged"
OUT_PUBLIC = ROOT / "verejny.html"   # náhled veřejné stránky (jen historický rod, bez žijících)

ID_RE = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")
DATE_RE = re.compile(r"^\d{4}(-(0[1-9]|1[0-2])(-(0[1-9]|[12]\d|3[01]))?)?$")
DATE_QUALS = {"about", "before", "after", "calculated"}
STATUSES = {"verified", "family", "hypothesis"}

PERSON_KEYS = {"given", "surname", "marriedSurname", "sex", "father", "mother", "birth", "baptism",
               "death", "burial", "occupation", "residence", "summary", "notes", "status", "updated",
               "hidden", "aka", "parentsUncertain", "fatherUnknown", "motherUnknown", "cite", "parentsCite", "parentsAlt"}
EVENT_KEYS = {"date", "dateQual", "place", "uncertain", "note", "cite", "witnesses"}
WITNESS_KEYS = {"role", "person", "name", "note"}
WITNESS_ROLES = {"godparent", "witness", "officiant", "informant", "other"}   # kmotr, svědek, oddávající/křtící, hlásitel
ALT_KEYS = {"father", "mother", "why", "cite", "likelihood"}
ALT_LIKELIHOOD = {"possible", "probable", "unlikely"}
CITE_KEYS = {"source", "where", "note", "url", "quote", "role"}
CITE_ROLES = {"direct", "indirect", "conflict"}   # direct = zápis o samotné události (výchozí); indirect = zmínka
                                                  # v jiném zápisu; conflict = zdroj si protiřečí s uvedeným údajem
SOURCE_TYPES = {"parish", "civil", "census", "directory", "newspaper", "book", "school", "military", "registry",
                "tree", "web", "social", "family", "other"}
# které typy zdrojů jsou primární (soudobý zápis), které jen odvozené nebo cizí tvrzení
PRIMARY_TYPES = {"parish", "civil", "census", "registry", "military"}
OCC_KEYS = {"text", "date", "place", "cite", "uncertain"}
RES_KEYS = {"place", "date", "note", "cite", "uncertain"}
UNION_KEYS = {"partners", "marriage", "divorce", "note", "type", "cite"}
SOURCE_KEYS = {"title", "short", "archive", "signature", "type", "url", "ref", "note"}
META_KEYS = {"title", "root", "updated", "newSince", "changes", "missingDepth", "lines", "branch", "public"}
BRANCH_KEYS = {"title", "label", "until", "extra"}
EXTRA_KEYS = {"title", "label", "founder", "note"}

errors, warnings = [], []
err = lambda m: errors.append(m)
warn = lambda m: warnings.append(m)


def check_keys(obj, allowed, where):
    if not isinstance(obj, dict):
        err(f"{where}: má být objekt, je {type(obj).__name__}")
        return False
    for k in obj:
        if k not in allowed:
            err(f"{where}: neznámé pole „{k}“ (povolená: {', '.join(sorted(allowed))})")
    return True


def check_date(v, where):
    if v is None:
        return
    if not isinstance(v, str) or not all(DATE_RE.match(part) for part in v.split("/")):
        err(f"{where}: datum „{v}“ není ve tvaru RRRR, RRRR-MM, RRRR-MM-DD (rozsah RRRR/RRRR)")


def check_cites(cites, where, sources, name="cite"):
    if cites is None:
        return
    if not isinstance(cites, list):
        err(f"{where}.{name}: má být pole")
        return
    for i, c in enumerate(cites):
        w = f"{where}.{name}[{i}]"
        if check_keys(c, CITE_KEYS, w):
            if c.get("source") not in sources:
                err(f"{w}: zdroj „{c.get('source')}“ není v sources")
            if "role" in c and c["role"] not in CITE_ROLES:
                err(f"{w}.role: „{c['role']}“ (povolené: {', '.join(sorted(CITE_ROLES))})")
            if "url" in c and not (isinstance(c["url"], str) and c["url"].startswith(("http://", "https://"))):
                err(f"{w}.url: má začínat http:// nebo https://")
            for k in ("where", "note", "quote"):
                if k in c and not (isinstance(c[k], str) and c[k].strip()):
                    err(f"{w}.{k}: má být neprázdný text (nebo pole vynech)")


def check_event(ev, where, sources, people=None):
    if ev is None:
        return
    if not check_keys(ev, EVENT_KEYS, where):
        return
    check_date(ev.get("date"), f"{where}.date")
    if "dateQual" in ev and ev["dateQual"] not in DATE_QUALS:
        err(f"{where}.dateQual: „{ev['dateQual']}“ (povolené: {', '.join(sorted(DATE_QUALS))})")
    u = ev.get("uncertain")
    if u is not None and u is not True and not (isinstance(u, list) and set(u) <= {"date", "place"}):
        err(f"{where}.uncertain: má být true nebo pole z [\"date\", \"place\"]")
    check_cites(ev.get("cite"), where, sources)
    ws = ev.get("witnesses")
    if ws is None:
        return
    if not isinstance(ws, list):
        err(f"{where}.witnesses: má být pole")
        return
    for i, x in enumerate(ws):
        w = f"{where}.witnesses[{i}]"
        if not check_keys(x, WITNESS_KEYS, w):
            continue
        if x.get("role") not in WITNESS_ROLES:
            err(f"{w}.role: „{x.get('role')}“ (povolené: {', '.join(sorted(WITNESS_ROLES))})")
        if not x.get("person") and not (isinstance(x.get("name"), str) and x["name"].strip()):
            err(f"{w}: chybí person (id osoby) nebo name (jméno tak, jak je v zápisu)")
        if x.get("person") and people is not None and x["person"] not in people:
            err(f"{w}.person: „{x['person']}“ není v people")


def _year(ev):
    s = ((ev or {}).get("date") or "").split("/")[0][:4]
    return int(s) if s.isdigit() else None


def _exact(ev):
    """Rok události, ale jen když je datum spolehlivé (bez cca / před / po)."""
    return _year(ev) if ev and not ev.get("dateQual") else None


def check_relations(people):
    """Souvislosti mezi osobami: alternativní rodiče, pořadí událostí, věk rodičů, duplicity, pohlaví."""
    children = {}
    for pid, p in people.items():
        for rel in ("father", "mother"):
            if p.get(rel):
                children.setdefault(p[rel], set()).add(pid)

    def descendants(pid):
        seen, stack = set(), [pid]
        while stack:
            for c in children.get(stack.pop(), ()):
                if c not in seen:
                    seen.add(c)
                    stack.append(c)
        return seen

    for pid, p in people.items():
        w = f"people.{pid}"
        alts = p.get("parentsAlt")
        if alts is not None:
            if not isinstance(alts, list):
                err(f"{w}.parentsAlt: má být pole")
                alts = []
            desc = descendants(pid) if alts else set()
            for i, a in enumerate(alts):
                wa = f"{w}.parentsAlt[{i}]"
                if not check_keys(a, ALT_KEYS, wa):
                    continue
                if not (a.get("father") or a.get("mother")):
                    err(f"{wa}: chybí father nebo mother")
                if not (isinstance(a.get("why"), str) and a["why"].strip()):
                    err(f"{wa}.why: napiš, proč je to možnost (důvod / zdroj domněnky)")
                if "likelihood" in a and a["likelihood"] not in ALT_LIKELIHOOD:
                    err(f"{wa}.likelihood: „{a['likelihood']}“ (povolené: {', '.join(sorted(ALT_LIKELIHOOD))})")
                for rel, sex in (("father", "M"), ("mother", "F")):
                    ref = a.get(rel)
                    if ref is None:
                        continue
                    if ref not in people:
                        err(f"{wa}.{rel}: „{ref}“ není v people")
                    elif people[ref].get("sex") not in (sex, "U"):
                        err(f"{wa}.{rel}: „{ref}“ má pohlaví {people[ref].get('sex')}")
                    elif ref == pid or ref in desc:
                        err(f"{wa}.{rel}: „{ref}“ je sama osoba nebo její potomek")
                    if ref == p.get(rel):
                        err(f"{wa}.{rel}: „{ref}“ je už zapsaný hlavní rodič")
        if p.get("sex") == "M" and p.get("marriedSurname"):
            warn(f"{w}: marriedSurname má smysl jen u žen")
        b, bap = p.get("birth"), p.get("baptism")
        if _exact(b) and _exact(bap):
            if bap.get("date") and b.get("date") and bap["date"][:10] < b["date"][:10] and len(bap["date"]) == len(b["date"]):
                err(f"{w}: křest ({bap['date']}) je před narozením ({b['date']})")
        by = _exact(b) or _exact(bap)
        if by is None:
            continue
        for rel, lo, hi in (("mother", 14, 50), ("father", 14, 75)):
            par = people.get(p.get(rel) or "")
            if not par:
                continue
            py = _exact(par.get("birth")) or _exact(par.get("baptism"))
            if py and not (lo <= by - py <= hi) and by - py >= 12:
                warn(f"people.{pid}: {rel} „{p[rel]}“ měl(a) při narození dítěte {by - py} let – zkontroluj")
            dy = _exact(par.get("death"))
            if dy and by > dy + (1 if rel == "father" else 0):
                err(f"people.{pid}: narozen(a) {by}, ale {rel} „{p[rel]}“ zemřel(a) {dy}")
    seen = {}
    for pid, p in people.items():
        if p.get("hidden") or not (p.get("birth") or {}).get("date") or not p.get("given"):
            continue
        key = (p["given"], p.get("surname"), p["birth"]["date"], (p.get("birth") or {}).get("place"))
        if key in seen:
            warn(f"people.{pid}: možný duplikát osoby „{seen[key]}“ (stejné jméno, datum a místo narození)")
        seen[key] = pid


def validate(d):
    for k in ("meta", "people"):
        if k not in d:
            err(f"chybí klíč „{k}“")
    for k in d:
        if k not in {"meta", "people", "unions", "sources", "$schema"}:
            err(f"neznámý klíč nejvyšší úrovně „{k}“")
    meta, people = d.get("meta", {}), d.get("people", {})
    sources, unions = d.get("sources", {}), d.get("unions", [])
    check_keys(meta, META_KEYS, "meta")
    if meta.get("root") not in people:
        err(f"meta.root „{meta.get('root')}“ není v people")
    if "branch" in meta:
        check_keys(meta["branch"], BRANCH_KEYS, "meta.branch")
        for pid in meta["branch"].get("until", []):
            if pid not in people:
                err(f"meta.branch.until: „{pid}“ není v people")
        for i, e in enumerate(meta["branch"].get("extra", [])):
            check_keys(e, EXTRA_KEYS, f"meta.branch.extra[{i}]")
            if e.get("founder") not in people:
                err(f"meta.branch.extra[{i}].founder: „{e.get('founder')}“ není v people")
    for pid, c in meta.get("changes", {}).items():
        check_keys(c, {"added", "changed"}, f"meta.changes.{pid}")
    for k in ("updated", "newSince"):
        check_date(meta.get(k), f"meta.{k}")

    for sid, s in sources.items():
        if not ID_RE.match(sid):
            err(f"sources: id „{sid}“ má obsahovat jen malá písmena bez diakritiky, číslice a pomlčky")
        if check_keys(s, SOURCE_KEYS, f"sources.{sid}"):
            if not s.get("title"):
                err(f"sources.{sid}: chybí title")
            if s.get("type") not in SOURCE_TYPES:
                err(f"sources.{sid}.type: „{s.get('type')}“ (povolené: {', '.join(sorted(SOURCE_TYPES))})")

    for pid, p in people.items():
        w = f"people.{pid}"
        if not ID_RE.match(pid):
            err(f"{w}: id má obsahovat jen malá písmena bez diakritiky, číslice a pomlčky")
        if not check_keys(p, PERSON_KEYS, w):
            continue
        if not p.get("given"):
            warn(f"{w}: chybí křestní jméno (given)")
        if p.get("sex") not in ("M", "F", "U"):
            err(f"{w}.sex: má být M, F nebo U")
        for rel, sex in (("father", "M"), ("mother", "F")):
            ref = p.get(rel)
            if ref is None:
                continue
            if ref not in people:
                err(f"{w}.{rel}: „{ref}“ není v people")
            elif people[ref].get("sex") not in (sex, "U"):
                err(f"{w}.{rel}: „{ref}“ má pohlaví {people[ref].get('sex')}")
            if ref == pid:
                err(f"{w}.{rel}: osoba je sama sobě rodičem")
        for ev in ("birth", "baptism", "death", "burial"):
            check_event(p.get(ev), f"{w}.{ev}", sources, people)
        for key, allowed in (("occupation", OCC_KEYS), ("residence", RES_KEYS)):
            items = p.get(key, [])
            if not isinstance(items, list):
                err(f"{w}.{key}: má být pole")
                continue
            for i, o in enumerate(items):
                if check_keys(o, allowed, f"{w}.{key}[{i}]"):
                    check_date(o.get("date"), f"{w}.{key}[{i}].date")
                    check_cites(o.get("cite"), f"{w}.{key}[{i}]", sources)
        check_cites(p.get("cite"), w, sources)
        if "parentsCite" in p:
            check_cites(p["parentsCite"], w, sources, "parentsCite")
            if not (p.get("father") or p.get("mother")):
                err(f"{w}.parentsCite: osoba nemá zapsané rodiče")
        if "notes" in p and not (isinstance(p["notes"], list) and all(isinstance(n, str) for n in p["notes"])):
            err(f"{w}.notes: má být pole textů")
        if "parentsUncertain" in p and (p["parentsUncertain"] is not True or not (p.get("father") or p.get("mother"))):
            err(f"{w}.parentsUncertain: smí být jen true a jen u osoby s rodiči")
        if "status" in p and p["status"] not in STATUSES:
            err(f"{w}.status: „{p['status']}“ (povolené: {', '.join(sorted(STATUSES))})")
        check_date(p.get("updated"), f"{w}.updated")
        if p.get("status") == "verified" and not any(
                (p.get(e) or {}).get("cite") for e in ("birth", "baptism", "death", "burial")):
            pass  # ověřeno může být i nepřímo (ze zápisu potomka) – bez varování
        if p.get("birth", {}).get("date") and p.get("death", {}).get("date"):
            if p["death"]["date"][:4] < p["birth"]["date"][:4] and p["death"].get("dateQual") != "before":
                err(f"{w}: úmrtí před narozením")

    # cykly v předcích
    def has_cycle(start):
        stack, seen = [start], set()
        while stack:
            cur = stack.pop()
            for rel in ("father", "mother"):
                r = people.get(cur, {}).get(rel)
                if r == start:
                    return True
                if r and r not in seen:
                    seen.add(r)
                    stack.append(r)
        return False
    for pid in people:
        if has_cycle(pid):
            err(f"people.{pid}: osoba je sama svým předkem (cyklus)")

    # rodič mladší než dítě
    for pid, p in people.items():
        b = (p.get("birth") or {}).get("date")
        for rel in ("father", "mother"):
            par = people.get(p.get(rel) or "", {})
            pb = (par.get("birth") or {}).get("date")
            if b and pb and int(pb[:4]) > int(b[:4]) - 12:
                warn(f"people.{pid}: {rel} „{p[rel]}“ narozen(a) {pb[:4]}, dítě {b[:4]} – zkontroluj")

    check_relations(people)

    seen_pairs = set()
    for i, u in enumerate(unions):
        w = f"unions[{i}]"
        if not check_keys(u, UNION_KEYS, w):
            continue
        parts = u.get("partners")
        if not isinstance(parts, list) or not 1 <= len(parts) <= 2:
            err(f"{w}.partners: má být pole s 1–2 partnery")
            continue
        ids = []
        for j, x in enumerate(parts):
            if isinstance(x, str):
                if x not in people:
                    err(f"{w}.partners[{j}]: „{x}“ není v people")
                ids.append(x)
            elif isinstance(x, dict):
                check_keys(x, {"name", "sex", "note"}, f"{w}.partners[{j}]")
                if not x.get("name"):
                    err(f"{w}.partners[{j}]: externí partner musí mít name")
            else:
                err(f"{w}.partners[{j}]: má být id osoby nebo objekt {{name, sex, note}}")
        if len(ids) == 2:
            key = tuple(sorted(ids))
            if key in seen_pairs:
                err(f"{w}: pár {key} je v unions dvakrát")
            seen_pairs.add(key)
        check_cites(u.get("cite"), w, sources)
        check_event(u.get("marriage"), f"{w}.marriage", sources, people)
        check_event(u.get("divorce"), f"{w}.divorce", sources, people)

    # nedosažitelné osoby (nejsou předek ani sourozenec předka) – jen info
    root = meta.get("root")
    anc, stack = set(), [root]
    while stack:
        cur = stack.pop()
        if cur in anc or cur not in people:
            continue
        anc.add(cur)
        stack += [people[cur].get("father"), people[cur].get("mother")]
    shown = set(anc)
    for pid, p in people.items():
        if (p.get("father") or p.get("mother")) and any(
                q != pid and people[q].get("father") == p.get("father") and people[q].get("mother") == p.get("mother")
                for q in anc if q in people):
            shown.add(pid)
    off = [pid for pid, p in people.items() if pid not in shown and not p.get("hidden")]
    if off:
        if "--vsechna" in sys.argv:
            for pid in off:
                warn(f"people.{pid}: není předek ani sourozenec předka – ve stromu se ukáže jen v detailu partnera/rodiče")
        else:
            warn(f"{len(off)} osob není předek ani sourozenec předka (ve stromu jen v detailu partnera/rodiče; "
                 f"seznam: build.py --check --vsechna)")


    used = set()

    def collect(o):
        if isinstance(o, dict):
            if isinstance(o.get("source"), str):
                used.add(o["source"])
            for v in o.values():
                collect(v)
        elif isinstance(o, list):
            for v in o:
                collect(v)
    collect(people)
    collect(unions)
    unused = [sid for sid in sources if sid not in used]
    if unused:
        warn(f"{len(unused)} zdrojů není nikde citováno: {', '.join(unused)}")


def evidence_summary(d):
    """Statistika dokladů: kolik událostí má citaci a jak spolehlivou (primární × odvozená)."""
    sources, stat = d.get("sources", {}), {}
    for p in d["people"].values():
        for k in ("birth", "baptism", "death", "burial"):
            ev = p.get(k)
            if ev is None:
                continue
            cs = [c for c in ev.get("cite", []) if c.get("role") != "conflict"]
            if not cs:
                lvl = "bez citace"
            elif any(sources.get(c["source"], {}).get("type") in PRIMARY_TYPES for c in cs):
                lvl = "primární zdroj"
            else:
                lvl = "jen odvozené zdroje"
            stat[(k, lvl)] = stat.get((k, lvl), 0) + 1
    return stat


# ---------------------------------------------------------------- Co chybí
def missing_report(d):
    """Mezery v datech předků do hloubky meta.missingDepth (výchozí 3 = praprarodiče)."""
    people, meta = d["people"], d["meta"]
    depth = meta.get("missingDepth", 3)
    gen, queue = {}, [(meta["root"], 0)]
    while queue:
        pid, g = queue.pop(0)
        if pid in gen or pid not in people or g > depth:
            continue
        gen[pid] = g
        queue += [(people[pid].get(r), g + 1) for r in ("father", "mother") if people[pid].get(r)]
    def name(pid):
        p = people[pid]
        return f"{p.get('given', '?')} {p.get('marriedSurname') or p.get('surname') or '?'} ({pid})"
    def married(a, b):
        for u in d.get("unions", []):
            if a in u["partners"] and b in u["partners"]:
                return bool((u.get("marriage") or {}).get("date"))
        return False
    out = {"Datum narození": [], "Rodné příjmení": [], "Datum úmrtí": [], "Sňatek (datum)": []}
    for pid, g in sorted(gen.items(), key=lambda x: x[1]):
        p = people[pid]
        if g > 0:
            if not (p.get("birth") or {}).get("date") and not (p.get("baptism") or {}).get("date"):
                out["Datum narození"].append(name(pid))
            if not p.get("surname"):
                out["Rodné příjmení"].append(name(pid))
            if p.get("death") is not None and not p["death"].get("date"):
                out["Datum úmrtí"].append(name(pid))
        f, m = p.get("father"), p.get("mother")
        if g < depth and f and m and not married(f, m):
            out["Sňatek (datum)"].append(f"{name(f)} + {name(m)}")
    return {k: v for k, v in out.items() if v}


# ---------------------------------------------------------------- GEDCOM
MONTHS = ["JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC"]
QUAL = {"about": "ABT ", "before": "BEF ", "after": "AFT ", "calculated": "CAL "}


def ged_date(date, qual=None):
    def one(s):
        parts = s.split("-")
        if len(parts) == 3:
            return f"{int(parts[2])} {MONTHS[int(parts[1]) - 1]} {parts[0]}"
        if len(parts) == 2:
            return f"{MONTHS[int(parts[1]) - 1]} {parts[0]}"
        return parts[0]
    if "/" in date:
        a, b = date.split("/")
        return f"BET {one(a)} AND {one(b)}"
    return QUAL.get(qual, "") + one(date)


def ged_text(lines, level, tag, text):
    """Víceřádkový text s CONC/CONT (max ~200 znaků na řádek)."""
    first = True
    for para in str(text).split("\n"):
        chunks = [para[i:i + 200] for i in range(0, len(para), 200)] or [""]
        for j, ch in enumerate(chunks):
            if first:
                lines.append(f"{level} {tag} {ch}")
                first = False
            else:
                lines.append(f"{level + 1} {'CONC' if j else 'CONT'} {ch}")


WITNESS_CZ = {"godparent": "Kmotr", "witness": "Svědek", "officiant": "Oddávající", "informant": "Hlásil", "other": "Další osoba"}


def build_gedcom(d):
    people, sources = d["people"], d.get("sources", {})
    ids = {pid: f"@I{i}@" for i, pid in enumerate(people, 1)}
    sids = {sid: f"@S{i}@" for i, sid in enumerate(sources, 1)}

    # rodiny: z unions + z párů rodičů u dětí
    fams = {}
    def fam_key(a, b):
        return (a or "", b or "")
    def fam(a, b):
        k = fam_key(a, b)
        if k not in fams:
            fams[k] = {"husb": a, "wife": b, "chil": [], "union": None, "ext": []}
        return fams[k]
    for u in d.get("unions", []):
        inner = [x for x in u["partners"] if isinstance(x, str)]
        ext = [x for x in u["partners"] if isinstance(x, dict)]
        m = next((x for x in inner if people[x].get("sex") == "M"), None)
        f = next((x for x in inner if x != m), None)
        fr = fam(m, f)
        fr["union"] = u
        fr["ext"] = ext
    for pid, p in people.items():
        if p.get("father") or p.get("mother"):
            fam(p.get("father"), p.get("mother"))["chil"].append(pid)
    famids = {k: f"@F{i}@" for i, k in enumerate(fams, 1)}

    def sort_key(pid):
        b = people[pid].get("birth") or people[pid].get("baptism") or {}
        return (b.get("date") or "9999").split("/")[0]

    L = ["0 HEAD", "1 SOUR rodokmen-build", "1 GEDC", "2 VERS 5.5.1", "2 FORM LINEAGE-LINKED",
         "1 CHAR UTF-8", "1 LANG Czech", "1 NOTE Generováno z rodokmen.json – neupravovat ručně."]

    def cite_lines(c, lvl):
        L.append(f"{lvl} SOUR {sids[c['source']]}")
        if c.get("where"):
            L.append(f"{lvl + 1} PAGE {c['where']}")
        if c.get("quote"):
            L.append(f"{lvl + 1} DATA")
            ged_text(L, lvl + 2, "TEXT", c["quote"])
        if c.get("role") == "indirect":
            L.append(f"{lvl + 1} QUAY 1")
        elif c.get("role") == "conflict":
            L.append(f"{lvl + 1} QUAY 0")
        if c.get("url") or c.get("note"):
            ged_text(L, lvl + 1, "NOTE", "\n".join(x for x in (c.get("note"), c.get("url")) if x))

    def event(tag, ev, lvl=1):
        if ev is None:
            return
        has = ev.get("date") or ev.get("place")
        L.append(f"{lvl} {tag}" + ("" if has or ev.get("cite") or ev.get("note") else " Y"))
        if ev.get("date"):
            L.append(f"{lvl + 1} DATE {ged_date(ev['date'], ev.get('dateQual'))}")
        if ev.get("place"):
            unc = ev.get("uncertain") is True or "place" in (ev.get("uncertain") or [])
            L.append(f"{lvl + 1} PLAC {ev['place']}{' (?)' if unc else ''}")
        for c in ev.get("cite", []):
            cite_lines(c, lvl + 1)
        for x in ev.get("witnesses", []):
            who = (f"{people[x['person']].get('given', '')} {people[x['person']].get('surname') or ''}".strip()
                   if x.get("person") else x["name"])
            ged_text(L, lvl + 1, "NOTE", f"{WITNESS_CZ[x['role']]}: {who}" + (f" ({x['note']})" if x.get("note") else ""))
        if ev.get("note"):
            ged_text(L, lvl + 1, "NOTE", ev["note"])

    for pid, p in people.items():
        L.append(f"0 {ids[pid]} INDI")
        L.append(f"1 NAME {p.get('given', '')} /{p.get('surname') or ''}/")
        if p.get("marriedSurname"):
            L.append(f"2 _MARNM {p['marriedSurname']}")
        L.append(f"1 SEX {p.get('sex', 'U')}")
        event("BIRT", p.get("birth"))
        event("CHR", p.get("baptism"))
        event("DEAT", p.get("death"))
        event("BURI", p.get("burial"))
        for o in p.get("occupation", []):
            L.append(f"1 OCCU {o['text']}")
            if o.get("date"):
                L.append(f"2 DATE {ged_date(o['date'])}")
            for c in o.get("cite", []):
                cite_lines(c, 2)
        for r in p.get("residence", []):
            L.append("1 RESI")
            if r.get("date"):
                L.append(f"2 DATE {ged_date(r['date'])}")
            L.append(f"2 PLAC {r['place']}")
            for c in r.get("cite", []):
                cite_lines(c, 2)
        for c in p.get("cite", []):
            cite_lines(c, 1)
        for c in p.get("parentsCite", []):
            cite_lines(dict(c, note="; ".join(x for x in ("Doklad vztahu k rodičům", c.get("note")) if x)), 1)
        notes = ([p["summary"]] if p.get("summary") else []) + p.get("notes", [])
        for n in notes:
            ged_text(L, 1, "NOTE", n)
        L.append(f"1 _UID {pid}")
        for k, fr in fams.items():
            if pid in (fr["husb"], fr["wife"]):
                L.append(f"1 FAMS {famids[k]}")
        if p.get("father") or p.get("mother"):
            L.append(f"1 FAMC {famids[fam_key(p.get('father'), p.get('mother'))]}")
            if p.get("parentsUncertain"):
                ged_text(L, 2, "NOTE", "Napojení na rodiče je pravděpodobné, ale nepotvrzené.")
        for a in p.get("parentsAlt", []):
            who = " a ".join(f"{people[a[r]].get('given', '')} {people[a[r]].get('surname') or ''}".strip()
                             for r in ("father", "mother") if a.get(r))
            ged_text(L, 1, "NOTE", f"Jiná možnost rodičů ({a.get('likelihood', 'possible')}): {who} – {a['why']}")

    for k, fr in fams.items():
        L.append(f"0 {famids[k]} FAM")
        if fr["husb"]:
            L.append(f"1 HUSB {ids[fr['husb']]}")
        if fr["wife"]:
            L.append(f"1 WIFE {ids[fr['wife']]}")
        u = fr["union"] or {}
        event("MARR", u.get("marriage"))
        event("DIV", u.get("divorce"))
        for c in u.get("cite", []):
            cite_lines(c, 1)
        for x in fr["ext"]:
            ged_text(L, 1, "NOTE", f"Partner: {x['name']}" + (f" ({x['note']})" if x.get("note") else ""))
        if u.get("note"):
            ged_text(L, 1, "NOTE", u["note"])
        for c in sorted(fr["chil"], key=sort_key):
            L.append(f"1 CHIL {ids[c]}")

    for sid, s in sources.items():
        L.append(f"0 {sids[sid]} SOUR")
        L.append(f"1 TITL {s['title']}")
        if s.get("archive"):
            L.append(f"1 REPO")
            L.append(f"2 NAME {s['archive']}")
            if s.get("signature"):
                L.append(f"2 CALN sign. {s['signature']}")
        if s.get("url"):
            L.append(f"1 WWW {s['url']}")
        for k in ("ref", "note"):
            if s.get(k):
                ged_text(L, 1, "NOTE", s[k])
    L.append("0 TRLR")
    return "\n".join(L) + "\n"


# ---------- veřejná verze (jen historický „Rodokmen“ rodu) ----------
# Lidé narození před méně než PUBLIC_LIVING_YEARS lety bez zapsaného úmrtí se nezveřejní (mohou žít).
PUBLIC_LIVING_YEARS = 100
# U lidí narozených od tohoto roku se nezveřejní poznámky (zmiňují žijící rodinu).
PUBLIC_NOTES_FROM = 1890


def _pid(x):
    return x if isinstance(x, str) else None


def _birth_year(p):
    ev = p.get("birth") or p.get("baptism") or {}
    s = (ev.get("date") or "")[:4]
    return int(s) if s.isdigit() else None


def public_data(d, today_year=None):
    """Výřez dat pro veřejnou stránku: jen osoby z pohledu „Rodokmen“ (rod shora dolů).

    Pohled začíná u zakladatele (nejstarší muž v otcovské linii kořene se stejným příjmením)
    a kreslí všechny jeho potomky s partnery až po osoby v meta.branch.until. Ostatní osoby
    (kořen, žijící rodina, jiné linie) se vypustí i s odkazy na ně, takže je stránka neprozradí.
    Vrací None, když zakladatele nejde určit.
    """
    import copy
    import datetime

    today_year = today_year or datetime.date.today().year
    people = {k: v for k, v in d.get("people", {}).items() if not v.get("hidden")}
    meta, unions = d.get("meta", {}), d.get("unions", [])
    until = set((meta.get("branch") or {}).get("until", []))
    get = lambda i: people.get(i) if i else None

    root_id = meta.get("root")
    root = get(root_id)
    if not root:
        return None
    founder = root_id if root.get("sex") == "M" else root.get("father")
    if not get(founder):
        return None
    family = get(founder).get("surname")
    while get(get(founder).get("father")) and get(get(founder).get("father")).get("surname") == family:
        founder = get(founder).get("father")

    def children(a):
        return [k for k, q in people.items() if a in (q.get("father"), q.get("mother"))]

    # stejný průchod jako layout() v šabloně: všichni potomci, pod osobami z „until“ už ne
    keep = set()

    def visit(i):
        if i in keep:
            return
        keep.add(i)
        if i not in until:
            for c in children(i):
                visit(c)

    visit(founder)
    for i in list(keep):  # partneři (ze svazků i z rodičů dětí)
        for u in unions:
            ids = [_pid(x) for x in u.get("partners", [])]
            if i in ids:
                keep.update(x for x in ids if x in people)
        for c in children(i):
            keep.update(x for x in (people[c].get("father"), people[c].get("mother")) if x in people)

    def maybe_living(i):
        p = people[i]
        if p.get("death"):
            return False
        # bez data narození: odhad z nejstaršího dítěte (rodič o 15+ let starší)
        y = _birth_year(p) or min((_birth_year(people[c]) - 15 for c in children(i) if _birth_year(people[c])),
                                  default=None)
        return y is not None and y > today_year - PUBLIC_LIVING_YEARS

    keep -= {i for i in keep if maybe_living(i)}

    new_root = root_id
    while new_root and new_root not in keep:
        new_root = (people.get(new_root) or {}).get("father")
    if not new_root:
        return None

    out_people = {}
    for i in keep:
        p = copy.deepcopy(people[i])
        for rel in ("father", "mother"):
            if p.get(rel) and p[rel] not in keep:
                del p[rel]
        if p.get("parentsAlt"):    # alternativy s osobou mimo výřez se vypustí celé (neprozradí vyřazené)
            p["parentsAlt"] = [a for a in p["parentsAlt"] if all(a.get(r) in keep for r in ("father", "mother") if a.get(r))]
            if not p["parentsAlt"]:
                del p["parentsAlt"]
        y = _birth_year(p)
        if y is None:      # bez data narození: podle partnera (manželka bez dat ⇒ stejná generace)
            ys = [_birth_year(people[x]) for u in unions
                  for x in (_pid(v) for v in u.get("partners", []))
                  if i in (_pid(v) for v in u.get("partners", [])) and x != i and x in people]
            y = max((v for v in ys if v), default=None)
        if y is not None and y >= PUBLIC_NOTES_FROM:
            p.pop("notes", None)
            p.pop("summary", None)
        out_people[i] = p
    def strip_witnesses(o):   # svědek / kmotr mimo výřez (žijící, jiné linie) se z veřejné verze vypouští
        if isinstance(o, dict):
            if isinstance(o.get("witnesses"), list):
                o["witnesses"] = [x for x in o["witnesses"] if not x.get("person") or x["person"] in keep]
                if not o["witnesses"]:
                    del o["witnesses"]
            for v in o.values():
                strip_witnesses(v)
        elif isinstance(o, list):
            for v in o:
                strip_witnesses(v)
    strip_witnesses(out_people)
    out_unions = []
    for u in unions:
        ids = [_pid(x) for x in u.get("partners", [])]
        if any(x in keep for x in ids) and all(x is None or x in keep for x in ids):
            out_unions.append(copy.deepcopy(u))
    strip_witnesses(out_unions)

    cited = set()

    def collect(o):
        if isinstance(o, dict):
            if isinstance(o.get("source"), str):
                cited.add(o["source"])
            for v in o.values():
                collect(v)
        elif isinstance(o, list):
            for v in o:
                collect(v)

    collect(out_people)
    collect(out_unions)
    branch = dict(meta.get("branch") or {})
    branch["until"] = [i for i in branch.get("until", []) if i in keep]
    branch.pop("extra", None)      # samostatné (nenapojené) větve jsou jen v soukromém stromu
    out_meta = {k: v for k, v in meta.items() if k in ("lines", "updated")}
    out_meta.update(title=branch.get("title") or "Rodokmen", root=new_root, branch=branch, public=True)
    return {"meta": out_meta, "people": out_people, "unions": out_unions,
            "sources": {k: v for k, v in d.get("sources", {}).items() if k in cited}}


def render(tpl, d):
    return tpl.replace("/*__DATA__*/", json.dumps(d, ensure_ascii=False, indent=1).replace("</", "<\\/"))


SCHEMA = ROOT / "rodokmen.schema.json"


def check_schema(d):
    """Strukturu dat zkontroluje ještě JSON Schema (rodokmen.schema.json), pokud je k dispozici
    knihovna jsonschema. Hlídá i to, aby schéma a seznamy povolených polí tady v build.py nelezly od sebe."""
    if not SCHEMA.exists():
        return
    try:
        import jsonschema
    except ImportError:
        print("INFO: knihovna jsonschema není nainstalována – kontrola proti rodokmen.schema.json přeskočena")
        return
    schema = json.loads(SCHEMA.read_text(encoding="utf-8"))
    defs = schema["$defs"]
    for name, keys in (("osoba", PERSON_KEYS), ("udalost", EVENT_KEYS), ("citace", CITE_KEYS), ("zdroj", SOURCE_KEYS),
                       ("svazek", UNION_KEYS), ("povolani", OCC_KEYS), ("bydliste", RES_KEYS)):
        if set(defs[name]["properties"]) != keys:
            warn(f"schéma: pole definice „{name}“ se liší od build.py "
                 f"({', '.join(sorted(set(defs[name]['properties']) ^ keys))})")
    for e in sorted(jsonschema.Draft202012Validator(schema).iter_errors(d), key=lambda e: list(e.absolute_path)):
        path = ".".join(str(x) for x in e.absolute_path)
        err(f"schéma {path}: {e.message[:200]}")


def main():
    check_only = "--check" in sys.argv
    try:
        d = json.loads(DATA.read_text(encoding="utf-8"))
    except json.JSONDecodeError as e:
        print(f"ERROR: rodokmen.json není platný JSON: {e}")
        sys.exit(1)
    validate(d)
    check_schema(d)
    for w in warnings:
        print("WARN: ", w)
    for e in errors:
        print("ERROR:", e)
    if errors:
        print(f"\n{len(errors)} chyb – nic nezapsáno.")
        sys.exit(1)
    n = len(d["people"])
    miss = missing_report(d)
    if miss:
        print(f"Co chybí (do hloubky {d['meta'].get('missingDepth', 3)}):")
        for k, v in miss.items():
            print(f"  {k}: " + "; ".join(v))
    ev = evidence_summary(d)
    print("Doklady (události osob): " + "; ".join(
        f"{k}: " + ", ".join(f"{ev.get((k, l), 0)}× {l}" for l in ("primární zdroj", "jen odvozené zdroje", "bez citace"))
        for k in ("birth", "baptism", "death", "burial")))
    if check_only:
        print(f"OK – {n} osob, {len(warnings)} varování.")
        return
    tpl = TEMPLATE.read_text(encoding="utf-8")
    if "/*__DATA__*/" not in tpl:
        print("ERROR: v šabloně chybí /*__DATA__*/")
        sys.exit(1)
    import zmeny   # jen při místním sestavení; web si bere hotové meta.changes z JSONu
    stamped = zmeny.stamp(d, DATA)
    if stamped:
        print(f"Od minulého sestavení nových/změněných osob: {stamped}")
    OUT_HTML.write_text(render(tpl, d), encoding="utf-8")
    OUT_GED.write_text(build_gedcom(d), encoding="utf-8")
    pub = public_data(d)
    if pub:
        OUT_PUBLIC.write_text(render(tpl, pub), encoding="utf-8")
    print(f"OK – {n} osob · zapsáno {OUT_HTML.name} a {OUT_GED.name} ({len(warnings)} varování)"
          + (f" · veřejná verze {OUT_PUBLIC.name}: {len(pub['people'])} osob" if pub else ""))


if __name__ == "__main__":
    main()
