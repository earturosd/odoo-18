# Part of Odock. Proprietary: see the LICENSE file for full copyright and licensing details.
"""Presets (odock.preset): instances an administrator prepares, so a salesperson picks one and clicks Create.

A preset holds the server and the lifetime. Odock always creates from the server's project and
branch, so unlike the Sudoo.sh presets there is no version/edition/repository catalogue here
(adapted from sudoo.preset).
"""

from odoo import _, api, fields, models
from odoo.exceptions import ValidationError


class OdockPreset(models.Model):
    """A ready-made New instance: what is created, where it is offered, and whether users may change it."""

    _name = "odock.preset"
    _description = "Odock instance preset"
    _order = "sequence, name"

    name = fields.Char(required=True, translate=True, help="What users see, for example Sales demo")
    sequence = fields.Integer(default=10)
    active = fields.Boolean(default=True)
    server_id = fields.Many2one("odock.server", string="Odock server", required=True, ondelete="cascade")
    company_id = fields.Many2one(related="server_id.company_id", store=True)
    app = fields.Selection(
        [("any", "Everywhere")],
        string="Offered in",
        required=True,
        default="any",
        help="Where the preset is offered. The CRM, Project and Helpdesk apps add their own choice.",
    )
    instance_name = fields.Char(
        string="Name", help="Used when the record does not give one. Empty: a name is derived from the record."
    )
    lifetime_days = fields.Integer(string="Lifetime (days)", default=14, help="0 keeps it until it is deleted by hand.")
    allow_changes = fields.Boolean(
        string="Users may change it",
        help="Off: users only pick the preset and click Create. On: they may also change the name and lifetime.",
    )

    @api.constrains("lifetime_days")
    def _check_values(self):
        """Refuse a negative lifetime. Raises ValidationError."""
        for preset in self:
            if preset.lifetime_days < 0:
                raise ValidationError(_("The lifetime cannot be negative."))

    def _wizard_values(self):
        """The New instance wizard's values for this preset (odock.instance.create fields)."""
        self.ensure_one()
        return {
            "server_id": self.server_id.id,
            "lifetime_days": self.lifetime_days,
        }
