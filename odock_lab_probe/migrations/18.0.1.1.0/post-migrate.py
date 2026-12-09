"""Idempotent post-migration: ensure the migration marker record exists."""

from odoo import SUPERUSER_ID
from odoo.api import Environment


def migrate(env_or_cr, version):
    if hasattr(env_or_cr, "cr"):
        env = env_or_cr
    else:
        env = Environment(env_or_cr, SUPERUSER_ID, {})
    records = env["odock.lab.probe.record"]
    existing = records.search([("name", "=", "lab-migrated-0333")])
    if not existing:
        records.create(
            {
                "name": "lab-migrated-0333",
                "note": f"Created by migrations/18.0.1.1.0/post-migrate.py (from {version}).",
            }
        )
