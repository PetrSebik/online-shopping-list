from django.urls import path

from .views import gedcom_view, timeline_image_view, timeline_view, tree_view

urlpatterns = [
    path("<uuid:token>/", tree_view, name="rodokmen"),
    # the same page under its file name, so links between the static pages work here too
    path("<uuid:token>/rodokmen.html", tree_view),
    path("<uuid:token>/rodokmen.ged", gedcom_view, name="rodokmen_gedcom"),
    path("<uuid:token>/osa/", timeline_view, name="rodokmen_osa"),
    path("<uuid:token>/osa/index.html", timeline_view),
    path("<uuid:token>/osa/img/<str:name>", timeline_image_view, name="rodokmen_osa_img"),
]
