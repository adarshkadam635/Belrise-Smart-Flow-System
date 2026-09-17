def notification_badge(request):
    """Unread notification count for the top bar bell."""
    user = getattr(request, "user", None)
    if user is None or not user.is_authenticated:
        return {"unread_notifications": 0, "recent_notifications": []}
    qs = user.notifications.filter(is_read=False)
    return {
        "unread_notifications": qs.count(),
        "recent_notifications": list(qs[:6]),
    }
