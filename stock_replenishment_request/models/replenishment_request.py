from odoo import Command, api, fields, models
from odoo.exceptions import AccessError, UserError

# Business fields that are frozen once a request leaves Draft (Approved or Cancelled).
LOCKED_FIELDS = {"company_id", "location_id", "location_dest_id", "line_ids", "approver_id"}

# Workflow fields that only action_approve() / action_cancel() may set.
WORKFLOW_FIELDS = {
    "state", "picking_id", "approved_by_id", "approved_date",
    "cancelled_by_id", "cancelled_date",
}

# Private, in-process token. A client can put anything JSON-serializable in the
# RPC context, but it can never send this exact Python object, so write() can
# tell a genuine approve/cancel apart from a crafted RPC call. The same token
# lets this module create/cancel the locked transfer (see stock_picking.py).
REPLENISHMENT_TOKEN = object()

MANAGER_GROUP = "stock.group_stock_manager"
APPROVAL_ACTIVITY = "stock_replenishment_request.mail_activity_replenishment_approval"


class StockReplenishmentRequest(models.Model):
    _name = "stock.replenishment.request"
    _description = "Stock Replenishment Request"
    _inherit = ["mail.thread", "mail.activity.mixin"]
    _order = "id desc"
    _check_company_auto = True

    name = fields.Char(
        string="Reference", required=True, readonly=True, copy=False, default="New"
    )
    company_id = fields.Many2one(
        "res.company",
        required=True,
        index=True,
        default=lambda self: self.env.company,
        tracking=True,
    )
    location_id = fields.Many2one(
        "stock.location",
        string="Source Location",
        required=True,
        check_company=True,
        domain="[('usage', '=', 'internal')]",
        tracking=True,
    )
    location_dest_id = fields.Many2one(
        "stock.location",
        string="Destination Location",
        required=True,
        check_company=True,
        domain="[('usage', '=', 'internal')]",
        tracking=True,
    )
    line_ids = fields.One2many(
        "stock.replenishment.request.line", "request_id", string="Products", copy=True
    )
    state = fields.Selection(
        [("draft", "Draft"), ("approved", "Approved"), ("cancel", "Cancelled")],
        default="draft",
        required=True,
        readonly=True,
        copy=False,
        index=True,
        tracking=True,
    )
    picking_id = fields.Many2one(
        "stock.picking", string="Internal Transfer", readonly=True, copy=False,
        check_company=True,
    )
    requested_by_id = fields.Many2one(
        "res.users", string="Requested By", readonly=True,
        default=lambda self: self.env.user,
    )
    approved_by_id = fields.Many2one(
        "res.users", string="Approved By", readonly=True, copy=False
    )
    approved_date = fields.Datetime(readonly=True, copy=False)
    cancelled_by_id = fields.Many2one(
        "res.users", string="Cancelled By", readonly=True, copy=False
    )
    cancelled_date = fields.Datetime(readonly=True, copy=False)
    approver_id = fields.Many2one(
        "res.users",
        string="Approver",
        domain=lambda self: self._domain_approver_id(),
        tracking=True,
        help="Inventory manager who gets a 'to approve' activity. Optional: "
             "any inventory manager of the company can approve.",
    )
    picking_state = fields.Selection(
        related="picking_id.state", string="Transfer Status"
    )

    def _domain_approver_id(self):
        group = self.env.ref(MANAGER_GROUP)
        return f"[('all_group_ids', 'in', {group.id}), ('company_ids', 'in', company_id)]"

    # ------------------------------------------------------------------
    # CRUD guards (backend enforcement, not just UI)
    # ------------------------------------------------------------------
    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get("state", "draft") != "draft" or any(
                vals.get(f) for f in (
                    "picking_id", "approved_by_id", "approved_date",
                    "cancelled_by_id", "cancelled_date",
                )
            ):
                raise AccessError(self.env._(
                    "A replenishment request must be created as a draft and "
                    "approved or cancelled with its buttons."
                ))
            if vals.get("name", "New") == "New":
                company = self.env["res.company"].browse(vals.get("company_id")) \
                    or self.env.company
                vals["name"] = self.env["ir.sequence"].with_company(company) \
                    .next_by_code("stock.replenishment.request") or "New"
            # Explicit values win over context (default_*) and stored defaults,
            # which would otherwise bypass the check above.
            vals.update(dict.fromkeys(WORKFLOW_FIELDS, False), state="draft")
        requests = super().create(vals_list)
        requests._schedule_approval_activity()
        return requests

    def write(self, vals):
        approving = self.env.context.get("replenishment_approval_token") is REPLENISHMENT_TOKEN
        if not approving:
            if WORKFLOW_FIELDS & set(vals):
                raise AccessError(self.env._(
                    "Status and transfer fields can only be changed with the "
                    "Approve or Cancel buttons."
                ))
            if LOCKED_FIELDS & set(vals) and any(r.state != "draft" for r in self):
                raise UserError(self.env._(
                    "Approved or cancelled replenishment requests cannot be modified."
                ))
        res = super().write(vals)
        if "approver_id" in vals:
            self._schedule_approval_activity()
        return res

    def unlink(self):
        # Keep anything linked to a transfer as history; only drafts and
        # requests cancelled before approval can be deleted.
        if any(r.state == "approved" or r.picking_id for r in self):
            raise UserError(self.env._(
                "Replenishment requests linked to a transfer cannot be deleted."
            ))
        return super().unlink()

    # ------------------------------------------------------------------
    # Approval / cancellation
    # ------------------------------------------------------------------
    def _check_manager_and_lock(self, action_label):
        """Backend guard shared by Approve and Cancel."""
        if not self.env.user.has_group(MANAGER_GROUP):
            raise AccessError(self.env._(
                "Only inventory managers can %s replenishment requests.", action_label
            ))
        # Record rules: raises if any record is outside the user's allowed companies.
        self.check_access("write")
        # Lock the rows so two simultaneous clicks cannot both act,
        # then re-read state from the database.
        self.env.cr.execute(
            "SELECT id FROM stock_replenishment_request WHERE id IN %s FOR UPDATE",
            [tuple(self.ids)],
        )
        self.invalidate_recordset(["state", "picking_id"])

    def action_approve(self):
        self._check_manager_and_lock(self.env._("approve"))
        for request in self:
            if request.state != "draft" or request.picking_id:
                raise UserError(self.env._(
                    "Request %s is already approved or cancelled.", request.name
                ))
            request._check_can_approve()
            picking = request._create_internal_transfer()
            request.with_context(replenishment_approval_token=REPLENISHMENT_TOKEN).write({
                "state": "approved",
                "picking_id": picking.id,
                "approved_by_id": self.env.user.id,
                "approved_date": fields.Datetime.now(),
            })
            request.activity_feedback(
                [APPROVAL_ACTIVITY], feedback=self.env._("Approved")
            )
            request.message_post(body=self.env._(
                "Approved. Internal transfer %s created.", picking.name
            ))
        return True

    def action_cancel(self):
        """Cancel a Draft or Approved request; also cancels its transfer."""
        self._check_manager_and_lock(self.env._("cancel"))
        for request in self:
            if request.state == "cancel":
                raise UserError(self.env._(
                    "Request %s is already cancelled.", request.name
                ))
            picking = request.picking_id
            if picking.state == "done":
                raise UserError(self.env._(
                    "Request %(name)s cannot be cancelled: transfer %(picking)s "
                    "is already done.", name=request.name, picking=picking.name,
                ))
            if picking and picking.state != "cancel":
                picking.with_context(
                    replenishment_approval_token=REPLENISHMENT_TOKEN
                ).action_cancel()
            request.with_context(replenishment_approval_token=REPLENISHMENT_TOKEN).write({
                "state": "cancel",
                "cancelled_by_id": self.env.user.id,
                "cancelled_date": fields.Datetime.now(),
            })
            request.activity_unlink([APPROVAL_ACTIVITY])
            request.message_post(body=self.env._(
                "Cancelled. Transfer %s was cancelled too.", picking.name
            ) if picking else self.env._("Cancelled."))
        return True

    def _schedule_approval_activity(self):
        """Give the chosen approver one 'to approve' activity (replacing any old one)."""
        for request in self.filtered(lambda r: r.state == "draft"):
            request.activity_unlink([APPROVAL_ACTIVITY])
            if request.approver_id:
                request.activity_schedule(
                    APPROVAL_ACTIVITY,
                    user_id=request.approver_id.id,
                    summary=self.env._("Approve %s", request.name),
                )

    def _check_can_approve(self):
        self.ensure_one()
        _ = self.env._
        if not self.line_ids:
            raise UserError(_("Add at least one product before approving."))
        if any(line.product_qty <= 0 for line in self.line_ids):
            raise UserError(_("All product quantities must be greater than zero."))
        if self.location_id == self.location_dest_id:
            raise UserError(_("Source and destination locations must be different."))
        for location in (self.location_id, self.location_dest_id):
            if location.usage != "internal":
                raise UserError(_(
                    "Location %s is not an internal location.", location.display_name
                ))
            if location.company_id != self.company_id:
                raise UserError(_(
                    "Location %(location)s does not belong to company %(company)s.",
                    location=location.display_name, company=self.company_id.name,
                ))
        foreign = self.line_ids.product_id.filtered(
            lambda p: p.company_id and p.company_id != self.company_id
        )
        if foreign:
            raise UserError(_(
                "These products belong to another company: %s",
                ", ".join(foreign.mapped("display_name")),
            ))

    def _get_internal_picking_type(self):
        self.ensure_one()
        picking_type = self.location_id.warehouse_id.int_type_id
        if not picking_type:
            picking_type = self.env["stock.picking.type"].with_context(
                active_test=False
            ).search([
                ("code", "=", "internal"),
                ("company_id", "=", self.company_id.id),
            ], limit=1)
        if not picking_type:
            raise UserError(self.env._(
                "No internal transfer operation type found for company %s.",
                self.company_id.name,
            ))
        return picking_type

    def _create_internal_transfer(self):
        self.ensure_one()
        Picking = self.env["stock.picking"].with_context(
            replenishment_approval_token=REPLENISHMENT_TOKEN
        )
        picking = Picking.create({
            "picking_type_id": self._get_internal_picking_type().id,
            "location_id": self.location_id.id,
            "location_dest_id": self.location_dest_id.id,
            "company_id": self.company_id.id,
            "origin": self.name,
            "move_type": "one",  # deliver everything at once
            "replenishment_locked": True,
            "replenishment_request_id": self.id,
            "move_ids": [
                Command.create(line._prepare_move_vals()) for line in self.line_ids
            ],
        })
        # Mark as "Ready/Waiting" but never validate: stock does not move yet.
        picking.action_confirm()
        return picking

    def action_view_picking(self):
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "res_model": "stock.picking",
            "res_id": self.picking_id.id,
            "view_mode": "form",
        }