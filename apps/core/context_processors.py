from django.conf import settings


def branding(request):
    """Exposes company/product branding to every template."""
    return {"BRANDING": settings.BRANDING}
