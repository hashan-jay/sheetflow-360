from django.contrib import admin
from django.urls import include, path
from drf_spectacular.views import SpectacularAPIView
from rest_framework.permissions import AllowAny

from config.docs import ScalarDocsView

urlpatterns = [
    path("admin/", admin.site.urls),
    path(
        "api/schema/",
        SpectacularAPIView.as_view(permission_classes=[AllowAny]),
        name="schema",
    ),
    path("api/docs/", ScalarDocsView.as_view(), name="docs"),
    path("api/auth/", include("accounts.urls")),
    path("api/", include("brands.urls")),
]
