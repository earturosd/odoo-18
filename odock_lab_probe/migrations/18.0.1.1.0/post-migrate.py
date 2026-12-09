"""Idempotent post-migration: ensure the migration marker record exists."""

from odoo import SUPERUSER_ID
from odoo.api import Environment


def migrate(cr, version):
    # Odoo 18 exige la firma (cr, version); se acepta también un entorno.
    if hasattr(cr, "cr"):
        env = cr
    else:
        env = Environment(cr, SUPERUSER_ID, {})
    records = env["odock.lab.probe.record"]
    existing = records.search([("name", "=", "lab-migrated-0333")])
    if not existing:
        records.create(
            {
                "name": "lab-migrated-0333",
                "note": f"Created by migrations/18.0.1.1.0/post-migrate.py (from {version}).",
            }
        )
