from django import forms
from django.contrib import admin
from django.db.models import Count, Max, Sum
from django.utils import timezone
from django.utils.html import format_html

from . import archive
from .models import House, HouseFile, HouseLink, HouseLook, HouseMessage, HouseOpening, HouseVariant, HouseVersion, HouseVisit


class HouseForm(forms.ModelForm):
    """The house has to be picked by hand, so a zip or a link never ends up at the other house by mistake."""

    house = forms.ChoiceField(label="dům", choices=House, widget=forms.RadioSelect)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if not self.instance.pk:
            self.initial.pop("house", None)


class UploadForm(HouseForm):
    zip_file = forms.FileField(label="zip s modelem", help_text="Vyrobí ho `npm run web` v projektu daného domu.")

    class Meta:
        model = HouseVersion
        fields = ["house", "note"]

    def clean_zip_file(self):
        try:
            self.files_parsed = archive.read(self.cleaned_data["zip_file"])
        except archive.ArchiveError as e:
            raise forms.ValidationError(str(e))
        return self.cleaned_data["zip_file"]


@admin.register(HouseVersion)
class HouseVersionAdmin(admin.ModelAdmin):
    """Upload of a built 3D house. Links of the house show its newest version."""

    list_filter = ["house"]
    list_display = ["uploaded_at", "house", "files_count", "size", "is_current", "note", "uploaded_by"]

    def get_queryset(self, request):
        return super().get_queryset(request).annotate(n=Count("files"), total=Sum("files__size"))

    def get_form(self, request, obj=None, **kwargs):
        if obj is None:
            kwargs["form"] = UploadForm
        return super().get_form(request, obj, **kwargs)

    def get_fields(self, request, obj=None):
        return ["house", "zip_file", "note"] if obj is None else ["house", "uploaded_at", "uploaded_by", "files_count", "size", "note"]

    def get_readonly_fields(self, request, obj=None):
        fields = ["uploaded_at", "uploaded_by", "files_count", "size"]
        return ["house", *fields] if obj else fields

    def save_model(self, request, obj, form, change):
        if not change:
            obj.uploaded_by = request.user
        super().save_model(request, obj, form, change)
        if not change:
            HouseFile.objects.bulk_create(
                [HouseFile(version=obj, name=n, data=d, size=len(d), gzipped=g) for n, d, g in form.files_parsed],
                batch_size=10,
            )

    @admin.display(description="souborů")
    def files_count(self, obj):
        return obj.n

    @admin.display(description="velikost")
    def size(self, obj):
        return f"{(obj.total or 0) / 1e6:.1f} MB"

    @admin.display(description="zobrazená", boolean=True)
    def is_current(self, obj):
        return obj == HouseVersion.current(obj.house)


@admin.register(HouseLink)
class HouseLinkAdmin(admin.ModelAdmin):
    """Secret links for the family. Saving a new one generates its address, deleting one disables it."""

    form = HouseForm
    list_filter = ["house"]
    list_display = ["__str__", "house", "shared", "url", "opened", "created_at"]
    fields = ["house", "shared", "note", "url", "opened", "created_at"]

    def get_queryset(self, request):
        return super().get_queryset(request).annotate(n=Count("openings"), last=Max("openings__opened_at"))

    def get_readonly_fields(self, request, obj=None):
        # an address that was already sent to somebody must not start showing another house
        fields = ["url", "opened", "created_at"]
        return ["house", "shared", *fields] if obj else fields

    @admin.display(description="otevřeno", ordering="last")
    def opened(self, obj):
        return f"{obj.n}×, naposledy {timezone.localtime(obj.last):%d. %m. %Y %H:%M}" if getattr(obj, "n", 0) else "zatím ne"

    @admin.display(description="adresa")
    def url(self, obj):
        if not obj.pk:
            return "vygeneruje se po uložení"
        return format_html('<a href="{0}" target="_blank" rel="noopener">{0}</a>', obj.get_absolute_url())


@admin.register(HouseOpening)
class HouseOpeningAdmin(admin.ModelAdmin):
    """When somebody opened which link. Opening it while logged in as a superuser does not count."""

    list_display = ["opened_at", "link", "house"]
    list_filter = ["link", "link__house"]
    list_select_related = ["link"]
    date_hierarchy = "opened_at"
    fields = readonly_fields = ["opened_at", "link", "house"]

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    @admin.display(description="dům", ordering="link__house")
    def house(self, obj):
        return obj.link.get_house_display()


@admin.register(HouseLook)
class HouseLookAdmin(admin.ModelAdmin):
    """Saved colours. They are changed in the 3D page itself; deleting them here brings back the original ones."""

    list_display = ["updated_at", "updated_by", "count"]
    fields = readonly_fields = ["updated_at", "updated_by", "count"]

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    @admin.display(description="uložených barev")
    def count(self, obj):
        return len(obj.state)


@admin.register(HouseVariant)
class HouseVariantAdmin(admin.ModelAdmin):
    """Saved variants. They are made in the 3D page; here they can be renamed or deleted."""

    list_display = ["name", "place", "note", "picture", "updated_at", "updated_by"]
    list_filter = ["place"]
    search_fields = ["name", "note"]
    fields = ["name", "note", "place", "picture", "count", "created_at", "updated_at", "updated_by"]
    readonly_fields = fields[2:]

    def has_add_permission(self, request):
        return False

    @admin.display(description="fotka")
    def picture(self, obj):
        return format_html('<img src="{}" alt="" style="height:60px">', obj.image) if obj.image else "–"

    @admin.display(description="uložených hodnot")
    def count(self, obj):
        return len(obj.state)


@admin.register(HouseVisit)
class HouseVisitAdmin(admin.ModelAdmin):
    """Log of visits. "Přehrát" opens the house and walks through it the way the visitor did."""

    list_display = ["started_at", "name", "link", "duration", "replay"]
    list_filter = ["started_at", "link"]
    search_fields = ["name"]
    date_hierarchy = "started_at"
    fields = readonly_fields = ["name", "link", "started_at", "duration", "size", "replay"]

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    @admin.display(description="délka", ordering="seconds")
    def duration(self, obj):
        minutes, seconds = divmod(round(obj.seconds), 60)
        return f"{minutes}:{seconds:02d}"

    @admin.display(description="velikost záznamu")
    def size(self, obj):
        return f"{sum(len(p.data) for p in obj.parts.all()) / 1000:.0f} kB"

    @admin.display(description="záznam")
    def replay(self, obj):
        return format_html('<a href="{}" target="_blank" rel="noopener">Přehrát</a>', obj.get_absolute_url())


@admin.register(HouseMessage)
class HouseMessageAdmin(admin.ModelAdmin):
    """The whole chat of all walks, including what people changed in the house."""

    list_display = ["written_at", "name", "kind", "text", "link", "replay"]
    list_filter = ["is_note", "written_at", "link"]
    list_select_related = ["link", "visit"]
    search_fields = ["name", "text"]
    date_hierarchy = "written_at"
    fields = readonly_fields = ["written_at", "name", "kind", "text", "link", "visit", "replay"]

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    @admin.display(description="typ", ordering="is_note")
    def kind(self, obj):
        return "změna" if obj.is_note else "zpráva"

    @admin.display(description="záznam návštěvy")
    def replay(self, obj):
        if not obj.visit:
            return "–"
        return format_html('<a href="{}" target="_blank" rel="noopener">Přehrát</a>', obj.visit.get_absolute_url())
