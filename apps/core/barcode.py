"""
Barcode / QR service.

Every scannable entity in BUDVE SmartFlow resolves back to a Production ID so
a scan on the shop floor lands the operator in the right production context.
"""
from __future__ import annotations

import base64
import io

SCAN_PREFIX = "BUDVE"


# --------------------------------------------------------------------------
# Payloads
# --------------------------------------------------------------------------
def build_production_payload(order) -> str:
    return f"{SCAN_PREFIX}:PROD:{order.production_id}"


def build_package_payload(packing, package_no: str) -> str:
    return (
        f"{SCAN_PREFIX}:PKG:{packing.packing_id}:{package_no}"
        f":{packing.production_order.production_id}"
    )


def build_machine_payload(machine) -> str:
    return f"{SCAN_PREFIX}:MCH:{machine.machine_id}"


def build_document_payload(document) -> str:
    return f"{SCAN_PREFIX}:DOC:{document.document_id}:{document.revision}"


def build_part_payload(component) -> str:
    return f"{SCAN_PREFIX}:PART:{component.part_number}"


def parse_payload(raw: str) -> dict:
    """
    Decode a scan into ``{kind, code, production_id}``.

    A bare ``PROD-2026-00125`` (typed by hand) is accepted too.
    """
    value = (raw or "").strip()
    if not value:
        return {}
    parts = value.split(":")
    if parts[0].upper() == SCAN_PREFIX and len(parts) >= 3:
        kind = parts[1].upper()
        code = parts[2]
        production_id = ""
        if kind == "PROD":
            production_id = code
        elif kind == "PKG" and len(parts) >= 5:
            production_id = parts[4]
        return {"kind": kind, "code": code, "production_id": production_id}
    if value.upper().startswith("PROD-"):
        return {"kind": "PROD", "code": value.upper(), "production_id": value.upper()}
    return {"kind": "RAW", "code": value, "production_id": ""}


# --------------------------------------------------------------------------
# Image generation
# --------------------------------------------------------------------------
def qr_png_bytes(payload: str, *, box_size: int = 6, border: int = 2) -> bytes:
    import qrcode

    qr = qrcode.QRCode(box_size=box_size, border=border)
    qr.add_data(payload)
    qr.make(fit=True)
    buffer = io.BytesIO()
    qr.make_image(fill_color="black", back_color="white").save(buffer, format="PNG")
    return buffer.getvalue()


def barcode_png_bytes(value: str) -> bytes:
    import barcode
    from barcode.writer import ImageWriter

    buffer = io.BytesIO()
    code = barcode.get("code128", value, writer=ImageWriter())
    code.write(buffer, options={"module_height": 12.0, "font_size": 8, "text_distance": 3.0})
    return buffer.getvalue()


def qr_data_uri(payload: str) -> str:
    """Inline QR for templates and printable labels."""
    encoded = base64.b64encode(qr_png_bytes(payload)).decode()
    return f"data:image/png;base64,{encoded}"


def barcode_data_uri(value: str) -> str:
    encoded = base64.b64encode(barcode_png_bytes(value)).decode()
    return f"data:image/png;base64,{encoded}"
