"""
The Master Data Admin process builder:

    Product -> Process -> (operation | welding stage) -> sub-part -> checksheet
"""
import shutil
import tempfile

from django.conf import settings
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.urls import reverse

from apps.core.constants import ProcessCode
from apps.master_data.models import (
    ComponentOperation,
    Operation,
    OperationStage,
    Process,
    Product,
    ProductComponent,
    QualityParameter,
)
from apps.quality.services import checksheet_parameters

PW = "Belrise@2026"


class ProcessCatalogueTests(TestCase):
    """The catalogue is seeded up front - the admin never types it in."""

    @classmethod
    def setUpTestData(cls):
        call_command("seed_demo", verbosity=0)
        call_command("seed_process_catalogue", verbosity=0)

    def test_six_processes_exist_with_dispatch_split_from_pdi(self):
        codes = list(Process.objects.order_by("sequence").values_list("code", flat=True))
        self.assertEqual(codes, [
            ProcessCode.BENDING, ProcessCode.PRESSING, ProcessCode.WELDING,
            ProcessCode.PAINTING, ProcessCode.PDI, ProcessCode.DISPATCH,
        ])

    def test_pressing_has_its_four_operations(self):
        pressing = Process.objects.get(code=ProcessCode.PRESSING)
        names = set(pressing.operation_list.values_list("name", flat=True))
        self.assertTrue({"Blanking", "Forming", "Piercing", "Restriking"} <= names)

    def test_painting_has_powder_coating_and_ced(self):
        painting = Process.objects.get(code=ProcessCode.PAINTING)
        names = set(painting.operation_list.values_list("name", flat=True))
        self.assertTrue({"Powder Coating", "CED"} <= names)

    def test_welding_has_seven_process_wide_stages(self):
        welding = Process.objects.get(code=ProcessCode.WELDING)
        self.assertTrue(welding.requires_stages)
        self.assertEqual(welding.stage_list.count(), 7)
        self.assertEqual(
            list(welding.stage_list.values_list("sequence", flat=True)), list(range(1, 8))
        )

    def test_painting_pdi_and_dispatch_work_on_the_major_part(self):
        major = set(
            Process.objects.filter(builds_major_part=True).values_list("code", flat=True)
        )
        self.assertEqual(
            major, {ProcessCode.PAINTING, ProcessCode.PDI, ProcessCode.DISPATCH}
        )

    def test_seeding_is_idempotent(self):
        before = (Process.objects.count(), Operation.objects.count(),
                  OperationStage.objects.count())
        call_command("seed_process_catalogue", verbosity=0)
        after = (Process.objects.count(), Operation.objects.count(),
                 OperationStage.objects.count())
        self.assertEqual(before, after)


class RegistrationHandoffTests(TestCase):
    """Registering a major product leads straight into its own process list."""

    @classmethod
    def setUpTestData(cls):
        call_command("seed_demo", verbosity=0)
        call_command("seed_process_catalogue", verbosity=0)

    def setUp(self):
        assert self.client.login(username="MD-001", password=PW)

    def test_creating_a_product_lands_on_its_processes(self):
        r = self.client.post(reverse("portal:md_product_create"), {
            "product_code": "HAND-01", "name": "Handoff Assy", "uom": "Nos",
            "standard_target_qty": "5",
        })
        self.assertRedirects(r, reverse("portal:mb_processes", args=["HAND-01"]))

    def test_editing_a_product_still_returns_to_its_detail_page(self):
        product = Product.objects.first()
        r = self.client.post(
            reverse("portal:md_product_edit", args=[product.product_code]),
            {"name": product.name, "uom": product.uom,
             "standard_target_qty": "5", "is_active": "on"},
        )
        self.assertRedirects(
            r, reverse("portal:md_product_detail", args=[product.product_code])
        )

    def test_the_add_product_form_has_no_leaked_template_comment(self):
        r = self.client.get(reverse("portal:md_product_create"))
        self.assertNotContains(r, "{#")
        self.assertNotContains(r, "process builder")


class BuilderNavigationTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("seed_demo", verbosity=0)
        call_command("seed_process_catalogue", verbosity=0)
        cls.product = Product.objects.first()

    def setUp(self):
        assert self.client.login(username="MD-001", password=PW)

    def test_builder_lists_products(self):
        r = self.client.get(reverse("portal:mb_home"))
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, self.product.product_code)

    def test_product_opens_all_six_process_tiles(self):
        r = self.client.get(reverse("portal:mb_processes", args=[self.product.product_code]))
        self.assertEqual(r.status_code, 200)
        self.assertEqual(len(r.context["tiles"]), 6)
        for name in ("Bending", "Pressing", "Welding", "Painting", "PDI", "Dispatch"):
            self.assertContains(r, name)

    def test_pressing_offers_its_four_operations(self):
        r = self.client.get(
            reverse("portal:mb_process", args=[self.product.product_code, "pressing"])
        )
        self.assertEqual(r.status_code, 200)
        labels = [n["label"] for n in r.context["nodes"]]
        self.assertEqual(labels, ["Blanking", "Forming", "Piercing", "Restriking"])

    def test_welding_offers_seven_stages(self):
        r = self.client.get(
            reverse("portal:mb_process", args=[self.product.product_code, "welding"])
        )
        self.assertEqual(r.status_code, 200)
        self.assertEqual(len(r.context["nodes"]), 7)

    def test_bending_goes_straight_to_its_sub_parts(self):
        r = self.client.get(
            reverse("portal:mb_process", args=[self.product.product_code, "bending"])
        )
        self.assertRedirects(
            r, reverse("portal:mb_node", args=[self.product.product_code, "bending", "direct"])
        )

    def test_every_node_page_renders(self):
        targets = [
            ("bending", "direct"), ("pressing", "OP-PRS-BLANKING"),
            ("welding", "stage-3"), ("painting", "OP-PNT-CED"),
            ("pdi", "direct"), ("dispatch", "direct"),
        ]
        for process, node in targets:
            with self.subTest(process=process, node=node):
                r = self.client.get(
                    reverse("portal:mb_node", args=[self.product.product_code, process, node])
                )
                self.assertEqual(r.status_code, 200)


class SubPartTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("seed_demo", verbosity=0)
        call_command("seed_process_catalogue", verbosity=0)
        cls.product = Product.objects.first()

    def setUp(self):
        assert self.client.login(username="MD-001", password=PW)

    def _add(self, process, node, part_number, name="Bracket"):
        return self.client.post(
            reverse("portal:mb_node_action", args=[self.product.product_code, process, node]),
            {"action": "create", "part_number": part_number, "name": name,
             "quantity_per_assembly": "2"},
        )

    def test_sub_part_added_under_a_pressing_operation(self):
        r = self._add("pressing", "OP-PRS-PIERCING", "SP-100")
        self.assertEqual(r.status_code, 302)
        component = ProductComponent.objects.get(product=self.product, part_number="SP-100")
        self.assertEqual(component.quantity_per_assembly, 2)
        booking = ComponentOperation.objects.get(component=component)
        self.assertEqual(booking.operation.code, "OP-PRS-PIERCING")
        self.assertIsNone(booking.stage)

    def test_a_process_with_no_tiles_shows_every_sub_part_routed_through_it(self):
        """Sub-parts routed before the builder existed sit on their own
        operation, not on the process default - they must still show up."""
        bending = Process.objects.get(code=ProcessCode.BENDING)
        sample = ComponentOperation.objects.filter(process=bending).exclude(
            operation=bending.default_operation
        ).select_related("component__product").first()
        self.assertIsNotNone(sample, "seed_demo routes components on named operations")

        product = sample.component.product
        legacy = ComponentOperation.objects.filter(
            component__product=product, process=bending
        ).exclude(operation=bending.default_operation)

        r = self.client.get(
            reverse("portal:mb_node", args=[product.product_code, "bending", "direct"])
        )
        self.assertEqual(r.status_code, 200)
        shown = {b.pk for b in r.context["booked"]}
        self.assertTrue({b.pk for b in legacy} <= shown)

    def test_a_node_never_shows_another_products_sub_parts(self):
        self.client.post(reverse("portal:md_product_create"), {
            "product_code": "SCOPE-1", "name": "Scoped", "uom": "Nos",
            "standard_target_qty": "1",
        })
        r = self.client.get(reverse("portal:mb_node", args=["SCOPE-1", "bending", "direct"]))
        self.assertEqual(list(r.context["booked"]), [])
        self.assertEqual(list(r.context["available"]), [])

    def test_sub_part_added_under_a_welding_stage(self):
        self._add("welding", "stage-5", "SP-200")
        booking = ComponentOperation.objects.get(component__part_number="SP-200")
        self.assertEqual(booking.stage.sequence, 5)
        self.assertEqual(booking.process.code, ProcessCode.WELDING)

    def test_same_sub_part_can_sit_on_several_welding_stages(self):
        self._add("welding", "stage-1", "SP-300")
        component = ProductComponent.objects.get(part_number="SP-300")
        for stage in ("stage-2", "stage-7"):
            r = self.client.post(
                reverse("portal:mb_node_action",
                        args=[self.product.product_code, "welding", stage]),
                {"action": "attach", "component": component.pk},
            )
            self.assertEqual(r.status_code, 302)
        self.assertEqual(
            sorted(ComponentOperation.objects.filter(component=component)
                   .values_list("stage__sequence", flat=True)),
            [1, 2, 7],
        )

    def test_duplicate_part_number_is_rejected(self):
        self._add("bending", "direct", "SP-400")
        self._add("bending", "direct", "SP-400")
        self.assertEqual(
            ProductComponent.objects.filter(product=self.product, part_number="SP-400").count(), 1
        )

    def test_booking_the_same_sub_part_twice_on_one_node_is_rejected(self):
        self._add("bending", "direct", "SP-500")
        component = ProductComponent.objects.get(part_number="SP-500")
        self.client.post(
            reverse("portal:mb_node_action", args=[self.product.product_code, "bending", "direct"]),
            {"action": "attach", "component": component.pk},
        )
        self.assertEqual(ComponentOperation.objects.filter(component=component).count(), 1)

    def test_sub_part_can_be_detached(self):
        self._add("bending", "direct", "SP-600")
        booking = ComponentOperation.objects.get(component__part_number="SP-600")
        r = self.client.post(
            reverse("portal:mb_node_action", args=[self.product.product_code, "bending", "direct"]),
            {"action": "detach", "booking": booking.pk},
        )
        self.assertEqual(r.status_code, 302)
        self.assertFalse(ComponentOperation.objects.filter(pk=booking.pk).exists())
        # The sub-part itself survives; only the booking is removed.
        self.assertTrue(ProductComponent.objects.filter(part_number="SP-600").exists())


class PaintingRegistrationTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("seed_demo", verbosity=0)
        call_command("seed_process_catalogue", verbosity=0)

    def setUp(self):
        assert self.client.login(username="MD-001", password=PW)

    def _painting_op(self, name):
        return Operation.objects.get(process__code=ProcessCode.PAINTING, name=name)

    def test_painting_chosen_at_registration_routes_the_major_part(self):
        powder = self._painting_op("Powder Coating")
        r = self.client.post(reverse("portal:md_product_create"), {
            "product_code": "PNT-001", "name": "Painted Bracket", "uom": "Nos",
            "standard_target_qty": "10", "painting_operations": [str(powder.pk)],
        })
        self.assertEqual(r.status_code, 302)
        product = Product.objects.get(product_code="PNT-001")
        self.assertEqual(product.painting_label, "Powder Coating")

        # The major part shows under the coating it was registered for...
        r = self.client.get(
            reverse("portal:mb_node", args=["PNT-001", "painting", "OP-PNT-POWDER"])
        )
        self.assertTrue(r.context["major_selected"])
        # ...and not under the other one.
        r = self.client.get(reverse("portal:mb_node", args=["PNT-001", "painting", "OP-PNT-CED"]))
        self.assertFalse(r.context["major_selected"])

    def test_a_product_can_take_both_coatings(self):
        both = [str(self._painting_op(n).pk) for n in ("Powder Coating", "CED")]
        self.client.post(reverse("portal:md_product_create"), {
            "product_code": "PNT-002", "name": "Twice Coated", "uom": "Nos",
            "standard_target_qty": "10", "painting_operations": both,
        })
        product = Product.objects.get(product_code="PNT-002")
        self.assertEqual(product.painting_operations.count(), 2)
        for node in ("OP-PNT-POWDER", "OP-PNT-CED"):
            r = self.client.get(reverse("portal:mb_node", args=["PNT-002", "painting", node]))
            self.assertTrue(r.context["major_selected"])

    def test_registration_offers_only_the_two_coating_lines(self):
        """Painting's other routable operations (surface prep, curing, final
        inspection) are not coating lines and must not appear as choices."""
        r = self.client.get(reverse("portal:md_product_create"))
        self.assertEqual(r.status_code, 200)
        offered = sorted(op.name for op in r.context["painting_operations"])
        self.assertEqual(offered, ["CED", "Powder Coating"])

    def test_a_non_coating_painting_operation_cannot_be_posted(self):
        stray = Operation.objects.filter(
            process__code=ProcessCode.PAINTING, is_process_step=False
        ).first()
        self.assertIsNotNone(stray, "seed_demo leaves non-step painting operations")
        self.client.post(reverse("portal:md_product_create"), {
            "product_code": "PNT-005", "name": "Smuggled", "uom": "Nos",
            "standard_target_qty": "1", "painting_operations": [str(stray.pk)],
        })
        product = Product.objects.get(product_code="PNT-005")
        self.assertEqual(product.painting_operations.count(), 0)

    def test_unpainted_product_is_not_routed_to_painting(self):
        self.client.post(reverse("portal:md_product_create"), {
            "product_code": "PNT-003", "name": "Bare Bracket", "uom": "Nos",
            "standard_target_qty": "10",
        })
        product = Product.objects.get(product_code="PNT-003")
        self.assertEqual(product.painting_label, "Not painted")
        r = self.client.get(reverse("portal:mb_node", args=["PNT-003", "painting", "OP-PNT-CED"]))
        self.assertFalse(r.context["major_selected"])

    def test_pdi_and_dispatch_always_receive_the_major_part(self):
        self.client.post(reverse("portal:md_product_create"), {
            "product_code": "PNT-004", "name": "Any Bracket", "uom": "Nos",
            "standard_target_qty": "10",
        })
        for process in ("pdi", "dispatch"):
            r = self.client.get(reverse("portal:mb_node", args=["PNT-004", process, "direct"]))
            self.assertTrue(r.context["major_selected"])


class PaintingAutoRoutingTests(TestCase):
    """Ticking a coating line routes Painting and puts it in front of the operator."""

    @classmethod
    def setUpTestData(cls):
        call_command("seed_demo", verbosity=0)
        call_command("seed_process_catalogue", verbosity=0)

    def setUp(self):
        assert self.client.login(username="MD-001", password=PW)

    def _op(self, name):
        return Operation.objects.get(process__code=ProcessCode.PAINTING, name=name)

    def _register(self, code, *coatings):
        self.client.post(reverse("portal:md_product_create"), {
            "product_code": code, "name": f"{code} Assy", "uom": "Nos",
            "standard_target_qty": "10",
            "painting_operations": [str(self._op(c).pk) for c in coatings],
        })
        return Product.objects.get(product_code=code)

    def _painting_steps(self, product):
        routing = product.active_routing
        if routing is None:
            return []
        return list(
            routing.steps.filter(process__code=ProcessCode.PAINTING)
            .select_related("operation").order_by("step_no")
        )

    def test_ticking_a_coating_routes_painting(self):
        product = self._register("AR-001", "Powder Coating")
        steps = self._painting_steps(product)
        self.assertEqual([s.operation.name for s in steps], ["Powder Coating"])

    def test_ticking_both_routes_both(self):
        product = self._register("AR-002", "Powder Coating", "CED")
        steps = self._painting_steps(product)
        self.assertEqual(
            sorted(s.operation.name for s in steps), ["CED", "Powder Coating"]
        )

    def test_no_coating_means_no_painting_step(self):
        product = self._register("AR-003")
        self.assertEqual(self._painting_steps(product), [])

    def test_unticking_removes_the_painting_step_again(self):
        product = self._register("AR-004", "CED")
        self.assertEqual(len(self._painting_steps(product)), 1)

        self.client.post(reverse("portal:md_product_edit", args=["AR-004"]), {
            "name": product.name, "uom": product.uom,
            "standard_target_qty": "10", "is_active": "on",
        })
        self.assertEqual(self._painting_steps(product), [])

    def test_routing_step_numbers_stay_contiguous(self):
        product = self._register("AR-005", "Powder Coating", "CED")
        numbers = list(product.active_routing.steps.order_by("step_no")
                       .values_list("step_no", flat=True))
        self.assertEqual(numbers, list(range(1, len(numbers) + 1)))

    def test_painting_is_slotted_after_earlier_processes(self):
        """On a product that already has a route, Painting lands in sequence."""
        product = Product.objects.exclude(product_code__startswith="AR-").first()
        routing = product.active_routing
        self.assertIsNotNone(routing, "seed_demo routes its products")
        routing.steps.filter(process__code=ProcessCode.PAINTING).delete()

        self.client.post(reverse("portal:md_product_edit", args=[product.product_code]), {
            "name": product.name, "uom": product.uom, "standard_target_qty": "10",
            "is_active": "on", "painting_operations": [str(self._op("CED").pk)],
        })
        ordered = list(routing.steps.select_related("process").order_by("step_no"))
        sequences = [s.process.sequence for s in ordered]
        self.assertEqual(sequences, sorted(sequences), [s.process.name for s in ordered])

    def test_both_coatings_still_produce_one_painting_process_row(self):
        """
        A routing may carry two Painting steps, but ProductionProcess allows one
        row per process per order - expanding both used to raise IntegrityError.
        """
        from apps.production.services import create_production_order

        product = self._register("AR-DUP", "Powder Coating", "CED")
        self.assertEqual(len(self._painting_steps(product)), 2)

        order = create_production_order(product=product, target_quantity=5)
        painting = order.processes.filter(process__code=ProcessCode.PAINTING)
        self.assertEqual(painting.count(), 1)

    def test_a_second_coating_added_later_does_not_duplicate_the_row(self):
        from apps.production.services import create_production_order, sync_order_components

        product = self._register("AR-DUP2", "Powder Coating")
        order = create_production_order(product=product, target_quantity=5)

        self.client.post(reverse("portal:md_product_edit", args=["AR-DUP2"]), {
            "name": product.name, "uom": product.uom, "standard_target_qty": "10",
            "is_active": "on",
            "painting_operations": [str(self._op(n).pk) for n in ("Powder Coating", "CED")],
        })
        sync_order_components(order)          # what the operator screens call
        self.assertEqual(
            order.processes.filter(process__code=ProcessCode.PAINTING).count(), 1
        )

    def test_the_create_production_screen_accepts_a_two_coating_product(self):
        product = self._register("AR-DUP3", "Powder Coating", "CED")
        r = self.client.post(reverse("portal:prod_create"), {
            "product": product.pk, "target_quantity": "5", "priority": "MEDIUM",
        })
        self.assertEqual(r.status_code, 302)

    def test_the_machine_user_sees_painting_on_a_new_order(self):
        from apps.production.services import create_production_order

        product = self._register("AR-006", "Powder Coating")
        order = create_production_order(product=product, target_quantity=5)
        self.assertIn(
            ProcessCode.PAINTING,
            [pp.process.code for pp in order.ordered_processes],
        )

    def test_painting_reaches_an_order_raised_before_it_was_routed(self):
        from apps.production.services import create_production_order

        product = self._register("AR-007")          # no coating yet
        order = create_production_order(product=product, target_quantity=5)
        self.assertNotIn(
            ProcessCode.PAINTING, [pp.process.code for pp in order.ordered_processes]
        )

        # The admin ticks CED afterwards.
        self.client.post(reverse("portal:md_product_edit", args=["AR-007"]), {
            "name": product.name, "uom": product.uom, "standard_target_qty": "10",
            "is_active": "on", "painting_operations": [str(self._op("CED").pk)],
        })

        # The operator opening the order picks it up without a new Production ID.
        self.client.logout()
        assert self.client.login(username="OP-BND-001", password=PW)
        self.client.get(reverse("portal:op_processes", args=[order.production_id]))
        order.refresh_from_db()
        self.assertIn(
            ProcessCode.PAINTING, [pp.process.code for pp in order.ordered_processes]
        )


class MajorPartOperatorTests(TestCase):
    """Painting, PDI and Dispatch work the major part, so the operator can open it."""

    @classmethod
    def setUpTestData(cls):
        call_command("seed_demo", verbosity=0)
        call_command("seed_process_catalogue", verbosity=0)

    def _painted_order(self, code="MP-001"):
        from apps.production.services import create_production_order

        assert self.client.login(username="MD-001", password=PW)
        ced = Operation.objects.get(code="OP-PNT-CED")
        self.client.post(reverse("portal:md_product_create"), {
            "product_code": code, "name": f"{code} Assy", "part_number": f"{code}-PN",
            "uom": "Nos", "standard_target_qty": "10",
            "painting_operations": [str(ced.pk)],
        })
        product = Product.objects.get(product_code=code)
        order = create_production_order(product=product, target_quantity=20)
        self.client.logout()
        return product, order

    def test_operator_sees_the_major_part_under_painting(self):
        product, order = self._painted_order()
        assert self.client.login(username="OP-PNT-001", password=PW)

        r = self.client.get(
            reverse("portal:op_process_components", args=[order.production_id, "painting"])
        )
        self.assertEqual(r.status_code, 200)
        rows = r.context["rows"]
        self.assertEqual(len(rows), 1)
        self.assertTrue(rows[0]["is_major"])
        self.assertEqual(rows[0]["item"].part_number, product.part_number)
        self.assertEqual(rows[0]["required_quantity"], 20)
        self.assertContains(r, "Major Part")

    def test_operator_can_open_the_major_part_and_reach_its_checksheet(self):
        product, order = self._painted_order("MP-002")
        assert self.client.login(username="OP-PNT-001", password=PW)

        r = self.client.get(reverse("portal:op_operation", args=[
            order.production_id, product.part_number, "painting"]))
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.context["component"].part_number, product.part_number)

        r = self.client.get(reverse("portal:op_checksheet", args=[
            order.production_id, product.part_number, "painting"]))
        self.assertEqual(r.status_code, 200)

    def test_the_major_part_checksheet_is_the_one_built_in_master_data(self):
        product, order = self._painted_order("MP-003")

        assert self.client.login(username="MD-001", password=PW)
        self.client.post(
            reverse("portal:mb_major_checksheet", args=[product.product_code, "painting", "OP-PNT-CED"]),
            {"action": "add", "name": "Coating Thickness", "specification": "60-80 um",
             "lower_limit": "60", "upper_limit": "80", "uom": "um"},
        )
        self.client.logout()

        assert self.client.login(username="OP-PNT-001", password=PW)
        r = self.client.get(reverse("portal:op_checksheet", args=[
            order.production_id, product.part_number, "painting"]))
        self.assertEqual([p.name for p in r.context["parameters"]], ["Coating Thickness"])

    def test_operator_can_record_production_against_the_major_part(self):
        product, order = self._painted_order("MP-004")
        assert self.client.login(username="OP-PNT-001", password=PW)

        r = self.client.post(
            reverse("portal:op_counter", args=[
                order.production_id, product.part_number, "painting"]),
            {"input_quantity": "10", "good_quantity": "9", "rework_quantity": "1",
             "reject_quantity": "0", "pending_quantity": "0"},
        )
        self.assertEqual(r.status_code, 302, r.context.get("messages") if r.context else "")
        pp = order.processes.get(process__code=ProcessCode.PAINTING)
        self.assertEqual(pp.good_quantity, 9)

    def test_an_unpainted_product_keeps_the_major_part_out_of_painting(self):
        from apps.production.services import create_production_order

        assert self.client.login(username="MD-001", password=PW)
        self.client.post(reverse("portal:md_product_create"), {
            "product_code": "MP-005", "name": "Bare", "part_number": "MP-005-PN",
            "uom": "Nos", "standard_target_qty": "10",
        })
        product = Product.objects.get(product_code="MP-005")
        order = create_production_order(product=product, target_quantity=5)
        self.assertNotIn(
            ProcessCode.PAINTING, [pp.process.code for pp in order.ordered_processes]
        )

    def test_an_unknown_part_number_is_still_a_404(self):
        product, order = self._painted_order("MP-006")
        assert self.client.login(username="OP-PNT-001", password=PW)
        r = self.client.get(reverse("portal:op_operation", args=[
            order.production_id, "NO-SUCH-PART", "painting"]))
        self.assertEqual(r.status_code, 404)


class ChecksheetBuilderTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("seed_demo", verbosity=0)
        call_command("seed_process_catalogue", verbosity=0)
        cls.product = Product.objects.first()

    def setUp(self):
        assert self.client.login(username="MD-001", password=PW)

    def _sub_part(self, process, node, part_number):
        self.client.post(
            reverse("portal:mb_node_action", args=[self.product.product_code, process, node]),
            {"action": "create", "part_number": part_number, "name": part_number},
        )
        return ComponentOperation.objects.get(component__part_number=part_number)

    def _add_row(self, booking, name, lower="10", upper="12"):
        return self.client.post(reverse("portal:mb_checksheet", args=[booking.pk]), {
            "action": "add", "name": name, "specification": "11 +/- 1",
            "lower_limit": lower, "upper_limit": upper, "uom": "mm",
        })

    def test_checksheet_row_added_by_hand(self):
        booking = self._sub_part("bending", "direct", "CS-100")
        r = self._add_row(booking, "Bend Angle")
        self.assertEqual(r.status_code, 302)
        row = QualityParameter.objects.get(name="Bend Angle")
        self.assertTrue(row.is_checksheet)
        self.assertEqual(row.component, booking.component)
        self.assertEqual(row.operation, booking.operation)

    def test_each_sub_part_gets_its_own_checksheet(self):
        first = self._sub_part("bending", "direct", "CS-200")
        second = self._sub_part("bending", "direct", "CS-201")
        self._add_row(first, "Length")
        self._add_row(second, "Width")

        first_rows = checksheet_parameters(
            component=first.component, operation=first.operation,
            product=self.product, checksheet_only=True,
        )
        second_rows = checksheet_parameters(
            component=second.component, operation=second.operation,
            product=self.product, checksheet_only=True,
        )
        self.assertEqual([r.name for r in first_rows], ["Length"])
        self.assertEqual([r.name for r in second_rows], ["Width"])

    def _stage_row(self, node, name):
        return self.client.post(
            reverse("portal:mb_major_checksheet",
                    args=[self.product.product_code, "welding", node]),
            {"action": "add", "name": name, "specification": "as drawing",
             "lower_limit": "1", "upper_limit": "2", "uom": "mm"},
        )

    def test_each_welding_stage_has_one_checksheet_of_its_own(self):
        self._stage_row("stage-2", "Tack Gap")
        self._stage_row("stage-6", "Final Weld Throat")
        welding = Process.objects.get(code=ProcessCode.WELDING)

        for sequence, expected in ((2, "Tack Gap"), (6, "Final Weld Throat")):
            rows = checksheet_parameters(
                product=self.product, operation=welding.default_operation,
                stage=welding.stage_list.get(sequence=sequence), checksheet_only=True,
            )
            self.assertEqual([r.name for r in rows], [expected])

    def test_the_parts_of_a_stage_share_that_one_checksheet(self):
        """A stage is checked as an assembly - its parts carry no sheet."""
        first = self._sub_part("welding", "stage-3", "CS-300")
        self._sub_part("welding", "stage-3", "CS-301")
        self._stage_row("stage-3", "Weld Throat")

        # The old per-part route now leads to the stage's single checksheet.
        r = self.client.get(reverse("portal:mb_checksheet", args=[first.pk]))
        self.assertRedirects(r, reverse(
            "portal:mb_major_checksheet",
            args=[self.product.product_code, "welding", "stage-3"],
        ))

        # And no per-part rows exist for a stage booking.
        self.assertFalse(
            QualityParameter.objects.filter(component__isnull=False, stage__isnull=False).exists()
        )

    def test_the_stage_page_offers_a_single_checksheet(self):
        self._stage_row("stage-4", "Gap")
        r = self.client.get(reverse(
            "portal:mb_node", args=[self.product.product_code, "welding", "stage-4"]))
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.context["stage_rows"], 1)
        self.assertContains(r, "Stage Checksheet")
        # No per-part checksheet buttons on a stage.
        self.assertNotContains(r, "/master-data/checksheet/")

    def test_rows_can_be_edited_and_deleted(self):
        booking = self._sub_part("pressing", "OP-PRS-FORMING", "CS-400")
        self._add_row(booking, "Draw Depth")
        row = QualityParameter.objects.get(name="Draw Depth")

        r = self.client.post(reverse("portal:mb_checksheet", args=[booking.pk]), {
            "action": "save", f"row_{row.pk}_name": "Draw Depth (mm)",
            f"row_{row.pk}_specification": "20 +/- 0.5",
            f"row_{row.pk}_lower_limit": "19.5", f"row_{row.pk}_upper_limit": "20.5",
            f"row_{row.pk}_uom": "mm", f"row_{row.pk}_sequence": "1",
            f"row_{row.pk}_is_critical": "on",
        })
        self.assertEqual(r.status_code, 302)
        row.refresh_from_db()
        self.assertEqual(row.name, "Draw Depth (mm)")
        self.assertTrue(row.is_critical)

        self.client.post(reverse("portal:mb_checksheet", args=[booking.pk]),
                         {"action": "delete", "row": row.pk})
        self.assertFalse(QualityParameter.objects.filter(pk=row.pk).exists())

    def test_inverted_limits_are_rejected(self):
        booking = self._sub_part("bending", "direct", "CS-500")
        self._add_row(booking, "Backwards", lower="50", upper="10")
        self.assertFalse(QualityParameter.objects.filter(name="Backwards").exists())

    def test_pdi_checklist_is_built_against_the_major_part(self):
        url = reverse("portal:mb_major_checksheet",
                      args=[self.product.product_code, "pdi", "direct"])
        r = self.client.post(url, {
            "action": "add", "name": "Overall Length", "specification": "500 +/- 2",
            "lower_limit": "498", "upper_limit": "502", "uom": "mm",
        })
        self.assertEqual(r.status_code, 302)
        row = QualityParameter.objects.get(name="Overall Length")
        self.assertEqual(row.product, self.product)
        self.assertIsNone(row.component)
        self.assertTrue(row.is_checksheet)

        r = self.client.get(url)
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "Overall Length")


class PDIChecklistFlowTests(TestCase):
    """What the admin builds is what the inspector fills in."""

    @classmethod
    def setUpTestData(cls):
        call_command("seed_demo", verbosity=0)
        call_command("seed_process_catalogue", verbosity=0)

    def test_inspector_sees_the_checklist_built_in_master_data(self):
        from apps.pdi.models import PDIOrder
        from apps.portal.views.pdi_views import DEFAULT_PDI_CHECKLIST, pdi_checklist_for

        pdi_order = PDIOrder.objects.select_related("product").first()
        self.assertIsNotNone(pdi_order, "seed_demo should leave at least one PDI order")
        product = pdi_order.product

        # With nothing built, the generic list stands in.
        self.assertEqual(
            [r["parameter"] for r in pdi_checklist_for(product)],
            [r["parameter"] for r in DEFAULT_PDI_CHECKLIST],
        )

        assert self.client.login(username="MD-001", password=PW)
        url = reverse("portal:mb_major_checksheet", args=[product.product_code, "pdi", "direct"])
        for name in ("Overall Height", "Weld Integrity"):
            self.client.post(url, {"action": "add", "name": name,
                                   "specification": "As per drawing",
                                   "lower_limit": "10", "upper_limit": "20", "uom": "mm"})

        built = pdi_checklist_for(product)
        self.assertEqual([r["parameter"] for r in built], ["Overall Height", "Weld Integrity"])

        # And the inspector's screen renders those rows, not the generic ones.
        self.client.logout()
        assert self.client.login(username="PD-001", password=PW)
        r = self.client.get(reverse("portal:pdi_inspection", args=[pdi_order.pdi_id]))
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "Overall Height")
        self.assertNotContains(r, "Customer Requirement")

    def test_each_product_keeps_its_own_pdi_checklist(self):
        from apps.portal.views.pdi_views import pdi_checklist_for

        assert self.client.login(username="MD-001", password=PW)
        products = list(Product.objects.order_by("product_code")[:2])
        for product, parameter in zip(products, ["First Only", "Second Only"]):
            self.client.post(
                reverse("portal:mb_major_checksheet", args=[product.product_code, "pdi", "direct"]),
                {"action": "add", "name": parameter, "specification": "x"},
            )
        self.assertEqual([r["parameter"] for r in pdi_checklist_for(products[0])], ["First Only"])
        self.assertEqual([r["parameter"] for r in pdi_checklist_for(products[1])], ["Second Only"])


# Image uploads must never land in the project's real media directory.
@override_settings(MEDIA_ROOT=tempfile.mkdtemp(prefix="budve-test-media-"))
class WeldingStageAssemblyTests(TestCase):
    """Each welding stage joins several parts and has its own 'after welding' photo."""

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(settings.MEDIA_ROOT, ignore_errors=True)
        super().tearDownClass()

    @classmethod
    def setUpTestData(cls):
        call_command("seed_demo", verbosity=0)
        call_command("seed_process_catalogue", verbosity=0)
        cls.product = Product.objects.first()

    def setUp(self):
        assert self.client.login(username="MD-001", password=PW)

    def _image(self, name="weld.png"):
        # A 1x1 PNG is enough for ImageField validation.
        import base64

        from django.core.files.uploadedfile import SimpleUploadedFile

        data = base64.b64decode(
            "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
        )
        return SimpleUploadedFile(name, data, content_type="image/png")

    def _add_part(self, stage_node, part_number):
        return self.client.post(
            reverse("portal:mb_node_action",
                    args=[self.product.product_code, "welding", stage_node]),
            {"action": "create", "part_number": part_number, "name": part_number,
             "image": self._image(f"{part_number}.png")},
        )

    def test_a_stage_takes_several_parts_welded_together(self):
        for part in ("WP-1", "WP-2", "WP-3"):
            self._add_part("stage-2", part)
        booked = ComponentOperation.objects.filter(
            component__product=self.product, stage__sequence=2
        )
        self.assertEqual(booked.count(), 3)

    def test_part_images_are_stored_and_shown_in_the_builder(self):
        self._add_part("stage-4", "WP-IMG")
        component = ProductComponent.objects.get(part_number="WP-IMG")
        self.assertTrue(component.image, "the uploaded sub-part image should be kept")

        r = self.client.get(reverse(
            "portal:mb_node", args=[self.product.product_code, "welding", "stage-4"]))
        self.assertContains(r, component.image.url)

    def test_after_welding_photo_is_saved_per_product_and_stage(self):
        from apps.master_data.models import StageAssembly

        url = reverse("portal:mb_stage_assembly",
                      args=[self.product.product_code, "welding", "stage-5"])
        r = self.client.post(url, {"image": self._image(), "notes": "Fillet both sides"})
        self.assertEqual(r.status_code, 302)

        assembly = StageAssembly.objects.get(
            product=self.product, stage__sequence=5, stage__process__code=ProcessCode.WELDING
        )
        self.assertTrue(assembly.image)
        self.assertEqual(assembly.notes, "Fillet both sides")

        # It belongs to this stage only.
        self.assertFalse(
            StageAssembly.objects.filter(product=self.product, stage__sequence=6).exists()
        )

    def test_after_welding_photo_can_be_removed(self):
        from apps.master_data.models import StageAssembly

        url = reverse("portal:mb_stage_assembly",
                      args=[self.product.product_code, "welding", "stage-1"])
        self.client.post(url, {"image": self._image()})
        self.client.post(url, {"action": "clear"})
        assembly = StageAssembly.objects.get(product=self.product, stage__sequence=1)
        self.assertFalse(assembly.image)

    def test_a_non_stage_process_rejects_an_assembly_photo(self):
        from apps.master_data.models import StageAssembly

        r = self.client.post(
            reverse("portal:mb_stage_assembly",
                    args=[self.product.product_code, "bending", "direct"]),
            {"image": self._image()},
        )
        self.assertEqual(r.status_code, 302)
        self.assertEqual(StageAssembly.objects.count(), 0)

    def test_the_welder_sees_each_stage_with_its_parts_and_assembly_photo(self):
        from apps.production.services import create_production_order

        self._add_part("stage-3", "WLD-A")
        self._add_part("stage-3", "WLD-B")
        self._add_part("stage-7", "WLD-C")
        self.client.post(
            reverse("portal:mb_stage_assembly",
                    args=[self.product.product_code, "welding", "stage-3"]),
            {"image": self._image(), "notes": "Check gap before tacking"},
        )
        order = create_production_order(product=self.product, target_quantity=12)
        self.client.logout()

        assert self.client.login(username="OP-WLD-001", password=PW)
        r = self.client.get(
            reverse("portal:op_process_components", args=[order.production_id, "welding"])
        )
        self.assertEqual(r.status_code, 200)

        groups = {g["stage"].sequence: g for g in r.context["stage_groups"]}
        self.assertEqual(sorted(groups), [3, 7])
        self.assertEqual(
            sorted(p["item"].part_number for p in groups[3]["parts"]), ["WLD-A", "WLD-B"]
        )
        self.assertEqual(groups[3]["assembly"].notes, "Check gap before tacking")
        self.assertIsNone(groups[7]["assembly"])

        # The parts' own images and the assembly photo both reach the welder.
        self.assertContains(r, groups[3]["assembly"].image.url)
        self.assertContains(r, groups[3]["parts"][0]["item"].image.url)
        self.assertContains(r, "After welding")

    def test_the_welder_fills_one_checksheet_for_the_whole_stage(self):
        from apps.production.services import create_production_order
        from apps.quality.models import Inspection

        self._add_part("stage-2", "WS-A")
        self._add_part("stage-2", "WS-B")
        row = self.client.post(
            reverse("portal:mb_major_checksheet",
                    args=[self.product.product_code, "welding", "stage-2"]),
            {"action": "add", "name": "Weld Throat", "specification": "5 +/- 0.5",
             "lower_limit": "4.5", "upper_limit": "5.5", "uom": "mm"},
        )
        self.assertEqual(row.status_code, 302)
        order = create_production_order(product=self.product, target_quantity=10)
        self.client.logout()

        assert self.client.login(username="OP-WLD-001", password=PW)
        url = reverse("portal:op_stage_checksheet",
                      args=[order.production_id, "welding", 2])

        r = self.client.get(url)
        self.assertEqual(r.status_code, 200)
        self.assertEqual([p.name for p in r.context["parameters"]], ["Weld Throat"])
        # Both parts and the assembly photo are on the same screen.
        self.assertEqual(
            sorted(p.part_number for p in r.context["parts"]), ["WS-A", "WS-B"]
        )

        param = r.context["parameters"][0]
        r = self.client.post(url, {f"actual_{param.pk}": "5.2", "remark": "ok"})
        self.assertEqual(r.status_code, 302)

        inspection = Inspection.objects.filter(production_order=order).latest("id")
        self.assertEqual(inspection.stage.sequence, 2)
        self.assertIsNone(inspection.component)
        self.assertEqual(inspection.status, "PASS")

    def test_a_failing_stage_checksheet_is_recorded_as_fail(self):
        from apps.production.services import create_production_order
        from apps.quality.models import Inspection

        self._add_part("stage-5", "WS-C")
        self.client.post(
            reverse("portal:mb_major_checksheet",
                    args=[self.product.product_code, "welding", "stage-5"]),
            {"action": "add", "name": "Gap", "lower_limit": "1", "upper_limit": "2"},
        )
        order = create_production_order(product=self.product, target_quantity=5)
        self.client.logout()

        assert self.client.login(username="OP-WLD-001", password=PW)
        url = reverse("portal:op_stage_checksheet", args=[order.production_id, "welding", 5])
        param = self.client.get(url).context["parameters"][0]
        self.client.post(url, {f"actual_{param.pk}": "9"})

        self.assertEqual(
            Inspection.objects.filter(production_order=order).latest("id").status, "FAIL"
        )

    def test_a_non_stage_process_has_no_stage_checksheet(self):
        from apps.production.services import create_production_order

        order = create_production_order(product=self.product, target_quantity=5)
        self.client.logout()
        assert self.client.login(username="OP-BND-001", password=PW)
        r = self.client.get(
            reverse("portal:op_stage_checksheet", args=[order.production_id, "bending", 1])
        )
        self.assertEqual(r.status_code, 404)

    def test_a_process_without_stages_has_no_stage_groups(self):
        from apps.production.services import create_production_order

        order = create_production_order(product=self.product, target_quantity=5)
        self.client.logout()
        assert self.client.login(username="OP-BND-001", password=PW)
        r = self.client.get(
            reverse("portal:op_process_components", args=[order.production_id, "bending"])
        )
        self.assertEqual(r.context["stage_groups"], [])


class BuilderPermissionTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("seed_demo", verbosity=0)
        call_command("seed_process_catalogue", verbosity=0)
        cls.product = Product.objects.first()

    def test_operator_cannot_open_the_builder(self):
        self.client.login(username="OP-BND-001", password=PW)
        r = self.client.get(reverse("portal:mb_home"))
        self.assertIn(r.status_code, (302, 403))

    def test_quality_user_can_read_but_not_write(self):
        self.client.login(username="QA-001", password=PW)
        self.assertEqual(self.client.get(reverse("portal:mb_home")).status_code, 200)

        r = self.client.post(
            reverse("portal:mb_node_action", args=[self.product.product_code, "bending", "direct"]),
            {"action": "create", "part_number": "NOPE-1", "name": "Nope"},
        )
        self.assertIn(r.status_code, (302, 403))
        self.assertFalse(ProductComponent.objects.filter(part_number="NOPE-1").exists())

    def test_welding_stage_can_be_renamed_by_the_master_data_admin(self):
        self.client.login(username="MD-001", password=PW)
        stage = Process.objects.get(code=ProcessCode.WELDING).stage_list.first()
        r = self.client.post(
            reverse("portal:mb_stage_rename", args=[self.product.product_code, "welding"]),
            {"stage": stage.pk, "name": "Fixture & Tack"},
        )
        self.assertEqual(r.status_code, 302)
        stage.refresh_from_db()
        self.assertEqual(stage.name, "Fixture & Tack")
