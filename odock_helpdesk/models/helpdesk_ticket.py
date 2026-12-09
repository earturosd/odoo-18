# Part of Odock. Proprietary: see the LICENSE file for full copyright and licensing details.
"""Helpdesk tickets get Odock instances through odock.instance.mixin; presets can be kept to helpdesk teams.

A helpdesk team has members but no leader: a Odock team lead who is a member of a helpdesk team sees that
team's instances.
"""

from odoo import fields, models


class HelpdeskTicket(models.Model):
    """Tickets can have test instances, to reproduce a problem or check a fix."""

    _name = "helpdesk.ticket"
    _inherit = ["helpdesk.ticket", "odock.instance.mixin"]

    def _odock_instance_defaults(self):
        """Named after the ticket (ticket-<id>)."""
        self.ensure_one()
        return {"instance_name": f"ticket-{self.id}"}

    def _odock_is_closed(self):
        """In a closing (folded) stage."""
        self.ensure_one()
        return bool(self.stage_id.fold)

    def _odock_team_domain(self, user):
        """The tickets of the helpdesk teams `user` is a member of."""
        return [("team_id.member_ids", "in", user.ids)]

    def _odock_team_leads(self):
        """The members of the ticket's team (only Odock team leads among them approve)."""
        self.ensure_one()
        return self.team_id.member_ids

    def _odock_preset_domain(self):
        """Presets for Helpdesk (or everywhere), for any team or for this ticket's team."""
        self.ensure_one()
        return [
            *super()._odock_preset_domain(),
            "|",
            ("helpdesk_team_ids", "=", False),
            ("helpdesk_team_ids", "in", self.team_id.ids),
        ]


class OdockPreset(models.Model):
    """Presets can be offered in Helpdesk, to some teams only."""

    _inherit = "odock.preset"

    app = fields.Selection(selection_add=[("helpdesk.ticket", "Helpdesk")], ondelete={"helpdesk.ticket": "set default"})
    helpdesk_team_ids = fields.Many2many(
        "helpdesk.team", string="Helpdesk teams", help="Empty: every team. Only used for presets offered in Helpdesk."
    )
