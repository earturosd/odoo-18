# Part of Odock. Proprietary: see the LICENSE file for full copyright and licensing details.
"""Instances of tasks: the project manager (a Odock team lead) sees them, other users do not, and a done
task is recognised as closed."""

from odoo.tests import TransactionCase, new_test_user, tagged


@tagged("post_install", "-at_install")
class TestProjectInstances(TransactionCase):
    """A private project managed by a Odock team lead, with one task and its instance."""

    @classmethod
    def setUpClass(cls):
        """The panel, the manager, an outsider, the project, its task and an instance made for the task."""
        super().setUpClass()
        cls.env = cls.env(context=dict(cls.env.context, tracking_disable=True))
        cls.manager = new_test_user(
            cls.env, login="pm", groups="project.group_project_user,odock_base.group_odock_team_lead"
        )
        cls.stranger = new_test_user(
            cls.env, login="stranger", groups="project.group_project_user,odock_base.group_odock_team_lead"
        )
        server = cls.env["odock.server"].create(
            {"name": "Panel", "url": "https://panel.example.com",
             "project_id": "11111111-1111-4111-8111-111111111111", "branch_id": "22222222-2222-4222-8222-222222222222"}
        )
        cls.project = cls.env["project.project"].create(
            {"name": "Client project", "user_id": cls.manager.id, "privacy_visibility": "followers"}
        )
        cls.task = cls.env["project.task"].create({"name": "Fix invoices", "project_id": cls.project.id})
        cls.instance = cls.env["odock.instance"].create(
            {"name": "task-1", "env_id": "33333333-3333-4333-8333-333333333333", "server_id": server.id,
             "res_model": "project.task", "res_id": cls.task.id, "user_id": False, "status": "online"}
        )  # fmt: skip

    def test_project_manager_sees_the_task_instances(self):
        """The project's manager sees the task's instance; a team lead of another project does not."""
        Instance = self.env["odock.instance"]
        self.assertEqual(Instance.with_user(self.manager).search([("id", "=", self.instance.id)]), self.instance)
        self.assertFalse(Instance.with_user(self.stranger).search([("id", "=", self.instance.id)]))

    def test_done_task_is_closed(self):
        """A done or cancelled task counts as closed."""
        self.assertFalse(self.task._odock_is_closed())
        self.task.state = "1_done"
        self.assertTrue(self.task._odock_is_closed())
