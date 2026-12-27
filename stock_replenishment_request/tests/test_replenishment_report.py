from datetime import date

from odoo.tests import TransactionCase, new_test_user, tagged

from odoo.addons.stock_replenishment_request.models.replenishment_request import (
    REPLENISHMENT_TOKEN,
)


@tagged("post_install", "-at_install")
class TestReplenishmentReport(TransactionCase):
    """Counts and pending lines of the Replenishment Summary report."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.env.company
        warehouse = cls.env["stock.warehouse"].search(
            [("company_id", "=", cls.company.id)], limit=1
        )
        warehouse.int_type_id.active = True
        cls.src = warehouse.lot_stock_id
        cls.dest = cls.env["stock.location"].create({
            "name": "Store B",
            "usage": "internal",
            "location_id": warehouse.view_location_id.id,
            "company_id": cls.company.id,
        })
        cls.rice = cls.env["product.product"].create(
            {"name": "Rice", "type": "consu", "is_storable": True}
        )
        cls.milk = cls.env["product.product"].create(
            {"name": "Milk", "type": "consu", "is_storable": True}
        )
        Quant = cls.env["stock.quant"]
        Quant._update_available_quantity(cls.rice, cls.src, 500)
        Quant._update_available_quantity(cls.milk, cls.src, 500)

        cls.staff = new_test_user(cls.env, "rpt_staff", groups="stock.group_stock_user")
        # UTC+6: lets the tests check that days are cut in the user's timezone.
        cls.manager = new_test_user(
            cls.env, "rpt_manager", groups="stock.group_stock_manager", tz="Asia/Dhaka"
        )

        # Report period: March 2025 (Asia/Dhaka).
        cls.pending_approval = cls._request(created="2025-03-10 08:00:00")
        cls.pending_transfer = cls._request(approved="2025-03-10 08:00:00")
        cls.done = cls._request(approved="2025-03-15 08:00:00")
        picking = cls.done.picking_id
        picking.action_assign()
        for move in picking.move_ids:
            move.quantity = move.product_uom_qty
        picking.button_validate()
        cls.cancelled = cls._request()
        cls.cancelled.with_user(cls.manager).action_cancel()
        cls._set_dates(cls.cancelled, cancelled_date="2025-03-20 08:00:00")

        # Outside the period: 20:00 UTC on 31 March is already 1 April in Dhaka.
        cls.late_approved = cls._request(approved="2025-03-31 20:00:00")
        cls.old_draft = cls._request(created="2025-02-27 08:00:00")

    @classmethod
    def _request(cls, created=None, approved=None):
        request = cls.env["stock.replenishment.request"].with_user(cls.staff).create({
            "location_id": cls.src.id,
            "location_dest_id": cls.dest.id,
            "line_ids": [
                (0, 0, {"product_id": cls.rice.id, "product_qty": 20}),
                (0, 0, {"product_id": cls.milk.id, "product_qty": 50}),
            ],
        })
        if approved:
            request.with_user(cls.manager).action_approve()
            cls._set_dates(request, approved_date=approved)
        if created:
            cls.env.cr.execute(
                "UPDATE stock_replenishment_request SET create_date = %s WHERE id = %s",
                [created, request.id],
            )
            request.invalidate_recordset(["create_date"])
        return request

    @classmethod
    def _set_dates(cls, request, **dates):
        request.with_context(replenishment_approval_token=REPLENISHMENT_TOKEN).write(dates)

    def _report(self, user=None, **vals):
        wizard = self.env["stock.replenishment.report.wizard"].with_user(
            user or self.manager
        ).create({
            "period": "custom",
            "date_from": date(2025, 3, 1),
            "date_to": date(2025, 3, 31),
            "company_id": self.company.id,
            **vals,
        })
        return wizard._get_report_data()

    def test_counts_for_custom_period(self):
        # Every request gets today's create_date except the two moved by SQL,
        # so only the drafts dated in March count as pending approval.
        data = self._report()
        self.assertEqual(data["counts"], {
            "approved": 2,          # pending_transfer + done; late_approved is April
            "pending_approval": 1,  # old_draft is February
            "pending_transfer": 1,
            "done": 1,
            "cancelled": 1,
        })
        self.assertEqual(data["lines"], [])

    def test_pending_products_only(self):
        data = self._report(include_products=True)
        rows = {(r["request"], r["product"]): r for r in data["lines"]}
        self.assertEqual(set(rows), {
            (self.pending_approval.name, "Rice"),
            (self.pending_approval.name, "Milk"),
            (self.pending_transfer.name, "Rice"),
            (self.pending_transfer.name, "Milk"),
        })
        row = rows[(self.pending_transfer.name, "Milk")]
        self.assertEqual(row["status"], "Pending transfer")
        self.assertEqual(row["quantity"], 50)
        self.assertEqual(row["transfer"], self.pending_transfer.picking_id.name)
        self.assertTrue(row["transfer_status"])
        self.assertEqual(
            rows[(self.pending_approval.name, "Rice")]["status"], "Pending approval"
        )

    def test_request_outside_period_not_counted(self):
        data = self._report(date_from=date(2025, 4, 1), date_to=date(2025, 4, 30))
        self.assertEqual(data["counts"]["approved"], 1)  # late_approved only
        self.assertEqual(data["counts"]["pending_approval"], 0)

    def test_preset_periods_fill_dates_on_create(self):
        # The form does not send the dates when they are readonly.
        for period in ("today", "month", "year"):
            with self.subTest(period=period):
                wizard = self.env["stock.replenishment.report.wizard"].with_user(
                    self.manager
                ).create({"period": period})
                self.assertTrue(wizard.date_from)
                self.assertTrue(wizard.date_to)

    def test_report_template_renders(self):
        wizard = self.env["stock.replenishment.report.wizard"].with_user(self.manager).create({
            "period": "custom",
            "date_from": date(2025, 3, 1),
            "date_to": date(2025, 3, 31),
            "include_products": True,
        })
        html, _ = self.env["ir.actions.report"].with_user(self.manager)._render_qweb_html(
            "stock_replenishment_request.action_report_replenishment_summary", wizard.ids
        )
        self.assertIn(self.pending_transfer.name, html.decode())

    def test_other_company_user_sees_nothing(self):
        company_b = self.env["res.company"].create({"name": "Replenishment Report Test Company B"})
        manager_b = new_test_user(
            self.env, "rpt_manager_b",
            groups="stock.group_stock_manager",
            company_id=company_b.id,
            company_ids=[(6, 0, [company_b.id])],
        )
        for company in (self.company, company_b):
            with self.subTest(company=company.name):
                data = self._report(user=manager_b, company_id=company.id,
                                    include_products=True)
                self.assertFalse(any(data["counts"].values()))
                self.assertEqual(data["lines"], [])
