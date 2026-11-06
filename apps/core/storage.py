"""Durable private uploads with short-lived download capabilities."""
import mimetypes
from urllib.parse import urlencode
from uuid import uuid4

from django.core import signing
from django.core.files.base import ContentFile
from django.core.files.storage import Storage
from django.urls import reverse
from django.utils.deconstruct import deconstructible


@deconstructible
class PrivateBlobStorage(Storage):
    def _open(self, name, mode="rb"):
        from vercel.blob.sync import get_blob

        if mode not in {"r", "rb"}:
            raise ValueError("Blob files are read-only; save a new revision instead.")
        return ContentFile(get_blob(name, access="private").body, name=name)

    def _save(self, name, content):
        from vercel.blob.sync import put_blob

        # Immutable object keys prevent overwriting approved document revisions.
        prefix, _, filename = name.rpartition("/")
        name = f"{prefix + '/' if prefix else ''}{uuid4().hex}-{filename}"
        result = put_blob(name, content.read(), access="private",
                          content_type=mimetypes.guess_type(name)[0] or "application/octet-stream")
        return result.pathname

    def exists(self, name):
        from vercel.blob.errors import BlobNotFoundError
        from vercel.blob.sync import head_blob

        try:
            head_blob(name)
            return True
        except BlobNotFoundError:
            return False

    def size(self, name):
        from vercel.blob.sync import head_blob

        return head_blob(name).size

    def delete(self, name):
        from vercel.blob.sync import delete_blob

        delete_blob(name)

    def url(self, name):
        token = signing.dumps(name, salt="private-upload")
        return reverse("private_upload") + "?" + urlencode({"token": token})
