"""Secure file-upload validation."""
from __future__ import annotations

import os

from django.conf import settings
from django.core.exceptions import ValidationError

from apps.documents.preview import PREVIEWABLE  # noqa: F401 - re-exported for models


def validate_upload(file_obj):
    """Enforce extension allow-list and maximum size."""
    name = getattr(file_obj, "name", "") or ""
    ext = os.path.splitext(name)[1].lower()
    allowed = getattr(settings, "ALLOWED_UPLOAD_EXTENSIONS", [])
    if ext not in allowed:
        raise ValidationError(
            f"File type '{ext or 'unknown'}' is not permitted. "
            f"Allowed types: {', '.join(allowed)}"
        )
    max_bytes = getattr(settings, "MAX_UPLOAD_SIZE_MB", 25) * 1024 * 1024
    if getattr(file_obj, "size", 0) > max_bytes:
        raise ValidationError(
            f"File exceeds the {settings.MAX_UPLOAD_SIZE_MB} MB upload limit."
        )
    return file_obj
