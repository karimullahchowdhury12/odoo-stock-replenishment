from datetime import datetime, time, timedelta

import pytz

from odoo import api, fields, models
from odoo.exceptions import ValidationError
from odoo.tools import date_utils


class StockReplenishmentReportWizard(models.TransientModel):
    _name = "stock.replenishment.report.wizard"
    _description = "Replenishment Summary Report Wizard"

    period = fields.Selection(
        [
            ("today", "Today"),
            ("month", "This Month"),
            ("year", "This Year"),
            ("custom", "Custom"),
        ],
        required=True,
        default="month",
    )
    # precompute: the form does not send readonly dates, and both columns are
    # NOT NULL, so they must be computed before the INSERT.
    date_from = fields.Date(
        compute="_compute_dates", store=True, precompute=True,
        readonly=False, required=True,
    )
    date_to = fields.Date(
        compute="_compute_dates", store=True, precompute=True,
        readonly=False, required=True,
    )
    include_products = fields.Boolean(string="Show pending products")
    company_id = fields.Many2one(
        "res.company",
        required=True,
        default=lambda self: self.env.company,
        domain=lambda self: [("id", "in", self.env.companies.ids)],
    )

    @api.depends("period")
    def _compute_dates(self):
        today = fields.Date.context_today(self)
        for wizard in self:
            if wizard.period == "today":
                wizard.date_from = wizard.date_to = today
            elif wizard.period in ("month", "year"):
                wizard.date_from = date_utils.start_of(today, wizard.period)
                wizard.date_to = date_utils.end_of(today, wizard.period)
            # Custom: keep whatever dates the user typed.

    @api.constrains("date_from", "date_to")
    def _check_dates(self):
        for wizard in self:
            if wizard.date_from > wizard.date_to:
                raise ValidationError(self.env._(
                    "The start date must be on or before the end date."
                ))

    def action_print_pdf(self):
        return self.env.ref(
            "stock_replenishment_request.action_report_replenishment_summary"
        ).report_action(self)

    # ------------------------------------------------------------------
    # Report data
    # ------------------------------------------------------------------
    def _get_utc_bounds(self):
        """Period as naive UTC datetimes [start, end), local days of the user."""
        self.ensure_one()
        tz = pytz.timezone(self.env.context.get("tz") or self.env.user.tz or "UTC")

        def to_utc(day):
            local = tz.localize(datetime.combine(day, time.min))
            return local.astimezone(pytz.UTC).replace(tzinfo=None)

        # date_to is inclusive: stop at midnight of the following day.
        return to_utc(self.date_from), to_utc(self.date_to + timedelta(days=1))

    def _search_requests(self, date_field, extra_domain=()):
        start, end = self._get_utc_bounds()
        return self.env["stock.replenishment.request"].search([
            ("company_id", "=", self.company_id.id),
            (date_field, ">=", start),
            (date_field, "<", end),
            *extra_domain,
        ])

    def _get_product_rows(self, pending_approval, pending_transfer):
        _ = self.env._
        picking_states = dict(
            self.env["stock.picking"]._fields["state"]._description_selection(self.env)
        )
        rows = []
        for requests, status in (
            (pending_approval, _("Pending approval")),
            (pending_transfer, _("Pending transfer")),
        ):
            for request in requests:
                for line in request.line_ids:
                    rows.append({
                        "request": request.name,
                        "status": status,
                        "product": line.product_id.display_name,
                        "quantity": line.product_qty,
                        "uom": line.product_uom_id.name,
                        "locations": "%s -> %s" % (
                            request.location_id.display_name,
                            request.location_dest_id.display_name,
                        ),
                        "transfer": request.picking_id.name or "",
                        "transfer_status": picking_states.get(request.picking_id.state, ""),
                    })
        return rows

    def _get_report_data(self):
        self.ensure_one()
        approved = self._search_requests("approved_date")
        pending_approval = self._search_requests("create_date", [("state", "=", "draft")])
        still_approved = approved.filtered(lambda r: r.state == "approved")
        pending_transfer = still_approved.filtered(
            lambda r: r.picking_id.state not in ("done", "cancel")
        )
        done = still_approved.filtered(lambda r: r.picking_id.state == "done")
        cancelled = self._search_requests("cancelled_date")
        return {
            "company": self.company_id,
            "date_from": self.date_from,
            "date_to": self.date_to,
            "counts": {
                "approved": len(approved),
                "pending_approval": len(pending_approval),
                "pending_transfer": len(pending_transfer),
                "done": len(done),
                "cancelled": len(cancelled),
            },
            "include_products": self.include_products,
            "lines": self._get_product_rows(pending_approval, pending_transfer)
            if self.include_products else [],
        }
