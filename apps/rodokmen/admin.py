import datetime
import json

from django import forms
from django.contrib import admin, messages
from django.db.models import Count
from django.utils import timezone
from django.utils.html import format_html, format_html_join

from . import tree
from .models import OutsideTreePeople, ShareLink, ShortLink, TimelinePage, TreeVersion, VisitEvent


class UploadForm(forms.ModelForm):
    json_file = forms.FileField(label="rodokmen.json", help_text="Soubor rodokmen.json z projektu rodokmen.")

    class Meta:
        model = TreeVersion
        fields = ["tree", "note"]

    def clean_json_file(self):
        raw = self.cleaned_data["json_file"].read()
        try:
            data = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as e:
            raise forms.ValidationError(f"Soubor není platný JSON: {e}")
        errors, warnings = tree.check(data)
        if errors:
            # same rules as `python3 nastroje/build.py`: errors stop the upload
            raise forms.ValidationError([f"{len(errors)} chyb – nic nenahráno:"] + errors[:30])
        self.data_parsed, self.warnings = data, warnings
        return self.cleaned_data["json_file"]


@admin.register(TreeVersion)
class TreeVersionAdmin(admin.ModelAdmin):
    list_display = ["uploaded_at", "tree", "people", "is_current", "note", "uploaded_by"]
    list_filter = ["tree"]
    def get_readonly_fields(self, request, obj=None):
        # an uploaded version stays with its tree
        fixed = ["tree"] if obj else []
        return fixed + ["uploaded_at", "uploaded_by", "people", "updated", "links"]

    def get_form(self, request, obj=None, **kwargs):
        if obj is None:
            kwargs["form"] = UploadForm
        return super().get_form(request, obj, **kwargs)

    def get_fields(self, request, obj=None):
        if obj is None:
            return ["tree", "json_file", "note", "links"]
        return ["tree", "uploaded_at", "uploaded_by", "people", "updated", "note", "links"]

    def save_model(self, request, obj, form, change):
        if not change:
            obj.data = form.data_parsed
            obj.uploaded_by = request.user
            for w in form.warnings:
                messages.warning(request, w)
        super().save_model(request, obj, form, change)

    @admin.display(description="osob")
    def people(self, obj):
        return obj.people_count

    @admin.display(description="stav dat (meta.updated)")
    def updated(self, obj):
        return (obj.data or {}).get("meta", {}).get("updated", "–")

    @admin.display(description="zobrazuje se", boolean=True)
    def is_current(self, obj):
        return obj == TreeVersion.current(obj.tree)

    @admin.display(description="odkazy na strom")
    def links(self, obj=None):
        links = ShareLink.objects.filter(tree=obj.tree) if obj else ShareLink.objects.all()
        if not links:
            return "Zatím žádný – vytvoř ho v „Odkazy na strom“."
        return format_html_join(format_html("<br>"), '<a href="{}" target="_blank">{}</a> – {}{}',
                                ((l.get_absolute_url(), l.get_absolute_url(), l.get_tree_display(),
                                  f" ({l.note})" if l.note else "") for l in links))


@admin.register(ShareLink)
class ShareLinkAdmin(admin.ModelAdmin):
    list_display = ["note", "tree", "url", "created_at"]
    list_filter = ["tree"]
    readonly_fields = ["url", "created_at"]
    fields = ["tree", "note", "url", "created_at"]

    @admin.display(description="adresa")
    def url(self, obj):
        if not obj.pk:
            return "vygeneruje se po uložení"
        return format_html('<a href="{0}" target="_blank">{0}</a>', obj.get_absolute_url())


@admin.register(ShortLink)
class ShortLinkAdmin(admin.ModelAdmin):
    """Short links to the public map, created by the "Sdílet" button. Read-only; delete a link to disable it."""

    list_display = ["code", "short_url", "created_at", "hits", "last_opened_at", "state_short"]
    list_filter = ["created_at"]
    search_fields = ["code", "state"]
    date_hierarchy = "created_at"
    ordering = ["-created_at"]
    fields = ["code", "short_url", "target", "created_at", "hits", "last_opened_at", "state"]
    readonly_fields = fields

    def has_add_permission(self, request):
        return False

    @admin.display(description="krátký odkaz")
    def short_url(self, obj):
        return format_html('<a href="{0}" target="_blank">{0}</a>', obj.get_absolute_url())

    @admin.display(description="cíl")
    def target(self, obj):
        return format_html('<a href="{0}" target="_blank">otevřít mapu přímo</a>', obj.target_url())

    @admin.display(description="stav mapy")
    def state_short(self, obj):
        return obj.state if len(obj.state) <= 80 else obj.state[:77] + "…"


class SidFilter(admin.SimpleListFilter):
    """Hidden filter behind the "relace" links: ?sid=… shows one visit as a path."""

    title = "relace"
    parameter_name = "sid"

    def lookups(self, request, model_admin):
        return []

    def queryset(self, request, queryset):
        return queryset.filter(sid=self.value()) if self.value() else queryset


@admin.register(VisitEvent)
class VisitEventAdmin(admin.ModelAdmin):
    """Anonymous visit statistics of the public pages. Read-only; a visit can be read as a path by filtering on one session."""

    change_list_template = "admin/rodokmen/visitevent/change_list.html"
    list_display = ["created_at", "page", "kind", "detail", "session", "mobile", "referrer"]
    list_filter = [SidFilter, "page", "kind", "mobile", "created_at"]
    search_fields = ["detail", "sid", "referrer"]
    date_hierarchy = "created_at"
    ordering = ["-created_at", "-id"]
    list_per_page = 100

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    @admin.display(description="relace")
    def session(self, obj):
        return format_html('<a href="?sid={0}" title="zobrazit celou návštěvu">{0}</a>', obj.sid)

    def changelist_view(self, request, extra_context=None):
        now = timezone.now()
        opens = VisitEvent.objects.filter(kind="open")
        rows = []
        for key, label in VisitEvent.PAGES:
            q = opens.filter(page=key)
            rows.append({"label": label, "d1": q.filter(created_at__gte=now - datetime.timedelta(days=1)).count(),
                         "d7": q.filter(created_at__gte=now - datetime.timedelta(days=7)).count(),
                         "d30": q.filter(created_at__gte=now - datetime.timedelta(days=30)).count(), "all": q.count()})
        since = now - datetime.timedelta(days=30)

        def top(title, qs, field="detail", n=8):
            return {"title": title, "rows": [(r[field] or "(přímo)", r["n"]) for r in
                                              qs.filter(created_at__gte=since).values(field).annotate(n=Count("id")).order_by("-n")[:n]]}

        ev = VisitEvent.objects
        tops = [top("Osoby (30 dní)", ev.filter(kind="osoba")), top("Okresy (30 dní)", ev.filter(kind="okres")),
                top("Odkud přišli (30 dní)", ev.filter(kind="open").exclude(referrer=""), "referrer"),
                top("Režimy mapy (30 dní)", ev.filter(kind="rezim"))]
        mob = opens.filter(created_at__gte=since)
        total = mob.count()
        tops.append({"title": "Zařízení (30 dní)", "rows": [("mobil", mob.filter(mobile=True).count()), ("počítač", total - mob.filter(mobile=True).count())]})
        return super().changelist_view(request, {**(extra_context or {}), "summary": rows, "tops": tops})


class TimelineUploadForm(forms.ModelForm):
    html_file = forms.FileField(label="index.html", help_text="Soubor osa/index.html z projektu rodokmen (časová osa).")

    class Meta:
        model = TimelinePage
        fields = ["note"]

    def clean_html_file(self):
        try:
            html = self.cleaned_data["html_file"].read().decode("utf-8")
        except UnicodeDecodeError:
            raise forms.ValidationError("Soubor není UTF-8.")
        if "<html" not in html.lower():
            raise forms.ValidationError("Soubor nevypadá jako HTML stránka.")
        self.html_parsed = html
        return self.cleaned_data["html_file"]


@admin.register(TimelinePage)
class TimelinePageAdmin(admin.ModelAdmin):
    """Upload of the animated timeline page. Older uploads stay, so a bad one can be rolled back by deleting the newest."""

    list_display = ["uploaded_at", "size", "note", "uploaded_by"]

    def get_form(self, request, obj=None, **kwargs):
        if obj is None:
            kwargs["form"] = TimelineUploadForm
        return super().get_form(request, obj, **kwargs)

    def get_fields(self, request, obj=None):
        return ["html_file", "note"] if obj is None else ["uploaded_at", "uploaded_by", "size", "note"]

    def get_readonly_fields(self, request, obj=None):
        return ["uploaded_at", "uploaded_by", "size"]

    def save_model(self, request, obj, form, change):
        if not change:
            obj.html = form.html_parsed
            obj.uploaded_by = request.user
        super().save_model(request, obj, form, change)

    @admin.display(description="velikost")
    def size(self, obj):
        return f"{len(obj.html) // 1024} kB" if obj and obj.html else "-"


class OutsideUploadForm(forms.ModelForm):
    json_file = forms.FileField(label="mimo-strom-plna.json", help_text="Vyrobí `python3 nastroje/mapa.py --mimo-strom` (soubor zijici/mimo-strom-plna.json).")

    class Meta:
        model = OutsideTreePeople
        fields = ["note"]

    def clean_json_file(self):
        try:
            data = json.loads(self.cleaned_data["json_file"].read().decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as e:
            raise forms.ValidationError(f"Soubor není platný JSON: {e}")
        osoby = data.get("osoby") if isinstance(data, dict) else None
        if not isinstance(osoby, dict) or not osoby:
            raise forms.ValidationError('Čekám {"osoby": {id: {"n": jméno, "ex": datum}}}.')
        bad = [k for k, v in osoby.items() if not (isinstance(v, dict) and isinstance(v.get("n"), str) and len(k) == 9 and k[0] == "z")]
        if bad:
            raise forms.ValidationError(f"Neplatné záznamy: {bad[:5]}")
        self.data_parsed = {"osoby": {k: {"n": v["n"], "ex": v.get("ex")} for k, v in osoby.items()}}
        return self.cleaned_data["json_file"]


@admin.register(OutsideTreePeople)
class OutsideTreePeopleAdmin(admin.ModelAdmin):
    """Names of people on the map who are not in the tree; visible only to logged-in users. The newest upload is used."""

    list_display = ["uploaded_at", "count", "note", "uploaded_by"]

    def get_form(self, request, obj=None, **kwargs):
        if obj is None:
            kwargs["form"] = OutsideUploadForm
        return super().get_form(request, obj, **kwargs)

    def get_fields(self, request, obj=None):
        return ["json_file", "note"] if obj is None else ["uploaded_at", "uploaded_by", "count", "note"]

    def get_readonly_fields(self, request, obj=None):
        return ["uploaded_at", "uploaded_by", "count"]

    def save_model(self, request, obj, form, change):
        if not change:
            obj.data = form.data_parsed
            obj.uploaded_by = request.user
        super().save_model(request, obj, form, change)

    @admin.display(description="osob")
    def count(self, obj):
        return len((obj.data or {}).get("osoby") or {}) if obj else "-"
