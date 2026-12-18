import uuid

from django.conf import settings
from django.db import models
from django.urls import reverse

# Family trees served by this app. Each has its own uploaded data (TreeVersion) and its own secret links (ShareLink).
TREES = [("sebik", "Šebíkové"), ("rimnac", "Řimnáčovi")]


class TreeVersion(models.Model):
    """One uploaded version of rodokmen.json; the newest one is what the tree page shows.

    Older versions are kept so a bad upload can be rolled back by deleting the newest.
    The data lives in the database (not in media/), because media/ is served without login.
    """

    tree = models.CharField("strom", max_length=20, choices=TREES, default="sebik")
    data = models.JSONField("data (rodokmen.json)")
    note = models.CharField("poznámka", max_length=255, blank=True)
    uploaded_at = models.DateTimeField("nahráno", auto_now_add=True)
    uploaded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, verbose_name="nahrál", null=True, blank=True, on_delete=models.SET_NULL
    )

    class Meta:
        ordering = ["-uploaded_at", "-id"]
        verbose_name = "verze rodokmenu"
        verbose_name_plural = "verze rodokmenu"

    def __str__(self):
        return f"{self.get_tree_display()}: {self.uploaded_at:%d. %m. %Y %H:%M} – {self.people_count} osob"

    @property
    def people_count(self):
        return len((self.data or {}).get("people", {}))

    @classmethod
    def current(cls, tree="sebik"):
        return cls.objects.filter(tree=tree).first()


class ShareLink(models.Model):
    """Secret address of one tree: /rodokmen/<token>/. Anyone with the link can view it, no login.

    The token alone decides which tree is shown, so the address does not reveal the family.
    Delete a link to revoke it; add a new one to get a fresh address.
    """

    tree = models.CharField("strom", max_length=20, choices=TREES, default="sebik")
    token = models.UUIDField("token", default=uuid.uuid4, unique=True, editable=False)
    note = models.CharField("komu / k čemu", max_length=255, blank=True)
    created_at = models.DateTimeField("vytvořeno", auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "odkaz na strom"
        verbose_name_plural = "odkazy na strom"

    def __str__(self):
        return self.note or str(self.token)

    def get_absolute_url(self):
        return reverse("rodokmen", args=[self.token])


class ShortLink(models.Model):
    """Short address of one state of the public map: /sebikove/short/?<code>.

    Stores only the part after '#' of the map URL (which person, which branches are open, camera), never a full URL,
    so the short link can lead nowhere but to the public map. Links do not expire.
    """

    code = models.CharField("kód", max_length=8, unique=True, editable=False)
    state = models.TextField("stav mapy (část URL za #)", max_length=3000)
    created_at = models.DateTimeField("vytvořeno", auto_now_add=True)
    hits = models.PositiveIntegerField("otevřeno", default=0)
    last_opened_at = models.DateTimeField("naposledy otevřeno", null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "krátký odkaz na mapu"
        verbose_name_plural = "krátké odkazy na mapu"

    def __str__(self):
        return self.code

    def get_absolute_url(self):
        return reverse("rodokmen_short") + "?" + self.code

    def target_url(self):
        return reverse("rodokmen_public_map") + "#" + self.state



class VisitEvent(models.Model):
    """One anonymous event from a public page: it was opened, or the visitor looked at a person / district / year.

    Privacy: no IP address, cookie, user agent or token is stored. `sid` is a random id the browser makes up for one
    tab session (sessionStorage) so a visit can be read as a path; it is not linked to anyone and disappears with the tab.
    `detail` carries only what the public map shows (living people as an initial and an age decade).
    """

    PAGES = [("uvod", "Úvodní stránka"), ("mapa", "Mapa"), ("rodokmen", "Veřejný rodokmen")]
    KINDS = [("open", "otevřeno"), ("rezim", "režim mapy"), ("osoba", "osoba"), ("okres", "okres"), ("rok", "rok na ose"),
             ("strom", "střed stromu"), ("sdilet", "sdílení")]

    created_at = models.DateTimeField("kdy", auto_now_add=True, db_index=True)
    sid = models.CharField("relace", max_length=20, db_index=True)
    page = models.CharField("stránka", max_length=12, choices=PAGES)
    kind = models.CharField("událost", max_length=10, choices=KINDS)
    detail = models.CharField("co", max_length=160, blank=True)
    mobile = models.BooleanField("mobil", default=False)
    referrer = models.CharField("odkud přišel", max_length=100, blank=True)

    class Meta:
        ordering = ["-created_at", "-id"]
        verbose_name = "událost návštěvy"
        verbose_name_plural = "návštěvy (události)"


class TimelinePage(models.Model):
    """The animated family timeline page (osa/index.html) uploaded in the admin.

    It names real (also living) people, so it must not live in the public git repository; like rodokmen.json it is stored in
    the database. The newest upload is served at /rodokmen/<token>/osa/ (the images stay in apps/rodokmen/osa/img).
    """

    html = models.TextField("HTML časové osy")
    note = models.CharField("poznámka", max_length=255, blank=True)
    uploaded_at = models.DateTimeField("nahráno", auto_now_add=True)
    uploaded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, verbose_name="nahrál", null=True, blank=True, on_delete=models.SET_NULL
    )

    class Meta:
        ordering = ["-uploaded_at", "-id"]
        verbose_name = "časová osa"
        verbose_name_plural = "časová osa"

    @classmethod
    def current(cls):
        return cls.objects.first()


class OutsideTreePeople(models.Model):
    """Full names of people on the public map who are not in the family tree (registers of living people, land registry...).

    Uploaded in the admin as JSON {"osoby": {<map id>: {"n": name, "ex": "* 2. 2. 1963" | null}}}; the keys are the same secret HMAC ids as in
    the public map, so nothing here is reachable without being logged in (see views.mapa_plna_view). Never put this file in git.
    """

    data = models.JSONField("data")
    note = models.CharField("poznámka", max_length=255, blank=True)
    uploaded_at = models.DateTimeField("nahráno", auto_now_add=True)
    uploaded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, verbose_name="nahrál", null=True, blank=True, on_delete=models.SET_NULL
    )

    class Meta:
        ordering = ["-uploaded_at", "-id"]
        verbose_name = "osoby mimo strom"
        verbose_name_plural = "osoby mimo strom"

    @classmethod
    def current(cls):
        return cls.objects.first()
