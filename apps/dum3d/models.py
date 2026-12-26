import uuid

from django.conf import settings
from django.db import models, transaction
from django.urls import reverse
from django.utils import timezone


class House(models.TextChoices):
    """Which house an upload and a link belong to. A link never shows files of another house.

    Only MAIN has shared walks, chat, recordings, saved colours and variants; the others are just the uploaded page.
    """

    MAIN = "main", "Náš dům"
    DAGMAR = "dagmar", "Dagmar"


class HouseVersion(models.Model):
    """One uploaded build of a 3D house; the newest one of the house is what its share links show.

    The files live in the database: the git repository is public and media/ is served without login, and the model
    is an exact floor plan of a real house. Older versions stay, so a bad upload is rolled back by deleting the newest.
    """

    house = models.CharField("dům", max_length=16, choices=House, default=House.MAIN)
    note = models.CharField("poznámka", max_length=255, blank=True)
    uploaded_at = models.DateTimeField("nahráno", auto_now_add=True)
    uploaded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, verbose_name="nahrál", null=True, blank=True, on_delete=models.SET_NULL
    )

    class Meta:
        ordering = ["-uploaded_at", "-id"]
        verbose_name = "verze modelu"
        verbose_name_plural = "verze modelu"

    def __str__(self):
        return f"{self.uploaded_at:%d. %m. %Y %H:%M}"

    @classmethod
    def current(cls, house=House.MAIN):
        return cls.objects.filter(house=house).first()


class HouseFile(models.Model):
    """One file of an uploaded build, stored the way it is sent (text files already gzipped)."""

    version = models.ForeignKey(HouseVersion, on_delete=models.CASCADE, related_name="files")
    name = models.CharField(max_length=200)
    size = models.PositiveIntegerField()
    gzipped = models.BooleanField(default=False)
    data = models.BinaryField()

    class Meta:
        constraints = [models.UniqueConstraint(fields=["version", "name"], name="dum3d_unique_file")]


class HouseLink(models.Model):
    """Secret address of one 3D house: /dum/<token>/. Anyone with the link can open it, no login.

    Delete a link to revoke it; add a new one to get a fresh address.
    A link that is not shared is /dum/prohlidka/<token>/: everybody walks alone, is not asked for a name and what
    they do is not recorded, only the time of opening (HouseOpening). The page itself recognises it by the address.
    """

    token = models.UUIDField("token", default=uuid.uuid4, unique=True, editable=False)
    house = models.CharField("dům", max_length=16, choices=House, default=House.MAIN)
    shared = models.BooleanField(
        "společná procházka", default=True,
        help_text="Lidé se v domě vidí, píšou si a jejich návštěvy se nahrávají. Bez zaškrtnutí si dům každý projde sám, "
                  "nezadává jméno a zapíše se jen čas otevření. Týká se jen našeho domu.",
    )
    note = models.CharField("komu / k čemu", max_length=255, blank=True)
    created_at = models.DateTimeField("vytvořeno", auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "odkaz na 3D dům"
        verbose_name_plural = "odkazy na 3D dům"

    def __str__(self):
        return self.note or str(self.token)

    def get_absolute_url(self):
        return reverse("dum3d" if self.shared else "dum3d_solo", args=[self.token])


class HouseOpening(models.Model):
    """Somebody opened the page of a link. Only the time is kept, nothing about the person or their device."""

    link = models.ForeignKey(HouseLink, verbose_name="odkaz", on_delete=models.CASCADE, related_name="openings")
    opened_at = models.DateTimeField("čas", auto_now_add=True, db_index=True)

    class Meta:
        ordering = ["-opened_at", "-id"]
        verbose_name = "otevření odkazu"
        verbose_name_plural = "otevření odkazů"

    def __str__(self):
        return f"{self.link}, {timezone.localtime(self.opened_at):%d. %m. %Y %H:%M}"


class HouseLook(models.Model):
    """The colours every walk starts with. A superuser saves them just by changing colours in the 3D page.

    What other visitors change lives only in the memory of the live server until the last of them leaves.
    There is at most one row; deleting it brings back the original colours of the model.
    """

    state = models.JSONField("barvy", default=dict, blank=True)
    updated_at = models.DateTimeField("změněno", auto_now=True)
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, verbose_name="změnil", null=True, blank=True, on_delete=models.SET_NULL
    )

    class Meta:
        verbose_name = "vzhled domu"
        verbose_name_plural = "vzhled domu"

    def __str__(self):
        return f"{timezone.localtime(self.updated_at):%d. %m. %Y %H:%M}"

    @classmethod
    def current(cls):
        look = cls.objects.filter(pk=1).first()
        return look.state if look else {}

    @classmethod
    def change(cls, changes, user):
        """Merge the changed keys, so two open windows do not overwrite each other's colours."""
        with transaction.atomic():
            look = cls.objects.select_for_update().get_or_create(pk=1)[0]
            look.state = {**look.state, **changes}
            look.updated_by = user
            look.save()


class HouseVariant(models.Model):
    """A named look of one place (kitchen, a room, outside, the whole house) that people switch to in the 3D page.

    Everybody with a link sees them, only a superuser saves them. Like the live server, the site does not know
    what the places and keys mean.
    """

    MAX_COUNT = 100

    name = models.CharField("název", max_length=40)
    note = models.CharField("poznámka", max_length=200, blank=True)
    place = models.CharField("místo", max_length=16)
    state = models.JSONField("barvy a typy", default=dict)
    view = models.JSONField("odkud je fotka", null=True, blank=True)   # [x, y, z, yaw, pitch]
    image = models.TextField("fotka", blank=True)   # small JPEG as a data: address
    created_at = models.DateTimeField("vytvořeno", auto_now_add=True)
    updated_at = models.DateTimeField("změněno", auto_now=True)
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, verbose_name="uložil", null=True, blank=True, on_delete=models.SET_NULL
    )

    class Meta:
        ordering = ["id"]
        verbose_name = "varianta"
        verbose_name_plural = "varianty"

    def __str__(self):
        return self.name

    def public(self):
        return {"id": self.pk, "name": self.name, "note": self.note, "place": self.place, "state": self.state,
                "view": self.view, "image": self.image}


class HouseVisit(models.Model):
    """One visit of the 3D walk with a recording that a superuser can replay. Written by the live server (dum3d_live)."""

    link = models.ForeignKey(HouseLink, verbose_name="odkaz", null=True, blank=True, on_delete=models.SET_NULL)
    name = models.CharField("jméno", max_length=20)
    started_at = models.DateTimeField("začátek", auto_now_add=True, db_index=True)
    seconds = models.FloatField("délka (s)", default=0)

    class Meta:
        ordering = ["-started_at", "-id"]
        verbose_name = "návštěva"
        verbose_name_plural = "návštěvy"

    def __str__(self):
        return f"{self.name}, {timezone.localtime(self.started_at):%d. %m. %Y %H:%M}"

    def get_absolute_url(self):
        return reverse("dum3d_replay", args=[self.pk])


class HouseMessage(models.Model):
    """A chat message of a shared walk, or a note about what somebody changed in the house. Written by dum3d_live.

    It outlives the visit and the link, so the history stays complete.
    """

    link = models.ForeignKey(HouseLink, verbose_name="odkaz", null=True, blank=True, on_delete=models.SET_NULL)
    visit = models.ForeignKey(HouseVisit, verbose_name="návštěva", null=True, blank=True, on_delete=models.SET_NULL)
    written_at = models.DateTimeField("čas", db_index=True)
    name = models.CharField("jméno", max_length=20)
    is_note = models.BooleanField("změna v domě", default=False)
    text = models.CharField("text", max_length=300)

    class Meta:
        ordering = ["-written_at", "-id"]
        verbose_name = "zpráva z chatu"
        verbose_name_plural = "chat"

    def __str__(self):
        return f"{self.name}: {self.text}"


class HouseVisitPart(models.Model):
    """A piece of the recording: gzipped lines of JSON, see recorder.py."""

    visit = models.ForeignKey(HouseVisit, on_delete=models.CASCADE, related_name="parts")
    number = models.PositiveIntegerField()
    data = models.BinaryField()

    class Meta:
        ordering = ["number"]
        constraints = [models.UniqueConstraint(fields=["visit", "number"], name="dum3d_unique_part")]
