import uuid

from django.conf import settings
from django.db import models, transaction
from django.urls import reverse
from django.utils import timezone


class HouseVersion(models.Model):
    """One uploaded build of the 3D walk; the newest one is what every share link shows.

    The files live in the database: the git repository is public and media/ is served without login, and the model
    is an exact floor plan of a real house. Older versions stay, so a bad upload is rolled back by deleting the newest.
    """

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
    def current(cls):
        return cls.objects.first()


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
    """Secret address of the 3D walk: /dum/<token>/. Anyone with the link can open it, no login.

    Delete a link to revoke it; add a new one to get a fresh address.
    """

    token = models.UUIDField("token", default=uuid.uuid4, unique=True, editable=False)
    note = models.CharField("komu / k čemu", max_length=255, blank=True)
    created_at = models.DateTimeField("vytvořeno", auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "odkaz na 3D dům"
        verbose_name_plural = "odkazy na 3D dům"

    def __str__(self):
        return self.note or str(self.token)

    def get_absolute_url(self):
        return reverse("dum3d", args=[self.token])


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
