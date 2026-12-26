import gzip
import io
import json
import uuid
import zipfile
from unittest import mock

from asgiref.sync import async_to_sync
from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import DatabaseError
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone

from .management.commands.dum3d_live import link_exists, save_chat
from .models import HouseFile, HouseLink, HouseLook, HouseMessage, HouseOpening, HouseVariant, HouseVersion, HouseVisit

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

    def upload(self, files=FILES, house="main"):
        return self.client.post("/admin/dum3d/houseversion/add/", {"house": house, "zip_file": make_zip(files), "note": ""})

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
        r = self.client.post("/admin/dum3d/houseversion/add/", {"house": "main", "zip_file": SimpleUploadedFile("a.zip", b"nic")})
        self.assertContains(r, "není platný zip")
        self.assertFalse(HouseVersion.objects.exists())

    def test_link_is_generated_in_admin(self):
        self.client.post("/admin/dum3d/houselink/add/", {"house": "main", "note": "teta"})
        link = HouseLink.objects.get(note="teta")
        self.assertNotEqual(link.token, self.link.token)
        self.assertContains(self.client.get("/admin/dum3d/houselink/"), link.get_absolute_url())
        self.upload()
        self.assertContains(self.client.get("/admin/dum3d/houseversion/"), "MB")
        self.assertEqual(self.client.get(f"/admin/dum3d/houseversion/{HouseVersion.current().pk}/change/").status_code, 200)

    def test_houses_do_not_mix(self):
        self.client.post("/admin/dum3d/houselink/add/", {"house": "dagmar", "note": "katalog"})
        link = HouseLink.objects.get(note="katalog")
        url = link.get_absolute_url()
        self.upload()
        self.assertContains(self.client.get(url), "zatím není nahraný")
        self.assertEqual(self.client.get(url + "assets/app-abc123.js").status_code, 404)
        self.upload({"index.html": b"dagmar", "assets/d-1.js": b"1"}, "dagmar")
        self.assertEqual(self.client.get(url).content, b"dagmar")
        self.assertEqual(self.client.get(self.url).content, FILES["index.html"])
        self.assertEqual(self.client.get(self.url + "assets/d-1.js").status_code, 404)
        # both are the shown version of their house
        self.assertContains(self.client.get("/admin/dum3d/houseversion/"), "icon-yes", 2)
        # saved colours, variants and shared walks belong only to the main house
        for name in ("vzhled", "varianty"):
            self.assertEqual(self.client.get(url + name).status_code, 404)
        self.assertFalse(async_to_sync(link_exists)(str(link.token)))
        self.assertTrue(async_to_sync(link_exists)(str(self.link.token)))
        # the address keeps its house
        page = f"/admin/dum3d/houselink/{link.pk}/change/"
        self.assertEqual(self.client.get(page).status_code, 200)
        self.assertEqual(self.client.post(page, {"house": "main", "note": "jiná"}).status_code, 302)
        link.refresh_from_db()
        self.assertEqual((link.house, link.note), ("dagmar", "jiná"))

    def test_link_for_one_is_not_shared_or_recorded(self):
        self.client.post("/admin/dum3d/houselink/add/", {"house": "main", "note": "firma"})   # shared not ticked
        link = HouseLink.objects.get(note="firma")
        url = link.get_absolute_url()
        self.assertEqual(url, f"/dum/prohlidka/{link.token}/")
        self.upload()
        for name, data in FILES.items():
            self.assertEqual(self.client.get(url + ("" if name == "index.html" else name)).content, data)
        # each link works only at its own address, and the live server refuses the one that is not shared
        self.assertEqual(self.client.get(f"/dum/{link.token}/").status_code, 404)
        self.assertEqual(self.client.get(f"/dum/prohlidka/{self.link.token}/").status_code, 404)
        self.assertFalse(async_to_sync(link_exists)(str(link.token)))
        # saved colours are read, but not even a superuser changes them here
        HouseLook.change({"floor": 2}, None)
        self.assertEqual(self.client.get(url + "vzhled").json(), {"look": {"floor": 2}, "admin": False})
        r = self.client.post(url + "vzhled", json.dumps({"floor": 1}), content_type="application/json")
        self.assertEqual((r.status_code, HouseLook.current()), (403, {"floor": 2}))
        self.assertEqual(self.client.get(url + "varianty").status_code, 404)
        self.assertEqual(self.client.get(f"/admin/dum3d/houselink/{link.pk}/change/").status_code, 200)

    def test_openings_are_logged(self):
        solo = HouseLink.objects.create(note="firma", shared=False)
        dagmar = HouseLink.objects.create(note="katalog", house="dagmar")
        self.upload()
        self.upload(house="dagmar")
        phone = {"User-Agent": "Mozilla/5.0 (Linux; Android 15) Chrome/140"}
        self.client.get(solo.get_absolute_url(), headers=phone)   # the owner does not count
        self.assertContains(self.client.get("/admin/dum3d/houselink/"), "zatím ne", 3)
        guest = Client(headers=phone)
        for link in (solo, dagmar, dagmar, self.link):
            guest.get(link.get_absolute_url())
        guest.get(dagmar.get_absolute_url() + "assets/app-abc123.js")
        guest.head(dagmar.get_absolute_url())
        guest.get(dagmar.get_absolute_url(), headers={"User-Agent": "Slackbot-LinkExpanding 1.0"})
        self.assertEqual([o.link for o in HouseOpening.objects.all()], [self.link, dagmar, dagmar, solo])
        self.assertContains(self.client.get("/admin/dum3d/houselink/"), "2×, naposledy")
        self.assertContains(self.client.get("/admin/dum3d/houseopening/"), "katalog")
        with mock.patch.object(HouseOpening.objects, "create", side_effect=DatabaseError):
            self.assertEqual(guest.get(solo.get_absolute_url()).status_code, 200)

    def test_house_has_to_be_picked(self):
        form = self.client.get("/admin/dum3d/houselink/add/").context["adminform"].form
        self.assertIsNone(form["house"].value())
        self.assertEqual(self.client.post("/admin/dum3d/houselink/add/", {"note": "x"}).status_code, 200)
        self.assertEqual(self.client.post("/admin/dum3d/houseversion/add/", {"zip_file": make_zip(FILES)}).status_code, 200)
        self.assertEqual((HouseLink.objects.count(), HouseVersion.objects.count()), (1, 0))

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

    def test_only_superuser_saves_variants(self):
        url = self.url + "varianty"

        def post(data, client=None, **headers):
            return (client or self.client).post(url, json.dumps(data), content_type="application/json", headers=headers)

        good = {"name": "  Tmavá <b> ", "place": "kuchyne", "state": {"kitchen": 3, "uchytky.1.12-kuchyne": 0},
                "view": [4.6, 11.5, 1.6, 3.8, -0.1], "image": "data:image/jpeg;base64,/9j/AA==", "note": "240 tisíc"}
        strict = Client(enforce_csrf_checks=True)
        strict.force_login(get_user_model().objects.get(username="spravce"))
        self.assertEqual(post(good, strict).status_code, 403)
        csrf = strict.get(self.url + "vzhled").json()["csrf"]
        data = post(good, strict, **{"X-CSRFToken": csrf}).json()
        pk = data["saved"]
        self.assertEqual(data["variants"], [good | {"id": pk, "name": "Tmavá <b>"}])
        for bad in ([], {}, good | {"name": " "}, good | {"place": "../x"}, good | {"state": {}},
                    good | {"state": {"kitchen": "x"}}, good | {"image": "https://example.com/a.jpg"},
                    good | {"image": 'data:image/jpeg;base64,"onerror='}, good | {"id": "1"},
                    good | {"image": "data:image/jpeg;base64," + "A" * 70000}, {"name": "jen název"}):
            self.assertEqual(post(bad).status_code, 400, bad)
        self.assertEqual(post({"id": pk + 1, "name": "x"}).status_code, 404)
        changed = post({"id": pk, "name": "Grafitová"}).json()["variants"]
        self.assertEqual((changed[0]["name"], changed[0]["note"], changed[0]["state"]), ("Grafitová", "240 tisíc", good["state"]))
        self.assertContains(self.client.get("/admin/dum3d/housevariant/"), "Grafitová")
        self.assertEqual(self.client.get(f"/admin/dum3d/housevariant/{pk}/change/").status_code, 200)

        self.client.logout()
        self.assertEqual(self.client.get(url).json()["variants"], changed)
        for data in (good, {"id": pk, "delete": True}):
            self.assertEqual(post(data).status_code, 403)
        self.client.force_login(get_user_model().objects.create_user("clen", password="x", is_staff=True))
        self.assertEqual(post(good).status_code, 403)
        self.assertEqual(HouseVariant.objects.count(), 1)
        self.client.force_login(get_user_model().objects.get(username="spravce"))
        self.assertEqual(post({"id": pk, "delete": True}).json()["variants"], [])
        self.link.delete()
        self.assertEqual(self.client.get(url).status_code, 404)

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
        for bad in ([], {}, {"terasa": "x"}, {"<b>": 1, "terasa": 2}, {f"k{i}": 1 for i in range(700)}):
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
