# Part of Odock. Proprietary: see the LICENSE file for full copyright and licensing details.
"""Instances of opportunities: who sees them (salespeople, the sales team's leader), presets per sales
team, the demo link sent to the customer, and the note when an opportunity is won or lost.

Odock is replaced by fake_odock, so no network is used. Adapted from Sudoo.sh's CRM tests:
Odock instances expire on their set date (there is no pause-on-close).
"""

import uuid
from datetime import timedelta
from unittest.mock import patch

from odoo import fields
from odoo.addons.odock_base.services.odock_client import OdockClient
from odoo.exceptions import AccessError
from odoo.tests import Form, TransactionCase, new_test_user, tagged

PROJECT_ID = "11111111-1111-4111-8111-111111111111"
BRANCH_ID = "22222222-2222-4222-8222-222222222222"


def fake_odock(method, path, params=None, body=None, idempotency_key=None, with_meta=False):
    """What Odock answers, without a network."""
    data = {}
    if method == "POST" and path.startswith("/projects/") and path.endswith("/environments"):
        fake_odock.sent = body
        name = (body or {}).get("name", "demo")
        data = {
            "id": str(uuid.uuid5(uuid.NAMESPACE_URL, "odock-test/" + name)),
            "name": name,
            "status": "running",
            "stage": "dev",
            "domain": f"{name}.dev.example.com",
            "created_at": "2026-12-09T10:00:00Z",
            "expires_at": (body or {}).get("expires_at"),
        }
    return (data, {}) if with_meta else data


def faked():
    """The Odock client patched with fake_odock."""
    return patch.object(OdockClient, "request", side_effect=lambda self, *a, **k: fake_odock(*a, **k), autospec=True)


@tagged("post_install", "-at_install")
class TestCrmInstances(TransactionCase):
    """Two salespeople in two sales teams; the first team is led by a Odock team lead."""

    @classmethod
    def setUpClass(cls):
        """A server, three users, two teams and one opportunity per salesperson, each with an instance made by
        an administrator for it."""
        super().setUpClass()
        cls.env["res.lang"]._activate_lang("en_US")
        cls.env = cls.env(context=dict(cls.env.context, lang="en_US", tracking_disable=True))
        cls.server = cls.env["odock.server"].create(
            {
                "name": "Panel",
                "url": "https://panel.example.com",
                "token": "t",
                "project_id": PROJECT_ID,
                "branch_id": BRANCH_ID,
                "odoo_version": "18.0",
            }
        )
        seller = "sales_team.group_sale_salesman,odock_base.group_odock_user"
        cls.alice = new_test_user(cls.env, login="alice", groups=seller, lang="en_US")
        cls.bob = new_test_user(cls.env, login="bob", groups=seller, lang="en_US")
        cls.lead_user = new_test_user(
            cls.env,
            login="tina",
            groups="sales_team.group_sale_salesman,odock_base.group_odock_team_lead",
            lang="en_US",
        )
        cls.team_a = cls.env["crm.team"].create({"name": "Team A", "user_id": cls.lead_user.id})
        cls.team_b = cls.env["crm.team"].create({"name": "Team B"})
        cls.customer = cls.env["res.partner"].create({"name": "Acme", "email": "buyer@acme.example.com"})
        cls.opp_a = cls.env["crm.lead"].create(
            {"name": "Acme deal", "type": "opportunity", "user_id": cls.alice.id, "team_id": cls.team_a.id,
             "partner_id": cls.customer.id}
        )  # fmt: skip
        cls.opp_b = cls.env["crm.lead"].create(
            {"name": "Other deal", "type": "opportunity", "user_id": cls.bob.id, "team_id": cls.team_b.id}
        )
        cls.inst_a = cls.instance("demo-a", cls.opp_a)
        cls.inst_b = cls.instance("demo-b", cls.opp_b)

    @classmethod
    def instance(cls, name, record):
        """An online instance linked to `record`, made by the administrator (not by the salesperson)."""
        return cls.env["odock.instance"].create(
            {"name": name, "env_id": str(uuid.uuid5(uuid.NAMESPACE_URL, "odock-test/" + name)),
             "server_id": cls.server.id, "status": "online", "url": f"https://{name}.example.com",
             "lifetime_days": 7, "expires_at": fields.Datetime.now() + timedelta(days=7),
             "res_model": record._name, "res_id": record.id, "user_id": False}
        )  # fmt: skip

    def visible(self, user):
        """The instances of this test that `user` may see."""
        found = self.env["odock.instance"].with_user(user).search([("id", "in", (self.inst_a | self.inst_b).ids)])
        return found.with_env(self.env)

    def test_salespeople_see_the_instances_of_their_opportunities(self):
        """A user sees the instances of the opportunities they may read, and not the others."""
        self.assertEqual(self.visible(self.alice), self.inst_a)
        self.assertEqual(self.visible(self.bob), self.inst_b)
        self.assertEqual(self.opp_a.with_user(self.alice).odock_instance_count, 1)
        with self.assertRaises(AccessError):
            self.inst_b.with_user(self.alice).read(["url"])

    def test_team_lead_sees_the_instances_of_their_team(self):
        """The sales team's leader sees its instances, even of opportunities that are not theirs."""
        self.assertEqual(self.visible(self.lead_user), self.inst_a)
        self.team_b.user_id = self.lead_user
        self.assertEqual(self.visible(self.lead_user), self.inst_a | self.inst_b)

    def test_demo_link_goes_to_the_customer_without_passwords(self):
        """Send demo link opens the opportunity's composer, for the customer, with the link."""
        action = self.inst_a.with_user(self.alice).action_send_link()
        context = action["context"]
        self.assertEqual((context["default_model"], context["default_res_ids"]), ("crm.lead", self.opp_a.ids))
        self.assertEqual(context["default_partner_ids"], self.customer.ids)
        self.assertIn("https://demo-a.example.com", str(context["default_body"]))
        self.assertNotIn("password", str(context["default_body"]).lower())

    def test_presets_per_sales_team(self):
        """A preset kept to Team B is not offered on Team A's opportunity; Team A's is, and it is used."""
        values = {"server_id": self.server.id, "app": "crm.lead", "lifetime_days": 5}
        preset_a = self.env["odock.preset"].create(dict(values, name="A demo", crm_team_ids=self.team_a.ids))
        self.env["odock.preset"].create(dict(values, name="B demo", crm_team_ids=self.team_b.ids))
        action = self.opp_a.with_user(self.alice).action_odock_create_instance()
        env = self.env(user=self.alice, context=dict(action["context"], lang="en_US"))
        with faked():
            form = Form(env["odock.instance.create"])
            self.assertEqual(form.available_preset_ids[:], preset_a)
            self.assertEqual(form.preset_id, preset_a)
            wizard = form.save()
            wizard.action_create()
        self.assertEqual(fake_odock.sent["stage"], "dev")
        made = self.env["odock.instance"].search([("name", "=", "demo-acme")])
        self.assertEqual((made.res_model, made.res_id, made.user_id), ("crm.lead", self.opp_a.id, self.alice))
        self.assertEqual(made.lifetime_days, 5)

    def test_won_or_lost_opportunity_notes_the_expiry(self):
        """A lost opportunity: the lifecycle cron dates the close and tells the record when the demo expires.
        Odock has no pause endpoint, so nothing is called and the instance stays online until expiry."""
        self.opp_a.action_archive()  # lost
        self.env["odock.instance"]._cron_record_lifecycle()
        self.assertTrue(self.inst_a.record_closed_at)
        self.assertIn("expires", self.opp_a.message_ids[0].body)
        self.assertEqual(self.inst_a.status, "online")
        self.assertFalse(self.inst_b.record_closed_at)  # still open
        self.opp_a.action_unarchive()
        self.env["odock.instance"]._cron_record_lifecycle()
        self.assertFalse(self.inst_a.record_closed_at)
