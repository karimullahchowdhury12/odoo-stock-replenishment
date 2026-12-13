from odoo import api, fields, models
from odoo.exceptions import UserError


class StockReplenishmentRequestLine(models.Model):
    _name = "stock.replenishment.request.line"
    _description = "Stock Replenishment Request Line"
    _check_company_auto = True

    request_id = fields.Many2one(
        "stock.replenishment.request", required=True, ondelete="cascade", index=True
    )
    company_id = fields.Many2one(
        related="request_id.company_id", store=True, index=True
    )
    state = fields.Selection(related="request_id.state")
    product_id = fields.Many2one(
        "product.product",
        required=True,
        check_company=True,
        domain="[('type', '=', 'consu')]",
    )
    product_qty = fields.Float(
        string="Quantity", required=True, default=1.0, digits="Product Unit"
    )
    product_uom_id = fields.Many2one(related="product_id.uom_id", string="Unit")
    qty_on_hand_source = fields.Float(
        string="On Hand (Source)",
        compute="_compute_qty_on_hand_source",
        digits="Product Unit",
        help="Informational only: current on-hand quantity in the source location "
             "(including its sub-locations). Approval is not blocked by it.",
    )

    @api.depends("product_id", "request_id.location_id", "request_id.company_id")
    def _compute_qty_on_hand_source(self):
        for line in self:
            location = line.request_id.location_id
            if not (line.product_id and location):
                line.qty_on_hand_source = 0.0
                continue
            line.qty_on_hand_source = line.product_id.with_company(
                line.request_id.company_id
            ).with_context(location=location.id).qty_available

    # Lines of an approved or cancelled request are frozen, whatever path the write comes from
    # (form, import, RPC on the line model directly).
    def _check_request_editable(self, requests):
        if any(r.state != "draft" for r in requests):
            raise UserError(self.env._(
                "Product lines of an approved or cancelled request cannot be modified."
            ))

    @api.model_create_multi
    def create(self, vals_list):
        request_ids = [v.get("request_id") for v in vals_list if v.get("request_id")]
        self._check_request_editable(
            self.env["stock.replenishment.request"].browse(request_ids)
        )
        return super().create(vals_list)

    def write(self, vals):
        self._check_request_editable(self.request_id)
        if vals.get("request_id"):
            self._check_request_editable(
                self.env["stock.replenishment.request"].browse(vals["request_id"])
            )
        return super().write(vals)

    def unlink(self):
        self._check_request_editable(self.request_id)
        return super().unlink()

    def _prepare_move_vals(self):
        self.ensure_one()
        request = self.request_id
        vals = {
            "product_id": self.product_id.id,
            "product_uom_qty": self.product_qty,
            "location_id": request.location_id.id,
            "location_dest_id": request.location_dest_id.id,
            "company_id": request.company_id.id,
        }
        # Older versions require a move description; set it only if the field exists.
        if "name" in self.env["stock.move"]._fields:
            vals["name"] = self.product_id.display_name
        return vals