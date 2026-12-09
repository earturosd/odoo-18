# Part of Odock. Proprietary: see the LICENSE file for full copyright and licensing details.
{
    "name": "Odock Instance Manager",
    "summary": "Create, start, back up and delete Odoo demo, test and training instances on your "
    "Odock server, from inside Odoo",
    "version": "18.0.1.0.0",
    "category": "Productivity",
    "author": "Odock",
    "website": "https://odock.sh",
    "license": "OPL-1",
    "support": "support@odock.sh",
    "maintainer": "Odock",
    "depends": ["base", "mail"],
    "data": [
        "security/odock_security.xml",
        "security/ir.model.access.csv",
        "data/ir_cron.xml",
        "data/mail_template.xml",
        "views/odock_instance_views.xml",
        "views/odock_server_views.xml",
        "views/odock_preset_views.xml",
        "wizard/odock_instance_create_views.xml",
        "views/menus.xml",
    ],
    "images": ["static/description/banner.png"],
    "application": True,
    "installable": True,
}
