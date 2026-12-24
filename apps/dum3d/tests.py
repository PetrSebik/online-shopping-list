import gzip
import io
import json
import uuid
import zipfile

from asgiref.sync import async_to_sync
from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone

from .management.commands.dum3d_live import save_chat
from .models import HouseFile, HouseLink, HouseLook, HouseMessage, HouseVersion, HouseVisit

FILES = {"index.html": b"<!doctype html><title>3D</title>", "assets/app-abc123.js": b"console.log(1)",
         "assets/tex-abc123.webp": b"RIFFxxxxWEBP"}


def make_zip(files):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as z:
        for name, data in files.items():
            z.writestr(name, data)
    return SimpleUploadedFile("dum.zip", buffer.getvalue(), content_type="application/zip")


class HouseTests(TestCase):
    def setUp(self):
        self.link = HouseLink.objects.create(note="babička")
        self.url = self.link.get_absolute_url()
        self.client.force_login(get_user_model().objects.create_superuser("spravce", password="x"))

    def upload(self, files=FILES):
        return self.client.post("/admin/dum3d/houseversion/add/", {"zip_file": make_zip(files), "note": ""})

    def test_admin_upload_and_view_without_login(self):
        self.assertEqual(self.upload().status_code, 302)
        self.client.logout()
        r = self.client.get(self.url)
        self.assertEqual(r.content, FILES["index.html"])
        self.assertEqual(r["X-Robots-Tag"], "noindex, nofollow")
        self.assertEqual(r["Referrer-Policy"], "no-referrer")
        self.assertIn("no-cache", r["Cache-Control"])
        r = self.client.get(self.url + "assets/tex-abc123.webp")
        self.assertEqual((r.content, r["Content-Type"]), (FILES["assets/tex-abc123.webp"], "image/webp"))
        self.assertIn("immutable", r["Cache-Control"])

    def test_text_files_are_gzipped_when_accepted(self):
        self.upload()
        name = self.url + "assets/app-abc123.js"
        self.assertEqual(self.client.get(name).content, FILES["assets/app-abc123.js"])
        r = self.client.get(name, headers={"Accept-Encoding": "gzip"})
        self.assertEqual((r["Content-Encoding"], r.content[:2]), ("gzip", b"\x1f\x8b"))

    def test_unknown_or_deleted_link_is_404(self):
        self.upload()
        self.assertEqual(self.client.get(f"/dum/{uuid.uuid4()}/").status_code, 404)
        self.assertEqual(self.client.get(f"/dum/{uuid.uuid4()}/assets/app-abc123.js").status_code, 404)
        self.assertEqual(self.client.get("/dum/").status_code, 404)
        self.link.delete()
        self.assertEqual(self.client.get(self.url).status_code, 404)
        self.assertEqual(self.client.get(self.url + "assets/app-abc123.js").status_code, 404)

    def test_missing_file_and_no_upload(self):
        self.assertContains(self.client.get(self.url), "zatím není nahraný")
        self.upload()
        self.assertEqual(self.client.get(self.url + "../../conf/settings.py").status_code, 404)

    def test_newest_version_wins_and_delete_rolls_back(self):
        self.upload()
        self.upload({**FILES, "index.html": b"nova"})
        self.assertEqual(self.client.get(self.url).content, b"nova")
        HouseVersion.current().delete()
        self.assertEqual(self.client.get(self.url).content, FILES["index.html"])
        self.assertEqual(HouseFile.objects.count(), len(FILES))

    def test_bad_archives_are_rejected(self):
        for files in ({"dist/index.html": b""}, {**FILES, "run.php": b""}):
            self.assertEqual(self.upload(files).status_code, 200)
        r = self.client.post("/admin/dum3d/houseversion/add/", {"zip_file": SimpleUploadedFile("a.zip", b"nic")})
        self.assertContains(r, "není platný zip")
        self.assertFalse(HouseVersion.objects.exists())

    def test_link_is_generated_in_admin(self):
        self.client.post("/admin/dum3d/houselink/add/", {"note": "teta"})
        link = HouseLink.objects.get(note="teta")
        self.assertNotEqual(link.token, self.link.token)
        self.assertContains(self.client.get("/admin/dum3d/houselink/"), link.get_absolute_url())
        self.upload()
        self.assertContains(self.client.get("/admin/dum3d/houseversion/"), "MB")
        self.assertEqual(self.client.get(f"/admin/dum3d/houseversion/{HouseVersion.current().pk}/change/").status_code, 200)

    def test_replay_is_only_for_superuser(self):
        self.upload()
        visit = HouseVisit.objects.create(link=self.link, name="</script>", seconds=61)
        visit.parts.create(number=1, data=gzip.compress(b'[1.5,"s",{"fire":true}]'))
        visit.parts.create(number=0, data=gzip.compress(b'[0,"start",{}]\n[1,"me",[1,2,3,4,5],null]'))
        url = visit.get_absolute_url()
        self.assertEqual(self.client.get(url).content, FILES["index.html"])
        self.assertEqual(self.client.get(url + "assets/app-abc123.js").content, FILES["assets/app-abc123.js"])
        data = json.loads(gzip.decompress(self.client.get(url + "data").content))
        self.assertEqual([e[1] for e in data["events"]], ["start", "me", "s"])
        self.assertEqual((data["visit"]["name"], data["visit"]["seconds"]), ("</script>", 61))
        self.assertContains(self.client.get("/admin/dum3d/housevisit/"), url)
        self.assertContains(self.client.get(f"/admin/dum3d/housevisit/{visit.pk}/change/"), "1:01")
        self.link.delete()   # the log stays when a link is revoked
        self.assertEqual(self.client.get(url).status_code, 200)
        self.client.force_login(get_user_model().objects.create_user("clen", password="x", is_staff=True))
        for name in ("", "data", "assets/app-abc123.js"):
            self.assertEqual(self.client.get(url + name).status_code, 404)
        self.client.logout()
        for name in ("", "data", "assets/app-abc123.js"):
            self.assertRedirects(self.client.get(url + name), f"/login/?next={url}{name}", fetch_redirect_response=False)

    def test_chat_history_in_admin_outlives_the_visit(self):
        visit = HouseVisit.objects.create(link=self.link, name="Petr")
        async_to_sync(save_chat)(visit.pk, [(timezone.now(), False, "<b>Ahoj</b>"), (timezone.now(), True, "Koberec → Terakota")])
        async_to_sync(save_chat)(visit.pk + 1, [(timezone.now(), False, "smazaná návštěva")])
        url = reverse("admin:dum3d_housemessage_changelist")
        response = self.client.get(url)
        self.assertContains(response, "&lt;b&gt;Ahoj&lt;/b&gt;")
        self.assertContains(response, "Koberec → Terakota")
        self.assertContains(response, visit.get_absolute_url())
        self.assertNotContains(response, "smazaná návštěva")
        visit.delete()
        self.assertContains(self.client.get(url + "?is_note__exact=1"), "Koberec → Terakota")
        self.assertEqual(HouseMessage.objects.count(), 2)

    def test_only_superuser_saves_the_look(self):
        url = self.url + "vzhled"

        def post(client, data, **headers):
            return client.post(url, json.dumps(data), content_type="application/json", headers=headers)

        strict = Client(enforce_csrf_checks=True)
        strict.force_login(get_user_model().objects.get(username="spravce"))
        self.assertEqual(post(strict, {"terasa": 1}).status_code, 403)
        token = strict.get(url).json()["csrf"]
        self.assertEqual(post(strict, {"terasa": 1, "strop.1.04": 2}, **{"X-CSRFToken": token}).status_code, 200)
        self.assertEqual(post(self.client, {"terasa": 4}).json()["look"], {"terasa": 4, "strop.1.04": 2})
        for bad in ([], {}, {"terasa": "x"}, {"<b>": 1, "terasa": 2}, {f"k{i}": 1 for i in range(400)}):
            self.assertEqual(post(self.client, bad).status_code, 400)
        self.assertContains(self.client.get("/admin/dum3d/houselook/"), "spravce")

        self.client.logout()
        self.assertEqual(self.client.get(url).json(), {"look": {"terasa": 4, "strop.1.04": 2}, "admin": False})
        self.assertEqual(post(self.client, {"terasa": 0}).status_code, 403)
        self.client.force_login(get_user_model().objects.create_user("clen", password="x", is_staff=True))
        self.assertEqual(post(self.client, {"terasa": 0}).status_code, 403)
        self.assertEqual(HouseLook.current()["terasa"], 4)
        self.link.delete()
        self.assertEqual(self.client.get(url).status_code, 404)
