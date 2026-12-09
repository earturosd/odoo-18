# Part of Odock. Proprietary: see the LICENSE file for full copyright and licensing details.
"""odock.instance.mixin: what any model inherits to get a New instance button and an Instances smart button."""

from odoo import _, fields, models


class OdockInstanceMixin(models.AbstractModel):
    """Give any model Odock instances: inherit this mixin, then add the buttons to its form.

        class HelpdeskTicket(models.Model):
            _name = "helpdesk.ticket"
            _inherit = ["helpdesk.ticket", "odock.instance.mixin"]

            def _odock_instance_defaults(self):
                return {"instance_name": f"ticket-{self.id}"}

    Form buttons: `action_odock_create_instance` (opens the create wizard for this record) and a
    smart button on `action_odock_view_instances` showing `odock_instance_count`.

    Who sees an instance follows the record: a Odock user sees the instances of the records they may read;
    a Odock team lead also those of `_odock_team_domain`. Override the hooks below to fit your model.
    """

    _name = "odock.instance.mixin"
    _description = "Records that can have Odock instances"

    odock_instance_ids = fields.One2many(
        "odock.instance", compute="_compute_odock_instances", string="Odock instances"
    )
    odock_instance_count = fields.Integer(compute="_compute_odock_instances", string="Instances")

    def _compute_odock_instances(self):
        """The instances made for each record, found by res_model/res_id in one search for the whole batch."""
        found = self.env["odock.instance"].search([("res_model", "=", self._name), ("res_id", "in", self.ids)])
        for record in self:
            mine = found.filtered(lambda instance, record_id=record.id: instance.res_id == record_id)
            record.odock_instance_ids = mine
            record.odock_instance_count = len(mine)

    # ------------------------------------------------------------------ hooks to override

    def _odock_instance_defaults(self):
        """Values the create wizard starts with for this record (instance_name, lifetime_days). Override it."""
        self.ensure_one()
        return {}

    def _odock_on_instance_ready(self, instance):
        """Called once when an instance made for this record is ready. By default the link is posted
        in the record's chatter when it has one. Override it to e-mail a customer, move a stage..."""
        self.ensure_one()
        if hasattr(self, "message_post"):
            self.message_post(
                body=_("The Odock instance %(name)s is ready: %(url)s", name=instance.name, url=instance.url or "-")
            )

    def _odock_is_closed(self):
        """Whether the record is finished (won, lost, done, closed...): the lifecycle cron then notes the
        close date and tells the record when its demo expires. False by default; override it."""
        self.ensure_one()
        return False

    def _odock_team_domain(self, user):
        """A domain on this model: the records of the teams `user` leads, whose instances a Odock team lead
        sees. None (the default) when the model has no teams."""
        return None

    def _odock_team_leads(self):
        """The users who lead this record's team (they approve requests for more time). None by default."""
        self.ensure_one()
        return self.env["res.users"]

    def _odock_customer(self):
        """The customer the demo link is sent to: the record's partner_id when it has one."""
        self.ensure_one()
        partner = self["partner_id"] if "partner_id" in self._fields else None
        return partner or self.env["res.partner"]

    def _odock_preset_domain(self):
        """A domain on odock.preset: the presets offered for this record (everywhere, or in this model's app)."""
        self.ensure_one()
        return [("app", "in", ("any", self._name))]

    # ------------------------------------------------------------------ buttons

    def action_odock_create_instance(self):
        """Button: open the New instance wizard for this record.

        The wizard starts with _odock_instance_defaults() and remembers the record, so the instance is linked
        to it and the record is told when it is ready.
        """
        self.ensure_one()
        context = {f"default_{key}": value for key, value in self._odock_instance_defaults().items()}
        context.update(default_res_model=self._name, default_res_id=self.id)
        return {
            "type": "ir.actions.act_window",
            "name": _("New instance"),
            "res_model": "odock.instance.create",
            "view_mode": "form",
            "target": "new",
            "context": context,
        }

    def action_odock_view_instances(self):
        """Smart button: the instance list, filtered to this record's instances."""
        self.ensure_one()
        action = self.env["ir.actions.act_window"]._for_xml_id("odock_base.action_odock_instance")
        action["domain"] = [("res_model", "=", self._name), ("res_id", "=", self.id)]
        action["context"] = {"create": False}
        return action
