from odoo import fields, models


class OdockLabProbeRecord(models.Model):
    _name = "odock.lab.probe.record"
    _description = "Odock lab probe record"

    name = fields.Char(required=True)
    note = fields.Text()
