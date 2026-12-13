from odoo import api, fields, models
from odoo.exceptions import UserError

from .replenishment_request import REPLENISHMENT_TOKEN


def _has_token(records):
    return records.env.context.get("replenishment_approval_token") is REPLENISHMENT_TOKEN


def _changes_protected(records, vals, protected):
    """True if `vals` would really change a protected field on any record.

    Odoo sometimes re-writes a field with its current value; that is not an edit,
    so it is not blocked.
    """
    for fname in protected & set(vals):
        field = records._fields[fname]
        new = vals[fname]
        for rec in records:
            old = rec[fname]
            if field.type == "many2one":
                if old.id != (new.id if isinstance(new, models.BaseModel) else (new or False)):
                    return True
            elif field.type == "float":
                if abs((old or 0.0) - (new or 0.0)) > 1e-9:
                    return True
            elif old != new:
                return True
    return False


class StockPicking(models.Model):
    _inherit = "stock.picking"

    replenishment_locked = fields.Boolean(
        string="Locked by Replenishment",
        readonly=True,
        copy=False,
        help="Set on transfers created from an approved replenishment request. "
             "Products, demand and locations cannot be changed, the transfer can only "
             "be delivered in full, and it can only be cancelled from the request.",
    )
    replenishment_request_id = fields.Many2one(
        "stock.replenishment.request", readonly=True, copy=False, index="btree_not_null",
    )

    # Header fields that define *what* was approved.
    _REPLENISHMENT_PROTECTED = {
        "replenishment_locked", "replenishment_request_id", "location_id",
        "location_dest_id", "picking_type_id", "company_id", "move_type", "is_locked",
    }

    def write(self, vals):
        locked = self.filtered("replenishment_locked")
        if locked and not _has_token(self) and _changes_protected(
            locked, vals, self._REPLENISHMENT_PROTECTED
        ):
            raise UserError(self.env._(
                "Transfer %s was created from a replenishment request: its "
                "locations and settings cannot be changed.", locked[0].name,
            ))
        return super().write(vals)

    def unlink(self):
        if self.filtered("replenishment_locked") and not _has_token(self):
            raise UserError(self.env._(
                "Transfers created from a replenishment request cannot be deleted."
            ))
        return super().unlink()

    def action_cancel(self):
        locked = self.filtered("replenishment_locked")
        if locked and not _has_token(self):
            raise UserError(self.env._(
                "Transfer %(picking)s was created from replenishment request "
                "%(request)s. Cancel the request instead (managers only).",
                picking=locked[0].name, request=locked[0].replenishment_request_id.name,
            ))
        return super().action_cancel()

    # ------------------------------------------------------------------
    # No partial or extra delivery
    # ------------------------------------------------------------------
    def _check_replenishment_full_delivery(self):
        for picking in self.filtered("replenishment_locked"):
            for move in picking.move_ids.filtered(lambda m: m.state != "cancel"):
                if move.product_uom.compare(move.quantity, move.product_uom_qty) != 0:
                    raise UserError(self.env._(
                        "Partial or extra delivery is not allowed for transfer "
                        "%(picking)s (replenishment request %(request)s).\n"
                        "%(product)s: demand %(demand)s, quantity %(qty)s.\n"
                        "Deliver the full quantity, or ask a manager to cancel the request.",
                        picking=picking.name,
                        request=picking.replenishment_request_id.name,
                        product=move.product_id.display_name,
                        demand=move.product_uom_qty, qty=move.quantity,
                    ))

    def _pre_action_done_hook(self):
        # Fail early, before Odoo offers the backorder wizard.
        self._check_replenishment_full_delivery()
        return super()._pre_action_done_hook()

    def _action_done(self):
        # Final guard for any path that reaches _action_done directly.
        self._check_replenishment_full_delivery()
        return super()._action_done()

    def action_view_replenishment_request(self):
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "res_model": "stock.replenishment.request",
            "res_id": self.replenishment_request_id.id,
            "view_mode": "form",
        }


class StockMove(models.Model):
    _inherit = "stock.move"

    _REPLENISHMENT_PROTECTED = {
        "product_id", "product_uom_qty", "product_uom", "location_id",
        "location_dest_id", "picking_id", "company_id",
    }

    @api.model_create_multi
    def create(self, vals_list):
        if not _has_token(self):
            picking_ids = {v["picking_id"] for v in vals_list if v.get("picking_id")}
            if self.env["stock.picking"].browse(picking_ids).filtered("replenishment_locked"):
                raise UserError(self.env._(
                    "You cannot add products to a transfer created from a "
                    "replenishment request."
                ))
        return super().create(vals_list)

    def write(self, vals):
        locked = self.filtered("picking_id.replenishment_locked")
        if locked and not _has_token(self) and _changes_protected(
            locked, vals, self._REPLENISHMENT_PROTECTED
        ):
            raise UserError(self.env._(
                "Products, demand and locations of transfer %s cannot be changed: "
                "it was created from a replenishment request.",
                locked[0].picking_id.name,
            ))
        return super().write(vals)

    def unlink(self):
        if self.filtered("picking_id.replenishment_locked") and not _has_token(self):
            raise UserError(self.env._(
                "You cannot remove products from a transfer created from a "
                "replenishment request."
            ))
        return super().unlink()