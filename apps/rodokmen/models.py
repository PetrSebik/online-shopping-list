import uuid

from django.conf import settings
from django.db import models
from django.urls import reverse


class TreeVersion(models.Model):
    """One uploaded version of rodokmen.json; the newest one is what the tree page shows.

    Older versions are kept so a bad upload can be rolled back by deleting the newest.
    The data lives in the database (not in media/), because media/ is served without login.
    """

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
        return f"{self.uploaded_at:%d. %m. %Y %H:%M} – {self.people_count} osob"

    @property
    def people_count(self):
        return len((self.data or {}).get("people", {}))

    @classmethod
    def current(cls):
        return cls.objects.first()


class ShareLink(models.Model):
    """Secret address of the tree: /rodokmen/<token>/. Anyone with the link can view it, no login.

    Delete a link to revoke it; add a new one to get a fresh address.
    """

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
