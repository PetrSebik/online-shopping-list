from django.urls import path

from .views import gedcom_view, tree_view

urlpatterns = [
    path("<uuid:token>/", tree_view, name="rodokmen"),
    path("<uuid:token>/rodokmen.ged", gedcom_view, name="rodokmen_gedcom"),
]
