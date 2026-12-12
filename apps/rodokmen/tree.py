"""Glue between Django and the family-tree tooling.

build.py and sablona.html are copied unchanged from the rodokmen project (nastroje/).
After changing the tree's look or the data rules there, copy both files here again.
"""
import json
import threading
from pathlib import Path

from . import build

TEMPLATE = Path(__file__).resolve().parent / "sablona.html"
PLACEHOLDER = "/*__DATA__*/"

# build.py collects messages in module-level lists; serialize access to them.
_lock = threading.Lock()


def check(data):
    """Validate tree data with the same rules as build.py. Returns (errors, warnings)."""
    with _lock:
        build.errors.clear()
        build.warnings.clear()
        try:
            build.validate(data)
        except Exception as e:  # malformed structure that validate() does not guard against
            build.errors.append(f"data nejdou zkontrolovat: {type(e).__name__}: {e}")
        return list(build.errors), list(build.warnings)


def render_html(data, timeline=True):
    """The tree page: the template with the data embedded, exactly as build.py writes rodokmen.html.

    timeline=False hides the link to the Šebík timeline (osa/), for the other families' trees.
    """
    payload = json.dumps(data, ensure_ascii=False, indent=1).replace("</", "<\\/")
    html = TEMPLATE.read_text(encoding="utf-8").replace(PLACEHOLDER, payload)
    if not timeline:
        html = html.replace('<a class="tlink" ', '<a class="tlink" hidden ', 1)
    return html


def render_public_html(data):
    """The public page: only the historical family view, without living people (build.public_data)."""
    public = build.public_data(data)
    return render_html(public) if public else None


def render_gedcom(data):
    return build.build_gedcom(data)
