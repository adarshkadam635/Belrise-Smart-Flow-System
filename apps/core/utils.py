"""Shared helpers: sequence numbering, formatting, tolerance evaluation."""
from __future__ import annotations

from decimal import Decimal, InvalidOperation

from django.db import transaction
from django.utils import timezone

from apps.core.constants import ResultChoice


def next_sequence(model, field: str, prefix: str, width: int = 4, year: int | None = None) -> str:
    """
    Generate the next human-readable document number, e.g. ``NCR-0012``.

    The lookup is executed inside the caller's transaction and locks existing
    rows so concurrent submissions cannot claim the same number.
    """
    pattern = f"{prefix}-"
    if year is not None:
        pattern = f"{prefix}-{year}-"
    with transaction.atomic():
        existing_ids = (
            model.objects.select_for_update()
            .filter(**{f"{field}__startswith": pattern})
            .values_list(field, flat=True)
        )
        pattern_len = len(pattern)
        max_num = 0
        for val in existing_ids:
            if val and val.startswith(pattern):
                tail = val[pattern_len:]
                if tail.isdigit():
                    num = int(tail)
                    if num > max_num:
                        max_num = num

        nxt = max_num + 1
        candidate = f"{pattern}{str(nxt).zfill(width)}"
        while model.objects.filter(**{field: candidate}).exists():
            nxt += 1
            candidate = f"{pattern}{str(nxt).zfill(width)}"

    return candidate


def next_production_id(model, field: str = "production_id") -> str:
    """Production IDs follow ``PROD-<year>-<5 digits>`` e.g. PROD-2026-00125."""
    year = timezone.localdate().year
    return next_sequence(model, field, "PROD", width=5, year=year)


def to_decimal(value) -> Decimal | None:
    """Best-effort numeric coercion; returns ``None`` for qualitative values."""
    if value in (None, "", "-"):
        return None
    try:
        return Decimal(str(value).strip())
    except (InvalidOperation, ValueError, TypeError):
        return None


def evaluate_tolerance(actual, lower, upper) -> str:
    """
    Server-side PASS / FAIL rule used by every checksheet and inspection.

    ``actual < lower`` -> FAIL, ``actual > upper`` -> FAIL, otherwise PASS.
    Qualitative entries (``OK``, ``No Crack``) pass unless explicitly recorded
    as ``NOT OK`` / ``NG`` / ``FAIL``.
    """
    numeric = to_decimal(actual)
    if numeric is None:
        text = str(actual or "").strip().upper()
        if text in {"NOT OK", "NG", "FAIL", "REJECT", "NOK"}:
            return ResultChoice.FAIL
        return ResultChoice.PASS

    low = to_decimal(lower)
    high = to_decimal(upper)
    if low is not None and numeric < low:
        return ResultChoice.FAIL
    if high is not None and numeric > high:
        return ResultChoice.FAIL
    return ResultChoice.PASS


def percent(numerator, denominator, digits: int = 1) -> float:
    """Safe percentage helper used by every dashboard selector."""
    try:
        if not denominator:
            return 0.0
        return round((float(numerator) / float(denominator)) * 100, digits)
    except (TypeError, ValueError, ZeroDivisionError):
        return 0.0


def client_ip(request) -> str:
    forwarded = request.META.get("HTTP_X_FORWARDED_FOR")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.META.get("REMOTE_ADDR", "") or ""
