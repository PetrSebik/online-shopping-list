from django.urls import path

from .views import file_view

urlpatterns = [
    path("<uuid:token>/", file_view, name="dum3d"),
    path("<uuid:token>/<path:name>", file_view, name="dum3d_file"),
]
