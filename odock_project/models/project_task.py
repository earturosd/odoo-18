# Part of Odock. Proprietary: see the LICENSE file for full copyright and licensing details.
"""Project tasks get Odock instances through odock.instance.mixin; presets can be kept to projects."""

from odoo import fields, models

CLOSED_STATES = ("1_done", "1_canceled")


class ProjectTask(models.Model):
    """Tasks can have test instances of the task's branch."""

    _name = "project.task"
    _inherit = ["project.task", "odock.instance.mixin"]

    def _odock_instance_defaults(self):
        """Named after the task (task-<id>)."""
        self.ensure_one()
        return {"instance_name": f"task-{self.id}"}

    def _odock_is_closed(self):
        """Done or cancelled."""
        self.ensure_one()
        return self.state in CLOSED_STATES

    def _odock_team_domain(self, user):
        """The tasks of the projects `user` manages."""
        return [("project_id.user_id", "=", user.id)]

    def _odock_team_leads(self):
        """The task's project manager."""
        self.ensure_one()
        return self.project_id.user_id

    def _odock_preset_domain(self):
        """Presets for Project (or everywhere), for any project or for this task's project."""
        self.ensure_one()
        return [
            *super()._odock_preset_domain(),
            "|",
            ("project_ids", "=", False),
            ("project_ids", "in", self.project_id.ids),
        ]


class OdockPreset(models.Model):
    """Presets can be offered in Project, to some projects only."""

    _inherit = "odock.preset"

    app = fields.Selection(selection_add=[("project.task", "Project")], ondelete={"project.task": "set default"})
    project_ids = fields.Many2many(
        "project.project", string="Projects", help="Empty: every project. Only used for presets offered in Project."
    )
