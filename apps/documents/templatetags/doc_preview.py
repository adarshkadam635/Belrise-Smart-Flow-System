"""``{% doc_preview document %}`` - one preview block for every document screen."""
from django import template

from apps.documents.preview import build_preview

register = template.Library()


@register.inclusion_tag("partials/_doc_preview.html")
def doc_preview(document, height=520, img_id=""):
    file_field = getattr(document, "file", None) if document else None
    preview = build_preview(file_field, getattr(document, "file_name", "")) if file_field else None
    if preview and preview["kind"] == "sheet":
        from apps.documents.services import ensure_pdf_preview

        # Spreadsheets preview as the PDF made from them; documents uploaded
        # before that existed are converted the first time they are opened.
        ensure_pdf_preview(document)
        if document.preview_pdf:
            preview["pdf_url"] = document.preview_pdf.url
        else:
            preview = {"kind": "none", "extension": preview["extension"],
                       "error": document.preview_error or "No PDF preview is available."}
    return {"doc": document, "preview": preview, "height": height, "img_id": img_id}
