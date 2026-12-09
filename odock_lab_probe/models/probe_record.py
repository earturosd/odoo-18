from odoo import models


class OdockLabProbeRecord(models.Model):
    _name = "odock.lab.probe.record"
    _description = "Odock lab probe record"

    name = models.Char(required=True)
    note = models.Text()
