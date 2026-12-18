import json
import uuid
from urllib.parse import unquote

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings

from .models import VisitEvent, ShareLink, ShortLink, TreeVersion

TREE = {
    "meta": {"title": "Rodokmen", "root": "test-ja-2000", "updated": "2026-12-04"},
    "people": {
        "test-ja-2000": {"given": "Já", "surname": "Testovací", "sex": "M", "father": "test-otec-1970",
                         "birth": {"date": "2000-01-01"}, "status": "family"},
        "test-otec-1970": {"given": "Otec", "surname": "Testovací", "sex": "M", "status": "family"},
    },
    "unions": [],
    "sources": {},
}


def upload(name, content):
    return SimpleUploadedFile(name, content, content_type="application/json")


class TreeViewTests(TestCase):
    def setUp(self):
        self.link = ShareLink.objects.create(note="test")

    def test_unknown_token_is_404(self):
        TreeVersion.objects.create(data=TREE)
        self.assertEqual(self.client.get(f"/rodokmen/{uuid.uuid4()}/").status_code, 404)

    def test_tree_without_upload(self):
        r = self.client.get(self.link.get_absolute_url())
        self.assertContains(r, "zatím není nahraný")

    def test_newest_version_is_shown_without_login(self):
        TreeVersion.objects.create(data={**TREE, "meta": {**TREE["meta"], "title": "Stará"}})
        TreeVersion.objects.create(data=TREE)
        r = self.client.get(self.link.get_absolute_url())
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r["X-Robots-Tag"], "noindex, nofollow")
        html = r.content.decode()
        self.assertIn('"test-otec-1970"', html)
        self.assertNotIn('"Stará"', html)
        self.assertNotIn("/*__DATA__*/", html)

    def test_script_close_tag_in_data_is_escaped(self):
        data = json.loads(json.dumps(TREE))
        data["people"]["test-otec-1970"]["summary"] = "</script><b>x</b>"
        TreeVersion.objects.create(data=data)
        html = self.client.get(self.link.get_absolute_url()).content.decode()
        self.assertNotIn("</script><b>", html)

    def test_gedcom_download(self):
        TreeVersion.objects.create(data=TREE)
        r = self.client.get(self.link.get_absolute_url() + "rodokmen.ged")
        self.assertEqual(r.status_code, 200)
        self.assertIn("0 HEAD", r.content.decode())

    def test_revoked_link_is_404(self):
        url = self.link.get_absolute_url()
        self.link.delete()
        self.assertEqual(self.client.get(url).status_code, 404)


class TimelineViewTests(TestCase):
    def setUp(self):
        self.url = ShareLink.objects.create(note="test").get_absolute_url()

    def test_timeline_page(self):
        for path in ("osa/", "osa/index.html"):
            r = self.client.get(self.url + path)
            self.assertEqual(r.status_code, 200)
            self.assertEqual(r["X-Robots-Tag"], "noindex, nofollow")
            self.assertContains(r, "Šebíkové z Hlubočep")

    def test_timeline_image(self):
        r = self.client.get(self.url + "osa/img/region_1vm.jpg")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r["Content-Type"], "image/jpeg")
        r.close()

    def test_unknown_image_is_404(self):
        for name in ("nic.jpg", "..%2Findex.html", "index.html"):
            self.assertEqual(self.client.get(self.url + "osa/img/" + name).status_code, 404)

    def test_timeline_needs_valid_token(self):
        base = f"/rodokmen/{uuid.uuid4()}/"
        self.assertEqual(self.client.get(base + "osa/").status_code, 404)
        self.assertEqual(self.client.get(base + "osa/img/region_1vm.jpg").status_code, 404)

    def test_tree_under_file_name(self):
        TreeVersion.objects.create(data=TREE)
        r = self.client.get(self.url + "rodokmen.html")
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "osa/index.html")


class SecondTreeTests(TestCase):
    """The Řimnáč tree: own data, own links, no timeline; the Šebík pages are unaffected."""

    def setUp(self):
        TreeVersion.objects.create(data=TREE)  # Šebík
        rimnac = json.loads(json.dumps(TREE))
        rimnac["meta"]["title"] = "Rodokmen Řimnáčových"
        TreeVersion.objects.create(tree="rimnac", data=rimnac)
        self.sebik = ShareLink.objects.create(note="s").get_absolute_url()
        self.rimnac = ShareLink.objects.create(tree="rimnac", note="r").get_absolute_url()

    def test_each_link_shows_its_own_tree(self):
        self.assertContains(self.client.get(self.rimnac), "Rodokmen Řimnáčových")
        self.assertNotContains(self.client.get(self.sebik), "Řimnáčových")

    def test_timeline_link_hidden_and_timeline_404(self):
        html = self.client.get(self.rimnac).content.decode()
        self.assertIn('<a class="tlink" hidden ', html)
        self.assertEqual(self.client.get(self.rimnac + "osa/").status_code, 404)
        self.assertEqual(self.client.get(self.rimnac + "osa/img/region_1vm.jpg").status_code, 404)
        self.assertNotIn('<a class="tlink" hidden ', self.client.get(self.sebik).content.decode())

    def test_gedcom(self):
        self.assertEqual(self.client.get(self.rimnac + "rodokmen.ged").status_code, 200)

    def test_public_map(self):
        r = self.client.get("/sebikove/mapa/")
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "Šebíkové v čase")
        self.assertNotContains(r, "rzp-")

    def test_public_page_stays_sebik(self):
        self.assertEqual(TreeVersion.current().tree, "sebik")
        self.assertNotContains(self.client.get("/sebikove/rodokmen/"), "Řimnáčových")

    def test_link_without_uploaded_tree(self):
        TreeVersion.objects.filter(tree="rimnac").delete()
        self.assertContains(self.client.get(self.rimnac), "zatím není nahraný")


class AdminUploadTests(TestCase):
    def setUp(self):
        user = get_user_model().objects.create_superuser("admin", "admin@example.com", "x")
        self.client.force_login(user)

    def post(self, f):
        return self.client.post("/admin/rodokmen/treeversion/add/", {"json_file": f, "tree": "sebik", "note": "test"},
                                follow=True)

    def test_valid_upload_creates_version(self):
        r = self.post(upload("rodokmen.json", json.dumps(TREE).encode()))
        self.assertEqual(r.status_code, 200)
        v = TreeVersion.current()
        self.assertEqual(v.people_count, 2)
        self.assertEqual(v.note, "test")
        self.assertEqual(v.tree, "sebik")

    def test_upload_to_second_tree(self):
        self.client.post("/admin/rodokmen/treeversion/add/",
                         {"json_file": upload("rodokmen.json", json.dumps(TREE).encode()), "tree": "rimnac"}, follow=True)
        self.assertIsNone(TreeVersion.current("sebik"))
        self.assertEqual(TreeVersion.current("rimnac").people_count, 2)

    def test_invalid_json_is_rejected(self):
        r = self.post(upload("rodokmen.json", b"{nope"))
        self.assertContains(r, "není platný JSON")
        self.assertFalse(TreeVersion.objects.exists())

    def test_data_errors_are_rejected(self):
        bad = json.loads(json.dumps(TREE))
        bad["people"]["test-ja-2000"]["birthday"] = "2000"
        r = self.post(upload("rodokmen.json", json.dumps(bad).encode()))
        self.assertContains(r, "neznámé pole")
        self.assertFalse(TreeVersion.objects.exists())


class ShortLinkTests(TestCase):
    STATE = "m=rodokmen&o=sebik-karel-1898&ts=sebik-josef-1865&tk=sebik-vaclav-1924|z8129783a&tv=133,-95,1063"

    def create(self, state=None, **kw):
        return self.client.post("/sebikove/short/", json.dumps({"s": self.STATE if state is None else state}), content_type="application/json", **kw)

    def test_create_and_open(self):
        r = self.create()
        self.assertEqual(r.status_code, 200)
        code = r.json()["code"]
        self.assertEqual(len(code), 8)
        self.assertTrue(r.json()["url"].endswith("/sebikove/short/?" + code))
        for url in (f"/sebikove/short/?{code}", f"/sebikove/short/{code}/", f"/sebikove/short/?{code.upper()}"):
            r = self.client.get(url)
            self.assertEqual(r.status_code, 302)
            self.assertEqual(unquote(r["Location"]), "/sebikove/mapa/#" + self.STATE)   # prohlížeč dekóduje %7C zpět na |
        self.assertEqual(ShortLink.objects.get(code=code).hits, 3)

    def test_same_state_same_code(self):
        self.assertEqual(self.create().json()["code"], self.create().json()["code"])
        self.assertEqual(ShortLink.objects.count(), 1)

    def test_bots_are_not_counted(self):
        code = self.create().json()["code"]
        self.client.get(f"/sebikove/short/?{code}", HTTP_USER_AGENT="Slackbot-LinkExpanding 1.0")
        self.assertEqual(ShortLink.objects.get(code=code).hits, 0)

    def test_rejects_bad_state(self):
        for bad in ("", "javascript:alert(1)", "o=x&evil=1", "o=<script>", "m=rodokmen&m=zminky", "o=" + "a" * 3000):
            self.assertEqual(self.create(bad).status_code, 400, bad)
        self.assertEqual(ShortLink.objects.count(), 0)

    def test_rejects_foreign_origin(self):
        self.assertEqual(self.create(HTTP_ORIGIN="https://evil.example").status_code, 403)

    def test_unknown_code(self):
        self.assertEqual(self.client.get("/sebikove/short/?abcdefgh").status_code, 404)
        self.assertEqual(self.client.get("/sebikove/short/?x").status_code, 404)
        self.assertEqual(self.client.get("/sebikove/short/").status_code, 404)

    def test_admin_lists_links(self):
        code = self.create().json()["code"]
        self.client.get(f"/sebikove/short/?{code}")
        self.client.force_login(get_user_model().objects.create_superuser("a2", "a2@example.com", "x"))
        r = self.client.get("/admin/rodokmen/shortlink/")
        self.assertContains(r, code)
        self.assertEqual(self.client.get(f"/admin/rodokmen/shortlink/{ShortLink.objects.get().pk}/change/").status_code, 200)


class PublicHomeTests(TestCase):
    def test_home_has_intro_and_links(self):
        r = self.client.get("/sebikove/")
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "Petr Šebík")
        self.assertContains(r, 'href="mapa/"')
        self.assertNotContains(r, 'href="rodokmen/"')
        self.assertContains(r, "Co už o nás víme")
        self.assertNotContains(r, "{{FACTS}}")

    def test_tree_moved(self):
        self.assertEqual(self.client.get("/sebikove/rodokmen/").status_code, 200)


class VisitTrackingTests(TestCase):
    def post(self, body, ua="Mozilla/5.0 (X11; Linux) Chrome/120", **kw):
        import json as _json
        return self.client.post("/sebikove/t/", data=body if isinstance(body, str) else _json.dumps(body),
                                content_type="text/plain", HTTP_USER_AGENT=ua, **kw)

    def ev(self, **kw):
        return {"sid": "abcdef12xy", "page": "mapa", "kind": "osoba", "detail": "Karel Šebík 1898 [sebik-karel-1898]", **kw}

    def test_records_event_without_ip(self):
        self.assertEqual(self.post(self.ev(mobile=True, ref="example.org")).status_code, 204)
        e = VisitEvent.objects.get()
        self.assertEqual((e.sid, e.page, e.kind, e.mobile, e.referrer), ("abcdef12xy", "mapa", "osoba", True, "example.org"))
        self.assertFalse(any("ip" in f.name for f in VisitEvent._meta.get_fields()))

    def test_bad_input_and_bots_dropped(self):
        for body in (self.ev(sid="x"), self.ev(page="admin"), self.ev(kind="smaz"), "not json", self.ev(ref="evil.com/<script>")):
            self.post(body)
        self.post(self.ev(), ua="Googlebot/2.1")
        self.post(self.ev(), HTTP_ORIGIN="https://evil.example")
        self.assertEqual(VisitEvent.objects.count(), 1)   # jen ta s neplatným ref, ale s prázdným referrerem
        self.assertEqual(VisitEvent.objects.get().referrer, "")

    def test_get_does_not_record_and_session_limit(self):
        self.client.get("/sebikove/t/")
        for _ in range(305):
            self.post(self.ev(sid="limit00000"))
        self.assertEqual(VisitEvent.objects.filter(sid="limit00000").count(), 300)

    def test_admin_summary_and_session_filter(self):
        from django.contrib.auth import get_user_model
        self.post(self.ev(kind="open", detail="")); self.post(self.ev(sid="other00000"))
        u = get_user_model().objects.create_superuser("a", "a@example.com", "pw")
        self.client.force_login(u)
        r = self.client.get("/admin/rodokmen/visitevent/")
        self.assertContains(r, "Souhrn")
        self.assertEqual(self.client.get("/admin/rodokmen/visitevent/?sid=other00000").status_code, 200)
        self.assertEqual(self.client.post("/sebikove/t/", data="{}", content_type="text/plain").status_code, 204)   # přihlášený se nepočítá


@override_settings(RODOKMEN_ID_SECRET="k" * 40)
class FullMapForLoggedInTests(TestCase):
    DATA = {
        "meta": {"root": "novak-jan-1990", "branch": {"title": "T"}},
        "sources": {"fb": {"title": "Facebook – profil", "type": "social", "url": "https://www.facebook.com/jan.novak.tajny"},
                    "matrika": {"title": "Matrika", "type": "parish"}},
        "people": {
            "novak-jan-1990": {"given": "Jan", "surname": "Novák", "sex": "M", "birth": {"date": "1990-05-17", "place": "Praha"},
                               "summary": "Tajný popisek Jana", "notes": ["Tajná poznámka č. 1"], "status": "family",
                               "cite": [{"source": "fb", "where": "profil"}]},
            "novak-karel-1850": {"given": "Karel", "surname": "Novák", "sex": "M", "birth": {"date": "1850"}, "death": {"date": "1910"}},
        },
        "unions": [],
    }

    def setUp(self):
        TreeVersion.objects.create(tree="sebik", data=self.DATA)

    def test_anonymous_gets_plain_404(self):
        r = self.client.get("/sebikove/mapa/plna/")
        unknown = self.client.get("/sebikove/mapa/neexistuje/")
        self.assertEqual(r.status_code, 404)
        self.assertEqual(r.status_code, unknown.status_code)
        self.assertNotContains(r, "Novák", status_code=404)
        self.assertEqual(self.client.post("/sebikove/mapa/plna/").status_code, 404)
        self.assertNotIn("Location", r.headers)   # žádné přesměrování na přihlášení

    def test_logged_in_gets_full_data_not_cacheable(self):
        from django.contrib.auth import get_user_model
        from .plna import map_id

        self.client.force_login(get_user_model().objects.create_user("rodina", password="x"))
        r = self.client.get("/sebikove/mapa/plna/")
        self.assertEqual(r.status_code, 200)
        self.assertIn("no-store", r["Cache-Control"])
        self.assertIn("private", r["Cache-Control"])
        self.assertIn("Cookie", r["Vary"])
        body = r.json()
        e = body["osoby"][map_id("novak-jan-1990")]
        self.assertEqual((e["n"], e["ex"], e["sum"], e["pozn"]), ("Jan Novák", "* 17. 5. 1990", "Tajný popisek Jana", "Tajná poznámka č. 1"))
        self.assertEqual(body["zdroje"]["fb"]["u"], "https://www.facebook.com/jan.novak.tajny")
        self.assertNotIn(map_id("novak-karel-1850"), body["osoby"])   # starší osoby jsou ve veřejné mapě celé
        self.assertNotIn("novak-jan-1990", r.content.decode())        # ani skutečné id

    def test_inactive_user_gets_404(self):
        from django.contrib.auth import get_user_model

        u = get_user_model().objects.create_user("x", password="x", is_active=False)
        self.client.force_login(u)
        self.assertEqual(self.client.get("/sebikove/mapa/plna/").status_code, 404)

    def test_public_pages_never_contain_full_data(self):
        for url in ("/sebikove/", "/sebikove/rodokmen/", "/sebikove/mapa/"):
            body = self.client.get(url).content.decode()
            for secret in ("Tajný popisek", "Tajná poznámka", "jan.novak.tajny", "17. 5. 1990", "1990-05-17"):
                self.assertNotIn(secret, body, f"{url} prozradil {secret}")
        from .views import MAPA_FILE
        if MAPA_FILE.exists():
            self.assertNotIn("facebook.com", MAPA_FILE.read_text(encoding="utf-8"))


class MapIdSecretTests(TestCase):
    def test_without_secret_nothing_is_served_or_guessable(self):
        from .plna import full_overlay, map_id

        with override_settings(RODOKMEN_ID_SECRET=""):
            self.assertIsNone(map_id("sebik-jan-1990"))
            self.assertEqual(full_overlay({"people": {"a-1990": {"given": "A", "surname": "B", "birth": {"date": "1990"}}}}, 2026), {"osoby": {}, "zdroje": {}})

    def test_id_depends_on_secret_and_is_not_a_plain_hash(self):
        import hashlib

        from .plna import map_id

        with override_settings(RODOKMEN_ID_SECRET="a" * 40):
            a = map_id("sebik-jan-1990")
        with override_settings(RODOKMEN_ID_SECRET="b" * 40):
            b = map_id("sebik-jan-1990")
        self.assertNotEqual(a, b)
        self.assertNotEqual(a, "z" + hashlib.sha1(b"sebik-jan-1990").hexdigest()[:8])   # není to holý hash id


class TimelineStoredInDatabaseTests(TestCase):
    def test_timeline_served_from_database_and_not_without_token(self):
        from .models import TimelinePage

        link = ShareLink.objects.create(tree="sebik")
        TimelinePage.objects.create(html="<html><body>OSA-Z-DATABAZE</body></html>")
        r = self.client.get(f"/rodokmen/{link.token}/osa/")
        self.assertContains(r, "OSA-Z-DATABAZE")
        self.assertEqual(self.client.get(f"/rodokmen/{uuid.uuid4()}/osa/").status_code, 404)


@override_settings(RODOKMEN_ID_SECRET="k" * 40)
class OutsideTreePeopleTests(TestCase):
    def test_names_outside_tree_only_for_logged_in(self):
        from django.contrib.auth import get_user_model

        from .models import OutsideTreePeople

        OutsideTreePeople.objects.create(data={"osoby": {"zabcdef12": {"n": "Josef Tajný", "ex": "* 1. 1. 1970"}}})
        self.assertEqual(self.client.get("/sebikove/mapa/plna/").status_code, 404)
        u = get_user_model().objects.create_user("clen", password="x" * 12)
        self.client.force_login(u)
        r = self.client.get("/sebikove/mapa/plna/")
        self.assertEqual(r.json()["osoby"]["zabcdef12"], {"n": "Josef Tajný", "ex": "* 1. 1. 1970"})
        self.client.logout()
        for url in ("/sebikove/", "/sebikove/mapa/", "/sebikove/rodokmen/"):
            self.assertNotContains(self.client.get(url), "Josef Tajný")


class RootRedirectTests(TestCase):
    def test_root_goes_to_sebikove_and_admin_view_site_stays_on_shopping_list(self):
        from django.contrib import admin

        r = self.client.get("/")
        self.assertEqual((r.status_code, r["Location"]), (302, "/sebikove/"))
        self.assertEqual(admin.site.site_url, "/shopping/list/")
        self.assertIn(self.client.get("/shopping/list/").status_code, (200, 302))   # the route exists
