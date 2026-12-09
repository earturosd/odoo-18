# Part of Odock. Proprietary: see the LICENSE file for full copyright and licensing details.
"""Odock control planes (odock.server): address, scoped API token and the project new
environments are created in.

A server record holds the control-plane address, an Odock API token (org-bound, with the
minimum scopes the module needs) and the target project/branch. Models call Odock only
through OdockServer._call. Adapted from Sudoo.sh's sudoo.server: Odock tokens replace the
Sudoo panel token+secret, and the project/branch replace the panel's version catalogue.
"""

import ipaddress
from urllib.parse import urlsplit

from odoo import _, api, fields, models
from odoo.exceptions import UserError, ValidationError

from ..services.odock_client import OdockClient, OdockError

LOCAL_HOSTS = ("localhost", "127.0.0.1", "::1")


def _is_private_or_local(hostname):
    """True for loopback and RFC1918/link-local hosts (the lab/VPN case for http)."""
    if hostname in LOCAL_HOSTS:
        return True
    try:
        return ipaddress.ip_address(hostname).is_private or ipaddress.ip_address(hostname).is_loopback
    except ValueError:
        return False


class OdockServer(models.Model):
    """An Odock control plane this company uses, and what its Odoo users may create there.

    The API token is readable by Odock administrators only; the module reads it with sudo()
    to authenticate and never shows it to anyone else."""

    _name = "odock.server"
    _description = "Odock server"
    _order = "sequence, name"

    name = fields.Char(required=True)
    sequence = fields.Integer(default=10)
    active = fields.Boolean(default=True)
    url = fields.Char(
        string="Odock address",
        required=True,
        help="Base address of the Odock control plane, for example https://panel.example.com "
        "(the module adds /api/v1).",
    )
    token = fields.Char(
        string="API token",
        groups="odock_base.group_odock_manager",
        copy=False,
        help="Odock API token (org-bound, scoped, revocable) created in the Odock dashboard "
        "for this module. Minimum scopes: write (covers read).",
    )
    project_id = fields.Char(
        string="Odock project id",
        required=True,
        help="UUID of the Odock project in which demos/environments are created.",
    )
    branch_id = fields.Char(
        string="Odock branch id",
        required=True,
        help="UUID of the project branch new environments are built from.",
    )
    odoo_version = fields.Char(
        string="Odoo version (label)",
        help="Display label copied onto instances, for example 18.0. Set it to the project's "
        "Odoo version.",
    )
    company_id = fields.Many2one("res.company", default=lambda self: self.env.company)
    instance_ids = fields.One2many("odock.instance", "server_id")
    instance_count = fields.Integer(compute="_compute_instance_count")

    # what the administrator allows Odoo users to create on this server
    default_lifetime_days = fields.Integer(string="Default lifetime (days)", default=14)
    max_lifetime_days = fields.Integer(
        string="Longest lifetime (days)",
        default=90,
        help="0: no limit, and instances may be kept until deleted by hand.",
    )
    max_instances_per_user = fields.Integer(
        string="Instances per person",
        default=0,
        help="How many instances one Odoo user may have at a time; 0: no limit.",
    )
    pause_after_idle_hours = fields.Integer(
        string="Pause after idle (hours)",
        default=0,
        help="Passed to Odock at creation: pause the environment after this many hours "
        "without activity (0: never pause). Waking works from Odock / the instance Start button.",
    )
    backup_interval_hours = fields.Integer(
        string="Scheduled backups (hours)",
        default=0,
        help="Passed to Odock at creation: automatic backup interval (0: no scheduled backups).",
    )

    @api.depends("instance_ids")
    def _compute_instance_count(self):
        """How many instance records each server has, for the smart button."""
        for server in self:
            server.instance_count = len(server.instance_ids)

    @api.constrains("url")
    def _check_url(self):
        """Refuse a public http:// address, so tokens never travel in clear text over the
        internet. https is always fine; http only on loopback/private networks (lab/VPN).
        Raises ValidationError.
        """
        for server in self:
            parts = urlsplit(server.url or "")
            if not parts.hostname or parts.scheme not in ("https", "http"):
                raise ValidationError(_("The Odock address must start with https:// or http://."))
            if parts.scheme == "http" and not _is_private_or_local(parts.hostname):
                raise ValidationError(
                    _(
                        "A public http:// Odock address is refused: the API token would travel "
                        "in clear text. Use https:// (http:// is allowed on private networks)."
                    )
                )

    @api.constrains(
        "default_lifetime_days",
        "max_lifetime_days",
        "max_instances_per_user",
        "pause_after_idle_hours",
        "backup_interval_hours",
    )
    def _check_limits(self):
        """Refuse negative limits, and a default lifetime outside 1..longest lifetime. Raises ValidationError."""
        for server in self:
            limits = (
                server.default_lifetime_days,
                server.max_lifetime_days,
                server.max_instances_per_user,
                server.pause_after_idle_hours,
                server.backup_interval_hours,
            )
            if min(limits) < 0:
                raise ValidationError(_("Lifetimes and limits cannot be negative."))
            if server.max_lifetime_days and not 0 < server.default_lifetime_days <= server.max_lifetime_days:
                raise ValidationError(_("The default lifetime must be between 1 day and the longest lifetime."))

    # ------------------------------------------------------------------ connection

    def _client(self):
        """A client for this Odock control plane, authenticated with the scoped API token."""
        self.ensure_one()
        server = self.sudo()
        return OdockClient(server.url, server.token)

    def _call(self, method, path, **kwargs):
        """Send one request to this Odock server and return the decoded answer (None for 204).
        Raises UserError, in the user's language, for any OdockError.
        """
        try:
            return self._client().request(method, path, **kwargs)
        except OdockError as error:
            raise UserError(self._panel_message(error)) from error

    def _panel_message(self, error):
        """An OdockError in the user's language (the server's own detail stays as it wrote it)."""
        messages = {
            "bad_name": _("This is not a valid Odock environment id."),
            "incomplete": _("The Odock address and API token are both needed."),
            "unreachable": _("The Odock server at %(host)s could not be reached (%(reason)s)."),
            "too_large": _("The Odock server at %(host)s sent an answer that is too large."),
            "redirect": _("The Odock server at %(host)s answered with a redirect. Check the server address."),
            "refused": _("Odock refused this: %(detail)s"),
        }
        template = messages.get(error.kind)
        return template % error.values if template else str(error)

    def action_test_connection(self):
        """Button: list the project's environments on Odock and show the connection result."""
        self.ensure_one()
        environments = self._call("GET", f"/projects/{self.project_id}/environments") or []
        total = len(environments) if isinstance(environments, list) else 0
        return {
            "type": "ir.actions.client",
            "tag": "display_notification",
            "params": {
                "title": _("Connected"),
                "message": _("Odock project reachable: %s environment(s) found.", total),
                "type": "success",
            },
        }

    def action_sync(self):
        """Button: sync the instance list from Odock now."""
        self.env["odock.instance"]._sync_servers(self)
        return True

    def action_view_instances(self):
        """Smart button: the instance list, filtered to this server."""
        self.ensure_one()
        action = self.env["ir.actions.act_window"]._for_xml_id("odock_base.action_odock_instance")
        action["domain"] = [("server_id", "=", self.id)]
        return action
