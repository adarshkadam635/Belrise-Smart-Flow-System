"""Template filters that keep status colouring consistent across the UI."""
from django import template
from django.utils.safestring import mark_safe

from apps.core.constants import STATUS_BADGE_CLASS

register = template.Library()


@register.filter
def badge_class(value) -> str:
    return STATUS_BADGE_CLASS.get(str(value).upper().replace(" ", "_"), "badge-slate")


@register.simple_tag
def badge(value, label=None):
    if value in (None, ""):
        return ""
    css = badge_class(value)
    text = label or str(value).replace("_", " ").title()
    return mark_safe(f'<span class="badge {css}">{text}</span>')


@register.filter
def get_item(mapping, key):
    try:
        return mapping.get(key)
    except AttributeError:
        return None


@register.filter
def dash(value):
    """Renders an em dash for empty values so tables stay aligned."""
    if value in (None, "", []):
        return mark_safe("&ndash;")
    return value


@register.filter
def pct(value):
    try:
        return f"{float(value):.1f}%"
    except (TypeError, ValueError):
        return "0.0%"


@register.filter
def initials(name):
    parts = [p for p in str(name or "").split() if p]
    if not parts:
        return "??"
    if len(parts) == 1:
        return parts[0][:2].upper()
    return (parts[0][0] + parts[-1][0]).upper()
