from odoo import fields, models


class OdockLabProbeMove(models.Model):
    """Movimiento de inventario de laboratorio (0350): enlaza catálogo y cantidades."""

    _name = "odock.lab.probe.move"
    _description = "Odock lab probe stock move (lab)"
    _order = "date desc, id desc"

    name = fields.Char(required=True)
    product_id = fields.Many2one(
        "product.template", string="Product", required=True, ondelete="cascade"
    )
    quantity = fields.Integer(string="Quantity", required=True)
    kind = fields.Selection(
        [("in", "Entrante"), ("out", "Saliente")], string="Kind", required=True, default="in"
    )
    date = fields.Datetime(string="Date", default=fields.Datetime.now)
