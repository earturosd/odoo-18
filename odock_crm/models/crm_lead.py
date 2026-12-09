# Part of Odock. Proprietary: see the LICENSE file for full copyright and licensing details.
"""CRM opportunities get Odock instances through odock.instance.mixin; presets can be kept to sales teams."""

from odoo import fields, models


class CrmLead(models.Model):
    """Opportunities can have demo instances."""

    _name = "crm.lead"
    _inherit = ["crm.lead", "odock.instance.mixin"]

    def _odock_instance_defaults(self):
        """A plain Odoo demo with demo data, named after the customer (or the opportunity)."""
        self.ensure_one()
        return {"instance_name": f"demo-{self.partner_id.name or self.name}"[:60]}

    def _odock_is_closed(self):
        """Won (a won stage) or lost (archived): the demo is no longer needed."""
        self.ensure_one()
        return bool(self.stage_id.is_won or not self.active)

    def _odock_team_domain(self, user):
        """The opportunities of the sales teams `user` leads."""
        return [("team_id.user_id", "=", user.id)]

    def _odock_team_leads(self):
        """The leader of the opportunity's sales team."""
        self.ensure_one()
        return self.team_id.user_id

    def _odock_preset_domain(self):
        """Presets for CRM (or everywhere), for any sales team or for this opportunity's team."""
        self.ensure_one()
        return [
            *super()._odock_preset_domain(),
            "|",
            ("crm_team_ids", "=", False),
            ("crm_team_ids", "in", self.team_id.ids),
        ]


class OdockPreset(models.Model):
    """Presets can be offered in CRM, to some sales teams only."""

    _inherit = "odock.preset"

    app = fields.Selection(selection_add=[("crm.lead", "CRM")], ondelete={"crm.lead": "set default"})
    crm_team_ids = fields.Many2many(
        "crm.team", string="Sales teams", help="Empty: every sales team. Only used for presets offered in CRM."
    )
