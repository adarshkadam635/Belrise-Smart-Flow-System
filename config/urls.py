"""Root URL configuration for BUDVE SmartFlow."""
from django.conf import settings
from django.conf.urls.static import static
from django.contrib import admin
from django.urls import include, path
from apps.core.views import private_upload

handler403 = "apps.core.views.error_403"
handler404 = "apps.core.views.error_404"
handler500 = "apps.core.views.error_500"

urlpatterns = [
    path("private-uploads/", private_upload, name="private_upload"),
    path("django-admin/", admin.site.urls),
    path("api/", include("apps.api.urls", namespace="api")),
    path("", include("apps.portal.urls", namespace="portal")),
]

if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
    urlpatterns += static(settings.STATIC_URL, document_root=settings.BASE_DIR / "static")
