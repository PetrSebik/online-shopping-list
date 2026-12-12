import json
import uuid

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase

from .models import ShareLink, TreeVersion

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

    def test_public_page_stays_sebik(self):
        self.assertEqual(TreeVersion.current().tree, "sebik")
        self.assertNotContains(self.client.get("/sebikove/"), "Řimnáčových")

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
