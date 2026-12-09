# Part of Odock. Proprietary: see the LICENSE file for full copyright and licensing details.
"""The New instance wizard (odock.instance.create): offers only what the administrator allows, checks it
again on Create, then asks Odock for the environment.

Odock always creates from the server record's project/branch (a repository-backed environment),
with a dev stage and an expiry derived from the lifetime. Adapted from Sudoo.sh's wizard: the
Sudoo panel options (plain/repository, version, edition, demo data, modules) have no Odock
equivalent and are not offered here.
"""

import hashlib
import json
import re
from datetime import timedelta

from markupsafe import Markup, escape
from psycopg2 import IntegrityError

from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError

# Odock environment names: ^[a-z0-9][a-z0-9-]*$, at most 80 chars (EnvironmentCreate).
SLUG_RE = re.compile(r"[^a-z0-9]+")
MAX_NAME_LEN = 40


def slugify_name(value):
    """Odock-valid environment name from free text: lowercase slug, trimmed, at most 40 chars."""
    slug = SLUG_RE.sub("-", (value or "").lower()).strip("-")[:MAX_NAME_LEN].rstrip("-")
    return slug or "demo"


class OdockInstanceCreate(models.TransientModel):
    """Ask an Odock server for a new environment. The choices offered follow what the
    administrator allows on the server record (odock.server); action_create checks them again."""

    _name = "odock.instance.create"
    _description = "New Odock instance"

    server_id = fields.Many2one(
        "odock.server", string="Odock server", required=True, default=lambda self: self.env["odock.server"].search([], limit=1)
    )
    instance_name = fields.Char(
        string="Name", help="Environment name on Odock (lowercase, letters/digits/hyphens only)."
    )
    lifetime_days = fields.Integer(
        string="Lifetime (days)",
        help="0 keeps it until it is deleted by hand.",
        default=lambda self: self.env["odock.server"].search([], limit=1).default_lifetime_days,
    )
    preset_id = fields.Many2one(
        "odock.preset", string="Preset", domain="[('id', 'in', available_preset_ids)]", ondelete="cascade"
    )
    available_preset_ids = fields.Many2many("odock.preset", compute="_compute_presets")
    free_form = fields.Boolean(compute="_compute_presets")
    res_model = fields.Char()
    res_id = fields.Many2oneReference(model_field="res_model")

    policy_html = fields.Html(compute="_compute_policy", sanitize=False)

    # ------------------------------------------------------------------ presets

    @api.model
    def default_get(self, fields_list):
        """Start with the first preset offered for the record (or anywhere), and its values."""
        values = super().default_get(fields_list)
        if not values.get("lifetime_days"):
            server = self.env["odock.server"].browse(values.get("server_id")).exists()
            if server:
                values["lifetime_days"] = server.default_lifetime_days
        presets = self._presets_for(values.get("res_model"), values.get("res_id"))
        if presets and "preset_id" in fields_list and not values.get("preset_id"):
            values["preset_id"] = presets[0].id
            values.update(presets[0]._wizard_values())
            values["instance_name"] = values.get("instance_name") or presets[0].instance_name or False
        return values

    @api.model
    def _presets_for(self, res_model, res_id):
        """The presets offered for that record (odock.instance.mixin._odock_preset_domain), or those offered
        everywhere when there is no record; only presets of the user's companies (record rules)."""
        domain = [("app", "=", "any")]
        if res_model and res_id and res_model in self.env:
            record = self.env[res_model].browse(res_id).exists()
            if record and hasattr(record, "_odock_preset_domain"):
                domain = record._odock_preset_domain()
        return self.env["odock.preset"].search(domain)

    def _is_admin(self):
        """Whether the user is an Odock administrator (they fill in every field themselves)."""
        return self.env.user.has_group("odock_base.group_odock_manager")

    @api.depends("res_model", "res_id", "preset_id")
    def _compute_presets(self):
        """The presets offered, and whether the form shows every field (free_form): for administrators, when no
        preset is offered, or when the chosen preset lets users change it. Otherwise: pick a preset, click Create.
        """
        admin = self._is_admin()
        for wizard in self:
            presets = wizard._presets_for(wizard.res_model, wizard.res_id)
            wizard.available_preset_ids = presets
            wizard.free_form = admin or not presets or bool(wizard.preset_id.allow_changes)

    @api.onchange("preset_id")
    def _onchange_preset_id(self):
        """Fill the form with the chosen preset's values (the name only when none is set)."""
        if self.preset_id:
            for key, value in self.preset_id._wizard_values().items():
                self[key] = value
            self.instance_name = self.instance_name or self.preset_id.instance_name

    # ------------------------------------------------------------------ what is allowed

    @api.onchange()
    def _onchange_defaults(self):
        """On open (no field changed yet), start from the server's default lifetime."""
        if self.server_id and not self.lifetime_days:
            self.lifetime_days = self.server_id.default_lifetime_days

    @api.onchange("server_id")
    def _onchange_server_id(self):
        """Fit the lifetime to the chosen server's limits."""
        server = self.server_id
        if not server:
            return
        if not self.lifetime_days or (server.max_lifetime_days and self.lifetime_days > server.max_lifetime_days):
            self.lifetime_days = server.default_lifetime_days

    @api.depends("server_id")
    def _compute_policy(self):
        """The summary of the rules shown on the form."""
        for wizard in self:
            wizard.policy_html = wizard._policy_html() if wizard.server_id else False

    def _policy_html(self):
        """What the administrator allows, in a few lines for the form."""
        server = self.server_id
        lines = [
            _(
                "Lifetime: at most %s days.",
                server.max_lifetime_days,
            )
            if server.max_lifetime_days
            else _("Lifetime: no limit; 0 keeps the instance.")
        ]
        if server.max_instances_per_user:
            mine = self.env["odock.instance"].search_count(self._own_open_domain())
            lines.append(
                _(
                    "You have %(mine)s of the %(max)s instances one person may have.",
                    mine=mine,
                    max=server.max_instances_per_user,
                )
            )
        return Markup("<br/>").join(escape(line) for line in lines)

    def _own_open_domain(self):
        """The user's instances on this server that count toward the per-person limit (all but deleted ones)."""
        return [
            ("server_id", "=", self.server_id.id),
            ("user_id", "=", self.env.user.id),
            ("status", "not in", ("deleted",)),
        ]

    def _check_policy(self):
        """Refuse anything the administrator does not allow, whatever the form sent."""
        self.ensure_one()
        server = self.server_id
        if not self.env.user.has_group("odock_base.group_odock_user"):
            raise AccessError(_("You need the Odock User access to create instances."))
        if self.res_model:
            # an instance follows its record: only a record the user may read
            if self.res_model not in self.env or "odock_instance_ids" not in self.env[self.res_model]._fields:
                raise UserError(_("Instances cannot be made for this kind of record."))
            self.env[self.res_model].browse(self.res_id).check_access("read")
        presets = self._presets_for(self.res_model, self.res_id)
        if presets and not self._is_admin() and self.preset_id not in presets:
            raise UserError(_("Choose one of the presets your administrator prepared."))
        if self.lifetime_days < 0 or (
            server.max_lifetime_days and not 0 < self.lifetime_days <= server.max_lifetime_days
        ):
            raise UserError(
                _("The lifetime must be between 1 and %s days.", server.max_lifetime_days)
                if server.max_lifetime_days
                else _("The lifetime cannot be negative.")
            )
        if (
            server.max_instances_per_user
            and self.env["odock.instance"].search_count(self._own_open_domain()) >= server.max_instances_per_user
        ):
            raise UserError(
                _(
                    "You already have %s instances, the most one person may have. Delete one first.",
                    server.max_instances_per_user,
                )
            )

    # ------------------------------------------------------------------ creating

    def _apply_preset(self):
        """For users who may not change a preset: put the preset's values back, whatever the form sent."""
        self.ensure_one()
        if self.preset_id and not self._is_admin() and not self.preset_id.allow_changes:
            self.write(self.preset_id._wizard_values())

    def _odock_body(self):
        """The JSON body of POST /projects/<project>/environments (EnvironmentCreate)."""
        self.ensure_one()
        server = self.server_id
        body = {
            "branch_id": server.branch_id,
            "name": slugify_name(self.instance_name),
            "stage": "dev",
        }
        if self.lifetime_days:
            expires = fields.Datetime.now() + timedelta(days=self.lifetime_days)
            body["expires_at"] = expires.strftime("%Y-%m-%dT%H:%M:%SZ")
        if server.pause_after_idle_hours:
            body["pause_after_idle_hours"] = server.pause_after_idle_hours
        if server.backup_interval_hours:
            body["backup_interval_hours"] = server.backup_interval_hours
        return body

    def action_create(self):
        """Button: check the rules, ask Odock for the environment and open its record.

        The instance record is created with sudo() for the user who asked (users only read
        instances), linked to the record it was made for; the sync keeps it in step afterwards.
        The same creation sent twice (a double click) while the first is still creating opens
        the first record instead of creating a second environment. Raises AccessError or
        UserError when a rule is broken, and UserError when Odock refuses.
        """
        self.ensure_one()
        self._apply_preset()
        if not self.lifetime_days and self.server_id.max_lifetime_days:
            self.lifetime_days = self.server_id.default_lifetime_days
        body = self._odock_body()
        # the dedup hash ignores the exact expiry second: a double click resends the same intent
        hash_body = {key: value for key, value in body.items() if key != "expires_at"}
        hash_body["lifetime_days"] = self.lifetime_days
        hash_body["preset_id"] = self.preset_id.id or False
        hash_body["res_model"] = self.res_model or False
        hash_body["res_id"] = self.res_id or False
        request_hash = hashlib.sha256(
            json.dumps([self.server_id.id, hash_body], sort_keys=True, default=str).encode()
        ).hexdigest()
        same = (
            self.env["odock.instance"]
            .sudo()
            .search(
                [
                    ("user_id", "=", self.env.user.id),
                    ("request_hash", "=", request_hash),
                    ("status", "!=", "deleted"),
                    ("create_date", ">=", fields.Datetime.now() - timedelta(minutes=5)),
                ],
                limit=1,
            )
        )
        if same:
            return self._open(same)  # sent twice while the first one is being created: that one
        self._check_policy()
        environment = (
            self.server_id._call("POST", f"/projects/{self.server_id.project_id}/environments", body=body) or {}
        )
        env_id = str(environment.get("id") or False)
        instances = self.env["odock.instance"].sudo()
        instance = instances.search([("server_id", "=", self.server_id.id), ("env_id", "=", env_id)], limit=1)
        values = {
            "user_id": self.env.user.id,
            "status": "creating",
            "ready_wait": 0,
            "odoo_version": self.server_id.odoo_version or False,
            "lifetime_days": self.lifetime_days,
            "res_model": self.res_model or False,
            "res_id": self.res_id or False,
            "record_closed_at": False,
            "request_hash": request_hash,
        }
        try:
            with self.env.cr.savepoint():
                if instance:  # the sync listed it a moment ago
                    instance.write(values)
                else:
                    instance = instances.create(
                        dict(
                            values,
                            name=str(environment.get("name") or body["name"]),
                            env_id=env_id,
                            server_id=self.server_id.id,
                        )
                    )
        except IntegrityError:
            # the same creation, recorded by a request sent at the same moment: show that one
            action = self.env["ir.actions.act_window"]._for_xml_id("odock_base.action_odock_instance")
            action["domain"] = [("server_id", "=", self.server_id.id), ("env_id", "=", env_id)]
            return action
        if environment:
            instance._apply(environment)
        instance.message_post(
            body=_("Creation requested by %s. The link appears here when it is ready.", self.env.user.name)
        )
        return self._open(instance)

    @staticmethod
    def _open(instance):
        """The action that opens one instance's form."""
        return {
            "type": "ir.actions.act_window",
            "res_model": "odock.instance",
            "res_id": instance.id,
            "view_mode": "form",
            "target": "current",
        }
