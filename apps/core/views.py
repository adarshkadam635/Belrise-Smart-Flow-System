"""Professional error pages - no stack traces reach the browser."""
from django.shortcuts import render
from django.views.decorators.clickjacking import xframe_options_sameorigin


@xframe_options_sameorigin
def private_upload(request):
    """Serve only capabilities issued by an authorized page, expiring in five minutes."""
    import mimetypes
    from pathlib import PurePosixPath

    from django.core import signing
    from django.core.files.storage import default_storage
    from django.http import FileResponse, Http404

    try:
        name = signing.loads(request.GET.get("token", ""), salt="private-upload", max_age=300)
        stream = default_storage.open(name, "rb")
    except (signing.BadSignature, FileNotFoundError, ValueError):
        raise Http404("File unavailable or link expired.") from None
    response = FileResponse(stream, filename=PurePosixPath(name).name,
                            content_type=mimetypes.guess_type(name)[0] or "application/octet-stream")
    response["Cache-Control"] = "private, no-store"
    return response


def error_403(request, exception=None):
    return render(request, "errors/403.html", status=403)


def error_404(request, exception=None):
    return render(request, "errors/404.html", status=404)


def error_500(request):
    return render(request, "errors/500.html", status=500)
