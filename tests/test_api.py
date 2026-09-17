"""REST API contract: pagination, filtering, actions and structured errors."""
from __future__ import annotations

import json

from django.test import TestCase

from apps.production.models import ProductionCount
from apps.production.services import create_production_order

from .factories import PASSWORD, build_world


class ApiTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.world = build_world()
        cls.order = create_production_order(
            product=cls.world["product"], target_quantity=100,
            customer=cls.world["customer"], actor=cls.world["users"]["super"],
        )

    def setUp(self):
        user = self.world["users"]["super"]
        self.client.login(username=user.employee_id, password=PASSWORD)

    def post(self, url, payload):
        return self.client.post(url, json.dumps(payload), content_type="application/json")

    # -- auth ----------------------------------------------------------
    def test_jwt_login_returns_tokens_and_the_user(self):
        self.client.logout()
        response = self.post("/api/auth/login/",
                             {"employee_id": "SA-001", "password": PASSWORD})
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertTrue(body["success"])
        self.assertIn("access", body)
        self.assertEqual(body["user"]["employee_id"], "SA-001")

    def test_bad_credentials_return_a_structured_error(self):
        self.client.logout()
        response = self.post("/api/auth/login/",
                             {"employee_id": "SA-001", "password": "nope"})
        self.assertEqual(response.status_code, 401)
        self.assertEqual(response.json()["error"]["code"], "invalid_credentials")

    # -- listing -------------------------------------------------------
    def test_lists_are_paginated(self):
        response = self.client.get("/api/products/")
        body = response.json()
        self.assertIn("results", body)
        self.assertIn("count", body)

    def test_product_sub_resources(self):
        product = self.world["product"]
        self.assertEqual(
            self.client.get(f"/api/products/{product.pk}/components/").status_code, 200
        )
        self.assertEqual(
            self.client.get(f"/api/products/{product.pk}/routing/").status_code, 200
        )

    def test_production_order_is_addressed_by_its_production_id(self):
        response = self.client.get(f"/api/production-orders/{self.order.production_id}/")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["production_id"], self.order.production_id)

    def test_search_filter_works(self):
        response = self.client.get(f"/api/production-orders/?search={self.order.production_id}")
        self.assertEqual(response.json()["count"], 1)

    # -- actions -------------------------------------------------------
    def test_create_production_order(self):
        response = self.post("/api/production-orders/", {
            "product": self.world["product"].pk, "target_quantity": 25,
        })
        self.assertEqual(response.status_code, 201)
        self.assertTrue(response.json()["production_id"].startswith("PROD-"))

    def test_start_and_count_actions(self):
        base = f"/api/production-orders/{self.order.production_id}"
        self.assertEqual(
            self.post(f"{base}/start/", {"process": "BENDING"}).status_code, 200
        )
        response = self.post(f"{base}/count/", {
            "process": "BENDING", "input_quantity": 100, "good_quantity": 92,
            "rework_quantity": 5, "reject_quantity": 3, "pending_quantity": 0,
        })
        self.assertEqual(response.status_code, 201)
        self.assertEqual(ProductionCount.objects.count(), 1)

    def test_unreconciled_count_returns_a_validation_error(self):
        base = f"/api/production-orders/{self.order.production_id}"
        self.post(f"{base}/start/", {"process": "BENDING"})
        response = self.post(f"{base}/count/", {
            "process": "BENDING", "input_quantity": 100, "good_quantity": 90,
            "rework_quantity": 5, "reject_quantity": 3, "pending_quantity": 0,
        })
        self.assertEqual(response.status_code, 400)
        body = response.json()
        self.assertFalse(body["success"])
        self.assertEqual(body["error"]["code"], "validation_error")
        self.assertEqual(ProductionCount.objects.count(), 0)

    def test_quality_gate_endpoint_explains_why_a_step_is_blocked(self):
        base = f"/api/production-orders/{self.order.production_id}"
        response = self.client.get(f"{base}/quality-gate/?process=BENDING")
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertFalse(body["allowed"])
        self.assertTrue(body["reasons"])

    def test_genealogy_endpoint_returns_the_full_chain(self):
        response = self.client.get(
            f"/api/production-orders/{self.order.production_id}/genealogy/"
        )
        self.assertEqual(response.status_code, 200)
        body = response.json()
        for key in ("processes", "counts", "inspections", "ncrs",
                    "pdi_orders", "packing_orders", "dispatch_orders"):
            self.assertIn(key, body)

    def test_release_check_endpoint(self):
        response = self.client.get(
            f"/api/dispatch/release-check/?production_id={self.order.production_id}"
        )
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertFalse(body["releasable"])
        self.assertTrue(body["reasons"])

    def test_reports_endpoint_is_database_driven(self):
        response = self.client.get("/api/reports/?report=super_admin")
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["production_orders"], 1)
        self.assertIn("quality_pass_rate", body)

    def test_not_found_returns_a_structured_error(self):
        response = self.client.get("/api/production-orders/PROD-1999-00001/")
        self.assertEqual(response.status_code, 404)
        self.assertFalse(response.json()["success"])
