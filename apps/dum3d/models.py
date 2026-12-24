import uuid

from django.conf import settings
from django.db import models
from django.urls import reverse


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
