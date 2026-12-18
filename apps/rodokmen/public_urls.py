from django.urls import path

from .views import mapa_plna_view, public_home_view, public_map_view, public_tree_view, short_view, track_view

# Public, historical part of the tree (no token). Kept apart from the private /rodokmen/<token>/ URLs.
urlpatterns = [
    path("", public_home_view, name="rodokmen_home"),
    path("rodokmen/", public_tree_view, name="rodokmen_public"),
    path("mapa/plna/", mapa_plna_view, name="rodokmen_public_map_full"),
    path("mapa/", public_map_view, name="rodokmen_public_map"),
    path("t/", track_view, name="rodokmen_track"),
    path("short/", short_view, name="rodokmen_short"),
    path("short/<str:code>/", short_view, name="rodokmen_short_code"),
]
