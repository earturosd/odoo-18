# Part of Odock. Proprietary: see the LICENSE file for full copyright and licensing details.
"""Instances on a Odock panel (odock.instance), and the scheduled sync that keeps them in step.

Users only read these records. Every change goes through the panel first; the module then writes what the
panel answered (see OdockInstance._write_as_module).
"""

import logging
from datetime import datetime, timezone

from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError

from ..services.odock_client import INSTANCE_NAME_RE, OdockError, environment_path

_logger = logging.getLogger(__name__)

STATUSES = [
    ("creating", "Creating"),
    ("starting", "Starting"),
    ("online", "Online"),
    ("paused", "Paused"),
    ("stopped", "Stopped"),
    ("error", "Error"),
    ("unknown", "Unknown"),
    ("deleted", "Deleted"),
]
# Odock EnvironmentStatus -> module status (see control-plane models.EnvironmentStatus).
ODOCK_STATUS_MAP = {
    "pending": "creating",
    "deploying": "starting",
    "running": "online",
    "paused": "paused",
    "stopped": "stopped",
    "error": "error",
    "restoring": "starting",
}
# Odock Stage -> module stage (Stage.DEV/STAGING/PRODUCTION in the control plane).
ODOCK_STAGE_MAP = {"dev": "development", "staging": "staging", "production": "production"}
STAGES = [("production", "Production"), ("staging", "Staging"), ("development", "Development")]
READY = ("online", "paused")  # a creation has finished once the instance reaches one of these
READY_LINK_SYNCS = 1  # syncs a ready instance waits for its link before it is announced without one


def _user_ids(operator, value):
    """The user ids a search on a visibility field asks about ("=" or "in" one or more ids), or None."""
    if operator in ("=", "in"):
        values = [value] if isinstance(value, (int, str)) or not hasattr(value, "__iter__") else list(value)
        return [int(v) for v in values if v]
    return None


def _or(domains):
    """The union of list domains (Odoo's prefix notation); a domain that matches nothing when there are none."""
    domains = [domain for domain in domains if domain]
    if not domains:
        return [("id", "=", 0)]
    return ["|"] * (len(domains) - 1) + [term for domain in domains for term in domain]


def _utc(text):
    """An ISO time from the panel ("2026-11-16T09:30:00Z") as the naive UTC datetime Odoo stores."""
    if not text:
        return False
    return datetime.fromisoformat(text.replace("Z", "+00:00")).astimezone(timezone.utc).replace(tzinfo=None)


class OdockInstance(models.Model):
    """An Odoo instance on a Odock panel, kept in step with the panel by a scheduled action."""

    _name = "odock.instance"
    _description = "Odock instance"
    _inherit = ["mail.thread"]
    _order = "create_date desc, id desc"
    _mail_post_access = "read"  # users only read instances; the module writes them (see _write_as_module)

    name = fields.Char(required=True, readonly=True, tracking=True)
    env_id = fields.Char(
        string="Odock environment id",
        readonly=True,
        copy=False,
        index=True,
        help="UUID of the environment on the Odock control plane.",
    )
    server_id = fields.Many2one("odock.server", required=True, readonly=True, ondelete="cascade")
    company_id = fields.Many2one(related="server_id.company_id", store=True)
    status = fields.Selection(STATUSES, default="creating", readonly=True, tracking=True)
    url = fields.Char(string="Link", readonly=True)
    odoo_version = fields.Char(readonly=True)
    stage = fields.Selection(
        STAGES,
        readonly=True,
        help="Set on the panel. Production instances are never paused, deleted or given more time from Odoo.",
    )
    expires_at = fields.Datetime(
        readonly=True, help="When Odock stops and destroys this demo (its expiry, set at creation)."
    )
    expired_at = fields.Datetime(
        readonly=True,
        help="Set once the instance is stopped after its expiry; Odock keeps a backup taken at expiry.",
    )
    ready_wait = fields.Integer(readonly=True, copy=False)  # syncs since the creation ended without the "ready" notice
    status_note = fields.Char(compute="_compute_status_note")
    lifetime_days = fields.Integer(
        readonly=True, help="Deleted automatically this many days after its creation " "(a backup is kept); 0 keeps it."
    )
    odock_created_at = fields.Datetime(string="Created on Odock", readonly=True)
    user_id = fields.Many2one("res.users", string="Requested by", readonly=True, default=lambda self: self.env.user)
    # the record the instance was made for (a ticket, an opportunity, a task...), see odock.instance.mixin
    res_model = fields.Char(readonly=True, index=True)
    res_id = fields.Many2oneReference(model_field="res_model", readonly=True, index=True)
    record_closed_at = fields.Datetime(
        readonly=True, copy=False, help="When the linked record was found won, lost, done or closed."
    )
    request_hash = fields.Char(readonly=True, copy=False, index=True)  # what was asked for, to spot a double click
    # who may read the instance: used by the record rules (security/), never shown
    visible_to_user = fields.Integer(compute="_compute_visibility", search="_search_visible_to_user")
    visible_to_team_lead = fields.Integer(compute="_compute_visibility", search="_search_visible_to_team_lead")

    # Odoo 18 (the Sudoo original targeted 20.0's models.Constraint)
    _sql_constraints = [
        ("odock_instance_env_unique", "unique(server_id, env_id)", "An Odock environment is unique per server.")
    ]

    def _creation_message(self):
        """The line Odoo logs when a record is created. Its own wording ("<model> created") does not read right in
        Arabic, so this one is a whole sentence the Arabic file translates."""
        self.ensure_one()
        return _("Odock instance created")

    @api.depends("status", "expired_at")
    def _compute_status_note(self):
        """One sentence under the status for the states that need explaining: paused (wakes with Start, or
        from Odock), waking up, and stopped at the end of its lifetime."""
        for instance in self:
            note = False
            if instance.status == "paused":
                note = _("Paused by Odock to save resources. Press Start to wake it up.")
            elif instance.status == "starting":
                note = _("Waking up. This takes a minute; the status updates by itself.")
            elif instance.expired_at and instance.status != "deleted":
                note = _(
                    "Stopped at the end of its lifetime. Odock kept a backup taken at expiry; "
                    "restore it from the Odock dashboard if needed."
                )
            instance.status_note = note

    def _refuse_production(self):
        """Raise UserError for a production instance: deleting production is done in Odock, never from Odoo."""
        for instance in self:
            if instance.stage == "production":
                raise UserError(
                    _(
                        "%s is a production instance. Delete it from Odock, not from here.",
                        instance.name,
                    )
                )

    # ------------------------------------------------------------------ who sees what

    @api.depends_context("uid")
    def _compute_visibility(self):
        """The current user's id when the user may see the instance under that rule, else 0: the same answer as
        the search methods below, for access checks made on records already loaded."""
        uid = self.env.uid
        user = self.env["res.users"].sudo().browse(uid)
        user_env = self.env(su=False)
        for instance in self:
            record = instance._linked_record()
            readable = False
            if record is not None:
                try:
                    readable = bool(
                        record.with_env(user_env).with_context(active_test=False).search_count([("id", "=", record.id)])
                    )
                except AccessError:
                    readable = False
            team_domain = record._odock_team_domain(user) if record is not None else None
            led = team_domain is not None and bool(record.search_count([("id", "=", record.id), *team_domain]))
            instance.visible_to_user = uid if (instance.user_id.id == uid or readable) else 0
            instance.visible_to_team_lead = uid if led else 0

    def _linked_ids(self):
        """{model name: [record ids]} of every instance linked to a record of a model that inherits the mixin."""
        groups = self.sudo()._read_group(
            [("res_model", "!=", False), ("res_id", "!=", False)], ["res_model"], ["res_id:array_agg"]
        )
        return {
            model: [rid for rid in ids if rid]
            for model, ids in groups
            if model in self.env and "odock_instance_ids" in self.env[model]._fields
        }

    def _search_visible_to_user(self, operator, value):
        """Record rule of Odock / User: the instances the user created, and those linked to a record (an
        opportunity, a task, a ticket...) the user may read under that record's own access rules."""
        users = _user_ids(operator, value)
        if users is None or len(users) != 1:
            raise UserError(_("Unsupported search on instance visibility."))
        env = self.env(user=users[0], su=False)
        domains = [[("user_id", "=", users[0])]]
        for model, ids in self._linked_ids().items():
            try:
                readable = env[model].with_context(active_test=False).search([("id", "in", ids)]).ids
            except AccessError:
                continue  # the user has no access to that kind of record at all
            if readable:
                domains.append(["&", ("res_model", "=", model), ("res_id", "in", readable)])
        return _or(domains)

    def _search_visible_to_team_lead(self, operator, value):
        """Record rule of Odock / Team lead: the instances linked to records of the teams the user leads, as
        each app defines them (odock.instance.mixin._odock_team_domain)."""
        users = _user_ids(operator, value)
        if users is None or len(users) != 1:
            raise UserError(_("Unsupported search on instance visibility."))
        user = self.env["res.users"].sudo().browse(users[0])
        domains = []
        for model, ids in self._linked_ids().items():
            records = self.env[model].sudo().with_context(active_test=False)
            team_domain = records._odock_team_domain(user)
            if team_domain is None:
                continue
            led = records.search([("id", "in", ids), *team_domain]).ids
            if led:
                domains.append(["&", ("res_model", "=", model), ("res_id", "in", led)])
        return _or(domains)

    def _linked_record(self):
        """The record (opportunity, task, ticket...) this instance was made for, read as superuser, or None."""
        self.ensure_one()
        if not (self.res_model and self.res_id) or self.res_model not in self.env:
            return None
        record = self.env[self.res_model].sudo().with_context(active_test=False).browse(self.res_id).exists()
        return record if record and "odock_instance_ids" in record._fields else None

    # ------------------------------------------------------------------ panel calls

    def _path(self):
        """The instance's API path (/environments/<uuid>).

        Raises UserError, in the user's language, when the stored id is not a valid Odock UUID.
        """
        self.ensure_one()
        try:
            return environment_path(self.env_id)
        except OdockError as error:
            raise UserError(self.server_id._panel_message(error)) from error

    def _write_as_module(self, values):
        """Users may only read instances (security/ir.access.csv): what changes, the module writes, after the
        checks in the action that asked for it."""
        return self.sudo().write(values)

    def _chatter_lang(self):
        """The language the chatter lines about this instance are written in: the requester's language, else the
        company's; never the language of the cron or of the session that happened to run the refresh."""
        self.ensure_one()
        if self.user_id.lang:
            return self.user_id.lang
        return self.company_id.partner_id.lang or None

    def _for_chatter(self):
        """This instance in its chatter language (see _chatter_lang): what it then writes and posts reads right."""
        self.ensure_one()
        lang = self._chatter_lang()
        return self.with_context(lang=lang) if lang else self

    def _chatter_text(self, message, *args, **kwargs):
        """`message` translated into the chatter language: _() reads this recordset's own language in this frame."""
        self = self._for_chatter()
        return _(message, *args, **kwargs)

    def _run(self, action, title):
        """Ask Odock to run an action (wake, backup) on each instance and post who asked in the chatter.

        Odock has no panel job queue: wake answers 202 and the environment comes up in the
        background; the next sync shows the result. Raises AccessError without read access and
        UserError when Odock refuses (its own detail). Returns True.
        """
        self.check_access("read")
        for instance in self:
            chatter = instance._for_chatter()
            chatter.server_id._call("POST", f"{chatter._path()}/{action}", body={})
            if action == "wake":
                chatter._write_as_module({"status": "starting"})
            chatter.message_post(
                body=chatter._chatter_text(
                    "%(title)s requested by %(user)s.", title=chatter._chatter_text(title), user=self.env.user.name
                )
            )
        return True

    def action_open(self):
        """Open the instance's link in a new tab. Raises UserError when there is no http(s) link yet."""
        self.ensure_one()
        if not (self.url or "").startswith(("https://", "http://")):
            raise UserError(_("This instance has no link yet."))
        return {"type": "ir.actions.act_url", "url": self.url, "target": "new"}

    def action_start(self):
        """Button: wake the instance on Odock (see _run). Odock wakes paused environments and
        redeploys the latest succeeded build; a running environment refuses with Odock's detail."""
        return self._run("wake", "Start")

    def action_backup(self):
        """Button (team leads and administrators): take a backup of the instance on Odock (see _run)."""
        self._check_team_lead()
        return self._run("backup", "Back up")

    def _check_manager(self):
        """Raise AccessError unless the user is a Odock administrator."""
        if not self.env.su and not self.env.user.has_group("odock_base.group_odock_manager"):
            raise AccessError(_("Only Odock administrators can do this."))

    def _check_team_lead(self):
        """Raise AccessError unless the user is a Odock team lead or administrator."""
        if not self.env.su and not self.env.user.has_group("odock_base.group_odock_team_lead"):
            raise AccessError(_("Only Odock team leads and administrators can do this."))

    def action_send_link(self):
        """Button: open the linked record's e-mail composer with the instance's link for its customer.

        The text comes from the e-mail template "Odock: demo link" (editable by administrators); it holds the
        instance's name and link only, never a password. Raises UserError when there is no linked record or link.
        """
        self.ensure_one()
        self.check_access("read")
        record = self._linked_record()
        if record is None or not hasattr(record, "message_post"):
            raise UserError(_("This instance is not linked to a record with a chatter."))
        if not (self.url or "").startswith(("https://", "http://")):
            raise UserError(_("This instance has no link yet."))
        record = record.with_env(self.env).sudo(False)
        record.check_access("read")
        template = self.env.ref("odock_base.mail_template_demo_link").sudo()
        subject = template._render_field("subject", self.ids)[self.id]
        body = template._render_field("body_html", self.ids)[self.id]
        customer = record._odock_customer()
        return {
            "type": "ir.actions.act_window",
            "res_model": "mail.compose.message",
            "view_mode": "form",
            "views": [(False, "form")],
            "target": "new",
            "context": {
                "default_model": record._name,
                "default_res_ids": record.ids,
                "default_composition_mode": "comment",
                "default_subject": subject,
                "default_body": body,
                "default_partner_ids": customer.ids,
                "mark_so_as_sent": False,
            },
        }

    def action_delete(self):
        """Button: ask Odock to destroy each instance (administrators only).

        Odock destroys the runtime and keeps the latest backup on the agent; the environment row
        stays stopped there, and the next sync reflects it here. Raises AccessError for
        non-administrators and UserError when Odock refuses.
        """
        self._check_manager()
        self._refuse_production()
        for instance in self:
            instance.server_id._call("DELETE", instance._path())
            instance._write_as_module({"status": "stopped"})
            chatter = instance._for_chatter()
            chatter.message_post(
                body=chatter._chatter_text("Deletion requested by %s.", self.env.user.name)
            )
        return True

    def action_open_record(self):
        """Open the record (ticket, opportunity, task...) this instance was made for."""
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "res_model": self.res_model,
            "res_id": self.res_id,
            "view_mode": "form",
            "target": "current",
        }

    # ------------------------------------------------------------------ keeping in step with the panel

    def _apply(self, data):
        """Copy what Odock says about the environment (EnvironmentOut) onto the record."""
        self.ensure_one()
        self = self._for_chatter()  # the lines this writes (tracking, the ready notice) use the chatter language
        status = ODOCK_STATUS_MAP.get(str(data.get("status") or ""), "unknown")
        domain = str(data.get("domain") or "")
        created = _utc(data.get("created_at"))
        expires = _utc(data.get("expires_at"))
        lifetime_days = 0
        if created and expires:
            lifetime_days = max(0, round((expires - created).total_seconds() / 86400))
        values = {
            "status": status,
            "url": f"https://{domain}" if domain else False,
            "odoo_version": self.server_id.odoo_version or False,
            "lifetime_days": lifetime_days,
            "stage": ODOCK_STAGE_MAP.get(str(data.get("stage") or ""), False),
            "expires_at": expires,
            "expired_at": expires if status == "stopped" and expires else False,
            "odock_created_at": created,
        }
        was_creating, waited = self.status == "creating", self.ready_wait
        self._write_as_module({key: value for key, value in values.items() if self[key] != value})
        if self.status == "creating" or not (was_creating or waited):
            return
        if self.status in READY:
            if self.url or waited >= READY_LINK_SYNCS:
                self._write_as_module({"ready_wait": 0})
                self._notify_ready()
            else:  # ready, but Odock has no domain for it yet: told at the next sync, with the link by then
                self._write_as_module({"ready_wait": waited + 1})
        elif self.status == "deleted":
            self._write_as_module({"ready_wait": 0})
        elif not waited:  # left "creating" for starting: told when it is ready
            self._write_as_module({"ready_wait": 1})

    def _notify_ready(self):
        """Tell the record the instance was made for (odock.instance.mixin) that it is ready."""
        self.ensure_one()
        self = self._for_chatter()  # the ready line uses the chatter language, not the sync runner's
        self.message_post(body=_("Ready: %s", self.url or self.name))
        if self.res_model and self.res_id and self.res_model in self.env:
            record = self.env[self.res_model].browse(self.res_id).exists()
            if record and hasattr(record, "_odock_on_instance_ready"):
                record._odock_on_instance_ready(self)

    @api.model
    def _sync_servers(self, servers):
        """Bring the instance records of `servers` in step with what each Odock project lists.

        Creates records for environments made outside Odoo, updates known ones (see _apply) and
        marks the ones Odock no longer lists as deleted. Entries without a valid UUID or name
        are skipped. Raises UserError when a server cannot be read.
        """
        for server in servers:
            listed = self._list_all(server)
            known = {
                instance.env_id: instance
                for instance in self.with_context(active_test=False).search(
                    [("server_id", "=", server.id), ("env_id", "!=", False)]
                )
            }
            # instances made outside Odoo have no requester: their creation line uses the company's language
            lang = server.company_id.partner_id.lang if server.company_id else None
            creator = self.sudo().with_context(lang=lang) if lang else self.sudo()
            for data in listed:
                if not isinstance(data, dict) or not INSTANCE_NAME_RE.match(str(data.get("name") or "")):
                    continue  # never store what is not an environment of the project
                env_id = str(data.get("id") or "")
                instance = known.pop(env_id, None) or creator.create(
                    {"name": data["name"], "env_id": env_id, "server_id": server.id, "user_id": False, "status": "unknown"}
                )
                instance._apply(data)
            for gone in known.values():
                if gone.status != "deleted":
                    chatter = gone._for_chatter()
                    chatter._write_as_module({"status": "deleted", "url": False})
                    chatter.message_post(body=chatter._chatter_text("This instance was deleted on Odock."))

    @api.model
    def _list_all(self, server):
        """Every environment Odock lists for the server's project (one answer, bare list)."""
        data = server._call("GET", f"/projects/{server.project_id}/environments")
        return data if isinstance(data, list) else []

    @api.model
    def _cron_sync(self):
        """Scheduled action (data/ir_cron.xml): sync every panel. A panel that fails is logged and skipped, so one
        unreachable panel does not stop the others.
        """
        for server in self.env["odock.server"].search([]):
            try:
                self._sync_servers(server)
            except (OdockError, UserError) as error:
                _logger.warning("Odock: could not read the instances of %s: %s", server.name, error)

    # ------------------------------------------------------------------ the linked record's life

    @api.model
    def _cron_record_lifecycle(self):
        """Scheduled action (data/ir_cron.xml): note when linked records close.

        When the linked record is won, lost, done or closed (odock.instance.mixin._odock_is_closed),
        the date is kept and the record's chatter is told once that the demo will expire on its
        set date (Odock stops and destroys it then, keeping a backup). Odock has no manual pause
        endpoint — pausing is by idle time (`pause_after_idle_hours` at creation) — so this cron
        never calls Odock. A record opened again clears the date.
        """
        now = fields.Datetime.now()
        instances = self.sudo().search([("res_model", "!=", False), ("status", "not in", ("deleted", "creating"))])
        for instance in instances:
            record = instance._linked_record()
            if record is None or instance.stage == "production":  # production is never touched from Odoo
                continue
            if not record._odock_is_closed():
                if instance.record_closed_at:
                    instance._write_as_module({"record_closed_at": False})
                continue
            if not instance.record_closed_at:
                instance._write_as_module({"record_closed_at": now})
                if hasattr(record, "message_post"):
                    lang = instance._chatter_lang()
                    ended = lang and record.with_context(lang=lang) or record
                    if instance.expires_at:
                        message = instance._chatter_text(
                            "This record is closed. The instance %(name)s expires on %(date)s "
                            "(Odock keeps a backup taken then).",
                            name=instance.name,
                            date=instance.expires_at,
                        )
                    else:
                        message = instance._chatter_text(
                            "This record is closed. The instance %s has no expiry date; "
                            "delete it from Odock or here when it is no longer needed.",
                            instance.name,
                        )
                    ended.message_post(body=message)

