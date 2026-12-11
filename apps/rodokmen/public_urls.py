from django.urls import path

from .views import public_tree_view

# Public, historical part of the tree (no token). Kept apart from the private /rodokmen/<token>/ URLs.
urlpatterns = [
    path("", public_tree_view, name="rodokmen_public"),
]
