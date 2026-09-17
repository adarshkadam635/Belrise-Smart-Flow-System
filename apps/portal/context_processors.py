"""Navigation context shared by every portal template."""
from apps.portal.navigation import build_navigation, workspace_context


def navigation(request):
    user = getattr(request, "user", None)
    if user is None or not user.is_authenticated:
        return {}
    ctx = workspace_context(request)
    ctx["nav_sections"] = build_navigation(request)
    return ctx
