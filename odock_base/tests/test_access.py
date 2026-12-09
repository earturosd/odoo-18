# Part of Odock. Proprietary: see the LICENSE file for full copyright and licensing details.
"""Who may do what: the create wizard's rules and presets, the per-person limit, who sees which instance,
the actions of each role, a creation sent twice, read-only instances and hidden secrets.

Odock is replaced by fake_odock, so no network is used. Adapted from Sudoo.sh's test_access.
"""

import uuid
from unittest.mock import patch

from odoo import fields
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests import Form, TransactionCase, new_test_user, tagged

from ..services.odock_client import OdockClient

PROJECT_ID = "11111111-1111-4111-8111-111111111111"
BRANCH_ID = "22222222-2222-4222-8222-222222222222"


def fake_odock(method, path, params=None, body=None, idempotency_key=None, with_meta=False):
    """What Odock answers, without a network. Creating an environment answers the EnvironmentOut."""
    data = {}
    if method == "POST" and path.startswith("/projects/") and path.endswith("/environments"):
        fake_odock.sent = body
        env_id = str(uuid.uuid5(uuid.NAMESPACE_URL, "odock-test/" + (body or {}).get("name", "?")))
        data = {
            "id": env_id,
            "name": (body or {}).get("name", "demo"),
            "status": "running",
            "stage": "dev",
            "domain": f"{(body or {}).get('name', 'demo')}.dev.example.com",
            "created_at": "2026-12-09T10:00:00Z",
            "expires_at": (body or {}).get("expires_at"),
        }
    elif method == "POST" and (path.endswith("/wake") or path.endswith("/backup")):
        fake_odock.sent = {"action_path": path}
        data = {}
    elif method == "DELETE":
        data = {}
    elif method == "GET" and path.startswith("/projects/"):
        data = []
    return (data, {}) if with_meta else data


def faked():
    """The Odock client patched with fake_odock."""
    return patch.object(OdockClient, "request", side_effect=lambda self, *a, **k: fake_odock(*a, **k), autospec=True)


@tagged("post_install", "-at_install")
class TestAccess(TransactionCase):
    """One server with a 30-day maximum lifetime and one instance per person."""

    @classmethod
    def setUpClass(cls):
        """Create the server, a Odock user and a user without Odock access."""
        super().setUpClass()
        cls.env["res.lang"]._activate_lang("en_US")  # messages are checked in English, in any database
        cls.env = cls.env(context=dict(cls.env.context, lang="en_US"))
        cls.server = cls.env["odock.server"].create(
            {
                "name": "Panel",
                "url": "https://panel.example.com",
                "token": "t",
                "project_id": PROJECT_ID,
                "branch_id": BRANCH_ID,
                "odoo_version": "18.0",
                "max_lifetime_days": 30,
                "default_lifetime_days": 7,
                "max_instances_per_user": 1,
            }
        )
        cls.user = new_test_user(cls.env, login="seller", groups="odock_base.group_odock_user", lang="en_US")
        cls.outsider = new_test_user(cls.env, login="outsider", groups="base.group_user", lang="en_US")
        cls.other = new_test_user(cls.env, login="seller2", groups="odock_base.group_odock_user", lang="en_US")
        cls.lead = new_test_user(cls.env, login="lead", groups="odock_base.group_odock_team_lead", lang="en_US")
        cls.admin = new_test_user(cls.env, login="odock_admin", groups="odock_base.group_odock_manager", lang="en_US")

    def wizard(self, user=None, **values):
        """A New instance form for `user` (the Odock user by default)."""
        env = self.env(user=user or self.user, context=dict(self.env.context, lang="en_US"))
        form = Form(env["odock.instance.create"])
        for key, value in values.items():
            setattr(form, key, value)
        return form

    def run_create(self, wizard):
        """Click Create on `wizard`, with Odock faked."""
        with faked():
            return wizard.with_context(lang="en_US").action_create()

    def test_form_fits_lifetime_to_server(self):
        """The form starts with the server's default lifetime, says the limit, and creates for the user."""
        form = self.wizard()
        self.assertEqual(form.lifetime_days, 7)
        self.assertIn("at most 30 days", form.policy_html)
        wizard = form.save()
        self.run_create(wizard)
        self.assertEqual(fake_odock.sent["name"], "demo")
        self.assertEqual(fake_odock.sent["stage"], "dev")
        self.assertEqual(fake_odock.sent["branch_id"], BRANCH_ID)
        instance = self.env["odock.instance"].search([("user_id", "=", self.user.id)])
        self.assertEqual(instance.user_id, self.user)
        self.assertEqual(instance.status, "online")
        self.assertTrue(instance.env_id)

    def test_refuses_lifetimes_the_server_does_not_allow(self):
        """Create refuses lifetimes outside 1..max even when the form is bypassed (0 only when unlimited)."""
        wizard = self.wizard().save()
        for days in (-1, 31):
            with self.subTest(days=days):
                wizard.lifetime_days = days
                with self.assertRaisesRegex(UserError, "between 1 and 30"):
                    self.run_create(wizard)
        wizard.lifetime_days = 7

    def test_one_instance_per_person(self):
        """A second, different instance is refused when one person may have only one."""
        first = self.wizard(instance_name="first").save()
        second = self.wizard(instance_name="second").save()
        self.run_create(first)
        with self.assertRaisesRegex(UserError, "the most one person may have"):
            self.run_create(second)

    def test_users_only_read_instances_and_secrets_stay_hidden(self):
        """Users cannot write or delete instances, nor read the token; users without access see nothing."""
        instance = self.env["odock.instance"].create({"name": "x", "server_id": self.server.id})
        with self.assertRaises(AccessError):
            instance.with_user(self.user).write({"url": "javascript:alert(1)"})
        with self.assertRaises(AccessError):
            instance.with_user(self.user).action_delete()
        with self.assertRaises(AccessError):
            self.server.with_user(self.user).read(["token"])
        with self.assertRaises(AccessError):
            self.env["odock.instance"].with_user(self.outsider).search([])

    def test_server_address_must_be_https_or_private(self):
        """A public http:// address is refused; https and private-network http are accepted."""
        with self.assertRaises(ValidationError):
            self.env["odock.server"].create(
                {"name": "Bad", "url": "http://panel.example.com", "project_id": PROJECT_ID, "branch_id": BRANCH_ID}
            )
        self.env["odock.server"].create(
            {"name": "Local", "url": "http://localhost:9000", "project_id": PROJECT_ID, "branch_id": BRANCH_ID}
        )
        self.env["odock.server"].create(
            {"name": "Vpn", "url": "http://10.66.66.1:28000", "project_id": PROJECT_ID, "branch_id": BRANCH_ID}
        )

    def test_links_other_than_http_are_dropped(self):
        """No domain from Odock means no stored link."""
        instance = self.env["odock.instance"].create(
            {"name": "y", "server_id": self.server.id, "env_id": str(uuid.uuid4()), "status": "unknown"}
        )
        instance._apply({"status": "running", "domain": ""})
        self.assertFalse(instance.url)
        instance._apply({"status": "running", "domain": "y.dev.example.com"})
        self.assertEqual(instance.url, "https://y.dev.example.com")

    def instance(self, name, user, **values):
        """An online instance on the server, created for `user`."""
        return self.env["odock.instance"].create(
            {
                "name": name,
                "env_id": str(uuid.uuid5(uuid.NAMESPACE_URL, "odock-test/" + name)),
                "server_id": self.server.id,
                "user_id": user.id,
                "status": "online",
                **values,
            }
        )

    def test_users_see_only_their_own_instances(self):
        """User A cannot see user B's instance; administrators see both."""
        mine, theirs = self.instance("mine", self.user), self.instance("theirs", self.other)
        Instance = self.env["odock.instance"]
        self.assertEqual(Instance.with_user(self.user).search([]), mine)
        self.assertEqual(Instance.with_user(self.other).search([]), theirs)
        self.assertEqual(Instance.with_user(self.lead).search([]), Instance)  # no team: nothing of others
        self.assertEqual(Instance.with_user(self.admin).search([("id", "in", (mine | theirs).ids)]), mine | theirs)
        with self.assertRaises(AccessError):
            theirs.with_user(self.user).read(["name"])
        with self.assertRaises(AccessError), faked():
            theirs.with_user(self.user).action_start()

    def test_actions_follow_the_role(self):
        """Users start (wake); back up and delete are for team leads / administrators."""
        mine = self.instance("mine", self.user, lifetime_days=7)
        as_user = mine.with_user(self.user)
        for action in ("action_backup", "action_delete"):
            with self.subTest(action=action), self.assertRaises(AccessError), faked():
                getattr(as_user, action)()
        with faked():
            as_user.action_start()
        self.assertEqual(mine.status, "starting")
        starts = mine.message_ids.filtered(lambda message: "Start requested" in (message.body or ""))
        self.assertEqual(len(starts), 1)
        # a team lead backs up instances they can see: here, one of their own
        own = self.instance("lead-own", self.lead)
        with faked():
            own.with_user(self.lead).action_backup()
        backups = own.message_ids.filtered(lambda message: "Back up requested" in (message.body or ""))
        self.assertEqual(len(backups), 1)
        with faked():
            mine.with_user(self.admin).action_delete()
        self.assertEqual(mine.status, "stopped")

    def test_creation_sent_twice_is_one_instance(self):
        """A double click on Create opens the instance already being created, without an error or a second POST."""
        first, second = self.wizard(instance_name="twice").save(), self.wizard(instance_name="twice").save()
        opened = self.run_create(first)
        again = self.run_create(second)  # one instance per person: still no error (deduplicated)
        instance = self.env["odock.instance"].search([("name", "=", "twice")])
        self.assertEqual(len(instance), 1)
        self.assertEqual(opened["res_id"], instance.id)
        self.assertEqual(again["res_id"], instance.id)
        created = instance.message_ids.filtered(lambda message: "Creation requested" in (message.body or ""))
        self.assertEqual(len(created), 1)

    def test_presets_are_one_step_for_users(self):
        """With a preset, a user only picks it and clicks Create; the preset's values are used whatever the
        form sent."""
        preset = self.env["odock.preset"].create(
            {
                "name": "Sales demo",
                "server_id": self.server.id,
                "lifetime_days": 10,
            }
        )
        form = self.wizard()
        self.assertEqual(form.preset_id, preset)
        self.assertFalse(form.free_form)
        wizard = form.save()
        wizard.lifetime_days = 30  # what a changed form would send
        self.run_create(wizard)
        instance = self.env["odock.instance"].search([("user_id", "=", self.user.id)])
        self.assertEqual(instance.lifetime_days, 10)
        wizard.preset_id = False
        with self.assertRaisesRegex(UserError, "presets your administrator prepared"):
            self.run_create(wizard)
        self.assertTrue(self.wizard(user=self.admin).free_form)
