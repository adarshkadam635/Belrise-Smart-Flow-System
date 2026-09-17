"""RBAC: operators are locked out of admin areas; Sub Admins are process-scoped."""
from __future__ import annotations

from django.test import TestCase
from django.urls import reverse

from apps.core.constants import ProcessCode
from apps.core.permissions import (
    accessible_processes,
    can_access_process,
    is_operator,
    is_super_admin,
)

from .factories import PASSWORD, build_world


class RoleResolutionTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.world = build_world()

    def test_role_helpers(self):
        users = self.world["users"]
        self.assertTrue(is_super_admin(users["super"]))
        self.assertTrue(is_operator(users["operator"]))
        self.assertFalse(is_super_admin(users["bending"]))
        self.assertFalse(is_operator(users["bending"]))

    def test_sub_admin_is_scoped_to_its_own_process(self):
        bending = self.world["users"]["bending"]
        self.assertEqual(accessible_processes(bending), {str(ProcessCode.BENDING)})
        self.assertTrue(can_access_process(bending, ProcessCode.BENDING))
        self.assertFalse(can_access_process(bending, ProcessCode.WELDING))

    def test_super_admin_sees_every_process(self):
        self.assertIsNone(accessible_processes(self.world["users"]["super"]))


class PortalAccessTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.world = build_world()

    def login(self, key):
        user = self.world["users"][key]
        self.assertTrue(self.client.login(username=user.employee_id, password=PASSWORD))
        return user

    def test_operator_cannot_open_the_super_admin_dashboard(self):
        self.login("operator")
        response = self.client.get(reverse("portal:sa_dashboard"))
        self.assertEqual(response.status_code, 403)

    def test_operator_cannot_open_hr_and_access(self):
        self.login("operator")
        self.assertEqual(self.client.get(reverse("portal:hr_users")).status_code, 403)

    def test_operator_cannot_open_the_audit_trail(self):
        self.login("operator")
        self.assertEqual(self.client.get(reverse("portal:audit_log")).status_code, 403)

    def test_bending_sub_admin_cannot_open_the_welding_workspace(self):
        self.login("bending")
        ok = self.client.get(reverse("portal:ws_dashboard", kwargs={"process": "bending"}))
        self.assertEqual(ok.status_code, 200)
        blocked = self.client.get(reverse("portal:ws_dashboard", kwargs={"process": "welding"}))
        self.assertEqual(blocked.status_code, 403)

    def test_bending_sub_admin_cannot_read_welding_production_records(self):
        self.login("bending")
        blocked = self.client.get(reverse("portal:ws_history", kwargs={"process": "welding"}))
        self.assertEqual(blocked.status_code, 403)

    def test_super_admin_may_open_any_workspace(self):
        self.login("super")
        for slug in ("bending", "welding"):
            response = self.client.get(reverse("portal:ws_dashboard", kwargs={"process": slug}))
            self.assertEqual(response.status_code, 200)

    def test_anonymous_users_are_redirected_to_login(self):
        response = self.client.get(reverse("portal:sa_dashboard"))
        self.assertEqual(response.status_code, 302)
        self.assertIn("/login/", response["Location"])

    def test_operator_landing_is_the_operator_dashboard(self):
        self.login("operator")
        response = self.client.get(reverse("portal:home"))
        self.assertRedirects(response, reverse("portal:op_dashboard"))

    def test_sub_admin_landing_is_its_own_workspace(self):
        self.login("welding")
        response = self.client.get(reverse("portal:home"))
        self.assertRedirects(
            response, reverse("portal:ws_dashboard", kwargs={"process": "welding"})
        )

    def test_disabled_user_cannot_authenticate(self):
        user = self.world["users"]["bending"]
        user.is_active = False
        user.save()
        self.assertFalse(self.client.login(username=user.employee_id, password=PASSWORD))


class ApiPermissionTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.world = build_world()

    def login(self, key):
        user = self.world["users"][key]
        self.client.login(username=user.employee_id, password=PASSWORD)
        return user

    def test_operator_is_blocked_from_admin_endpoints(self):
        self.login("operator")
        self.assertEqual(self.client.get("/api/users/").status_code, 403)
        self.assertEqual(self.client.get("/api/audit/").status_code, 403)

    def test_only_super_admin_can_list_users(self):
        self.login("bending")
        self.assertEqual(self.client.get("/api/users/").status_code, 403)
        self.login("super")
        self.assertEqual(self.client.get("/api/users/").status_code, 200)

    def test_sub_admin_only_sees_its_own_machines(self):
        self.login("bending")
        response = self.client.get("/api/machines/")
        self.assertEqual(response.status_code, 200)
        codes = {row["process_name"] for row in response.json()["results"]}
        self.assertEqual(codes, {"Bending"})

    def test_master_data_is_read_only_for_a_sub_admin(self):
        self.login("bending")
        response = self.client.post("/api/customers/", {"code": "X", "name": "X"})
        self.assertEqual(response.status_code, 403)

    def test_unauthenticated_api_access_is_refused(self):
        self.assertIn(self.client.get("/api/production-orders/").status_code, (401, 403))
