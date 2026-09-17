"""Cross-portal views: global search, notifications, health."""
from __future__ import annotations

from django.contrib.auth import get_user_model
from django.contrib.auth.decorators import login_required
from django.http import JsonResponse
from django.shortcuts import redirect, render

from apps.core.permissions import is_operator, is_super_admin
from apps.documents.models import Document
from apps.master_data.models import Product
from apps.production.models import ProductionOrder

User = get_user_model()


@login_required
def global_search(request):
    """Top-bar search across Production IDs, products, documents and users."""
    term = (request.GET.get("q") or "").strip()
    results = {"production_orders": [], "products": [], "documents": [], "users": []}

    if term:
        from apps.core.barcode import parse_payload

        parsed = parse_payload(term)
        if parsed.get("production_id"):
            exact = ProductionOrder.objects.filter(
                production_id=parsed["production_id"]
            ).first()
            if exact:
                if is_operator(request.user) and not is_super_admin(request.user):
                    return redirect("portal:op_product", production_id=exact.production_id)
                return redirect("portal:prod_order_detail", production_id=exact.production_id)

        results["production_orders"] = list(
            ProductionOrder.objects.filter(
                production_id__icontains=term
            ).select_related("product")[:10]
        )
        results["products"] = list(
            Product.objects.filter(name__icontains=term)[:10]
            or Product.objects.filter(product_code__icontains=term)[:10]
        )
        docs = Document.objects.filter(title__icontains=term)
        if is_operator(request.user) and not is_super_admin(request.user):
            docs = docs.visible_to_operators()
        results["documents"] = list(docs[:10])
        if is_super_admin(request.user):
            results["users"] = list(
                User.objects.filter(employee_id__icontains=term)[:10]
                or User.objects.filter(first_name__icontains=term)[:10]
            )

    return render(request, "search.html", {
        "term": term, "results": results, "page_title": "Search",
    })


@login_required
def notifications(request):
    from apps.notifications.services import mark_read

    if request.method == "POST":
        mark_read(request.user)
        return redirect("portal:notifications")

    return render(request, "notifications.html", {
        "items": request.user.notifications.all()[:100],
        "page_title": "Notifications",
    })


def healthz(request):
    """Liveness probe for load balancers and the System Status card."""
    from django.db import connection

    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1")
        return JsonResponse({"status": "ok"})
    except Exception:
        return JsonResponse({"status": "degraded"}, status=503)
