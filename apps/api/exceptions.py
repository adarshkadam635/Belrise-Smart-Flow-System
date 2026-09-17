"""Structured API error responses - never a stack trace."""
from __future__ import annotations

import logging

from django.core.exceptions import PermissionDenied
from django.core.exceptions import ValidationError as DjangoValidationError
from django.http import Http404
from rest_framework import status
from rest_framework.response import Response
from rest_framework.views import exception_handler as drf_exception_handler

logger = logging.getLogger("budve.api")


def structured_exception_handler(exc, context):
    if isinstance(exc, DjangoValidationError):
        detail = exc.message_dict if hasattr(exc, "message_dict") else {"__all__": exc.messages}
        return Response(
            {"success": False, "error": {"code": "validation_error", "detail": detail}},
            status=status.HTTP_400_BAD_REQUEST,
        )

    response = drf_exception_handler(exc, context)
    if response is not None:
        code = getattr(exc, "default_code", "error")
        response.data = {
            "success": False,
            "error": {"code": code, "detail": response.data},
        }
        return response

    if isinstance(exc, Http404):
        return Response(
            {"success": False, "error": {"code": "not_found", "detail": "Resource not found."}},
            status=status.HTTP_404_NOT_FOUND,
        )
    if isinstance(exc, PermissionDenied):
        return Response(
            {"success": False, "error": {"code": "permission_denied", "detail": str(exc)}},
            status=status.HTTP_403_FORBIDDEN,
        )

    logger.exception("Unhandled API exception", exc_info=exc)
    return Response(
        {
            "success": False,
            "error": {
                "code": "server_error",
                "detail": "An unexpected error occurred. The incident has been logged.",
            },
        },
        status=status.HTTP_500_INTERNAL_SERVER_ERROR,
    )
