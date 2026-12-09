from odoo import fields, models


class OdockLabProbeRecord(models.Model):
    _name = "odock.lab.probe.record"
    _description = "Odock lab probe record"

    name = fields.Char(required=True)
    note = fields.Text()
    # 0350: campos de negocio añadidos en 18.0.2.0.0 (backfill en la migración).
    amount = fields.Float(string="Amount", default=0.0)
    quantity = fields.Integer(string="Quantity", default=0)
