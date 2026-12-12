import json

from django import forms
from django.contrib import admin, messages
from django.utils.html import format_html, format_html_join

from . import tree
from .models import ShareLink, TreeVersion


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
