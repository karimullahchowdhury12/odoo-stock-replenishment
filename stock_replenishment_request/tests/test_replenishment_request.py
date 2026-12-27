from odoo.exceptions import AccessError, UserError
from odoo.tests import TransactionCase, new_test_user, tagged


@tagged("post_install", "-at_install")
class TestReplenishmentRequest(TransactionCase):
    """Workflow and security rules of stock_replenishment_request.

    The same checks as the manual XML-RPC script, but automatic:
    run with  ./odoo-bin -d test_db -i stock_replenishment_request
              --test-enable --test-tags /stock_replenishment_request --stop-after-init
    """

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.env.company
        cls.warehouse = cls.env["stock.warehouse"].search(
            [("company_id", "=", cls.company.id)], limit=1
        )
        cls.warehouse.int_type_id.active = True
        cls.src = cls.warehouse.lot_stock_id
        cls.dest = cls.env["stock.location"].create({
            "name": "Store B",
            "usage": "internal",
            "location_id": cls.warehouse.view_location_id.id,
            "company_id": cls.company.id,
        })
        cls.rice = cls.env["product.product"].create(
            {"name": "Rice", "type": "consu", "is_storable": True}
        )
        cls.milk = cls.env["product.product"].create(
            {"name": "Milk", "type": "consu", "is_storable": True}
        )
        Quant = cls.env["stock.quant"]
        Quant._update_available_quantity(cls.rice, cls.src, 100)
        Quant._update_available_quantity(cls.milk, cls.src, 100)

        cls.staff = new_test_user(cls.env, "repl_staff", groups="stock.group_stock_user")
        cls.manager = new_test_user(cls.env, "repl_manager", groups="stock.group_stock_manager")

    def _new_request(self, lines=((None, 20), (None, 50))):
        products = [self.rice, self.milk]
        return self.env["stock.replenishment.request"].with_user(self.staff).create({
            "location_id": self.src.id,
            "location_dest_id": self.dest.id,
            "line_ids": [
                (0, 0, {"product_id": (p or products[i]).id, "product_qty": qty})
                for i, (p, qty) in enumerate(lines)
            ],
        })

    # ------------------------------------------------------------------
    # Happy path
    # ------------------------------------------------------------------
    def test_manager_approve_creates_confirmed_transfer(self):
        request = self._new_request()
        self.assertEqual(request.state, "draft")
        self.assertTrue(request.name.startswith("RPL/"))

        request.with_user(self.manager).action_approve()

        self.assertEqual(request.state, "approved")
        picking = request.picking_id
        self.assertTrue(picking.replenishment_locked)
        self.assertIn(picking.state, ("confirmed", "assigned"))
        self.assertEqual(picking.location_id, self.src)
        self.assertEqual(picking.location_dest_id, self.dest)
        self.assertEqual(
            sorted(picking.move_ids.mapped("product_uom_qty")), [20.0, 50.0]
        )

    def test_full_delivery_validates(self):
        request = self._new_request()
        request.with_user(self.manager).action_approve()
        picking = request.picking_id
        picking.action_assign()
        for move in picking.move_ids:
            move.quantity = move.product_uom_qty
        picking.button_validate()
        self.assertEqual(picking.state, "done")
        self.assertEqual(request.picking_state, "done")

    # ------------------------------------------------------------------
    # Staff cannot cheat (same attempts as the XML-RPC script)
    # ------------------------------------------------------------------
    def test_staff_cannot_write_state(self):
        request = self._new_request()
        with self.assertRaises(AccessError):
            request.with_user(self.staff).write({"state": "approved"})

    def test_staff_cannot_approve(self):
        request = self._new_request()
        with self.assertRaises(AccessError):
            request.with_user(self.staff).action_approve()

    def test_fake_token_in_context_is_refused(self):
        request = self._new_request()
        with self.assertRaises(AccessError):
            request.with_user(self.staff).with_context(
                replenishment_approval_token="anything"
            ).write({"state": "approved"})

    def test_create_already_approved_is_refused(self):
        with self.assertRaises(AccessError):
            self.env["stock.replenishment.request"].with_user(self.staff).create({
                "location_id": self.src.id,
                "location_dest_id": self.dest.id,
                "state": "approved",
            })

    # ------------------------------------------------------------------
    # Approval checks and locks
    # ------------------------------------------------------------------
    def test_create_already_cancelled_is_refused(self):
        for vals in (
            {"cancelled_by_id": self.staff.id},
            {"cancelled_date": "2025-03-10 08:00:00"},
        ):
            with self.subTest(vals=vals), self.assertRaises(AccessError):
                self.env["stock.replenishment.request"].with_user(self.staff).create({
                    "location_id": self.src.id,
                    "location_dest_id": self.dest.id,
                    **vals,
                })

    def test_context_default_state_is_ignored(self):
        Request = self.env["stock.replenishment.request"].with_user(self.staff)
        request = Request.with_context(
            default_state="approved", default_location_id=self.src.id
        ).create({"location_dest_id": self.dest.id})
        self.assertEqual(request.state, "draft")
        # Ordinary defaults must keep working.
        self.assertEqual(request.location_id, self.src)

    def test_context_default_workflow_fields_are_ignored(self):
        approved = self._new_request()
        approved.with_user(self.manager).action_approve()
        Request = self.env["stock.replenishment.request"].with_user(self.staff)
        for field, value in (
            ("picking_id", approved.picking_id.id),
            ("approved_by_id", self.manager.id),
            ("approved_date", "2025-03-10 08:00:00"),
            ("cancelled_by_id", self.manager.id),
            ("cancelled_date", "2025-03-10 08:00:00"),
        ):
            with self.subTest(field=field):
                request = Request.with_context(**{f"default_{field}": value}).create({
                    "location_id": self.src.id,
                    "location_dest_id": self.dest.id,
                })
                self.assertFalse(request[field])
                self.assertEqual(request.state, "draft")

    def test_stored_default_state_is_ignored(self):
        self.env["ir.default"].set("stock.replenishment.request", "state", "approved")
        request = self.env["stock.replenishment.request"].with_user(self.staff).create({
            "location_id": self.src.id,
            "location_dest_id": self.dest.id,
        })
        self.assertEqual(request.state, "draft")

    def test_approve_twice_raises(self):
        request = self._new_request()
        request.with_user(self.manager).action_approve()
        with self.assertRaises(UserError):
            request.with_user(self.manager).action_approve()

    def test_approval_checks(self):
        no_lines = self.env["stock.replenishment.request"].with_user(self.staff).create({
            "location_id": self.src.id,
            "location_dest_id": self.dest.id,
        })
        zero_qty = self._new_request(lines=((None, 0),))
        same_location = self._new_request()
        same_location.location_dest_id = self.src
        for request in (no_lines, zero_qty, same_location):
            with self.subTest(request=request.name), self.assertRaises(UserError):
                request.with_user(self.manager).action_approve()

    def test_approved_request_is_locked(self):
        request = self._new_request()
        request.with_user(self.manager).action_approve()
        with self.assertRaises(UserError):
            request.with_user(self.manager).write({"location_dest_id": self.src.id})
        with self.assertRaises(UserError):
            request.line_ids[0].with_user(self.manager).write({"product_qty": 999})
        with self.assertRaises(UserError):
            request.line_ids[0].with_user(self.manager).unlink()

    # ------------------------------------------------------------------
    # Locked transfer
    # ------------------------------------------------------------------
    def test_partial_delivery_is_blocked(self):
        request = self._new_request()
        request.with_user(self.manager).action_approve()
        picking = request.picking_id
        picking.action_assign()
        picking.move_ids[0].quantity = 10
        with self.assertRaises(UserError):
            picking.button_validate()

    def test_transfer_cannot_be_cancelled_directly(self):
        request = self._new_request()
        request.with_user(self.manager).action_approve()
        with self.assertRaises(UserError):
            request.picking_id.with_user(self.manager).action_cancel()

    def test_cancel_request_cancels_transfer(self):
        request = self._new_request()
        request.with_user(self.manager).action_approve()
        request.with_user(self.manager).action_cancel()
        self.assertEqual(request.state, "cancel")
        self.assertEqual(request.picking_id.state, "cancel")

    # ------------------------------------------------------------------
    # Multi-company
    # ------------------------------------------------------------------
    def test_other_company_manager_cannot_approve(self):
        company_b = self.env["res.company"].create({"name": "Replenishment Request Test Company B"})
        manager_b = new_test_user(
            self.env, "repl_manager_b",
            groups="stock.group_stock_manager",
            company_id=company_b.id,
            company_ids=[(6, 0, [company_b.id])],
        )
        request = self._new_request()
        self.assertFalse(
            self.env["stock.replenishment.request"].with_user(manager_b)
            .search([("id", "=", request.id)])
        )
        with self.assertRaises(AccessError):
            request.with_user(manager_b).action_approve()
