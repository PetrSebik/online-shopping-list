from django.urls import path

from .views import file_view, look_view, replay_data_view, replay_view, variants_view

urlpatterns = [
    # recordings of visits, only for a superuser
    path("zaznam/<int:pk>/", replay_view, name="dum3d_replay"),
    path("zaznam/<int:pk>/data", replay_data_view, name="dum3d_replay_data"),
    path("zaznam/<int:pk>/<path:name>", replay_view),
    # a walk for one: no name, no recording, saved colours are only read
    path("prohlidka/<uuid:token>/", file_view, {"shared": False}, name="dum3d_solo"),
    path("prohlidka/<uuid:token>/vzhled", look_view, {"shared": False}),
    path("prohlidka/<uuid:token>/<path:name>", file_view, {"shared": False}),
    # the walk itself; /dum/<token>/live is the WebSocket of shared walks, nginx sends it to dum3d_live
    path("<uuid:token>/", file_view, name="dum3d"),
    path("<uuid:token>/vzhled", look_view, name="dum3d_look"),
    path("<uuid:token>/varianty", variants_view, name="dum3d_variants"),
    path("<uuid:token>/<path:name>", file_view, name="dum3d_file"),
]
