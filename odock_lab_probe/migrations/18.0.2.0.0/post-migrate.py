"""0350: backfill de negocio al pasar a 18.0.2.0.0 (idempotente).

- Los registros semilla previos (amount=0) reciben su importe/cantidad
  histórica; ningún registro existente se borra ni se duplica.
- Se crea el marcador lab-migrated-0350 una sola vez.
"""

import logging

from odoo import SUPERUSER_ID
from odoo.api import Environment

_logger = logging.getLogger(__name__)

_BACKFILL = {
    "lab-seed-0333": (250.5, 12),
    "lab-migrated-0333": (100.0, 5),
}


def migrate(cr, version):
    # Odoo 18 exige la firma (cr, version); se acepta también un entorno.
    if hasattr(cr, "cr"):
        env = cr
    else:
        env = Environment(cr, SUPERUSER_ID, {})
    records = env["odock.lab.probe.record"]
    updated = 0
    for name, (amount, quantity) in _BACKFILL.items():
        existing = records.search([("name", "=", name)])
        if existing and not existing.amount and not existing.quantity:
            existing.write({"amount": amount, "quantity": quantity})
            updated += 1
    marker = records.search([("name", "=", "lab-migrated-0350")])
    if not marker:
        records.create(
            {
                "name": "lab-migrated-0350",
                "note": f"Created by migrations/18.0.2.0.0/post-migrate.py (from {version}).",
                "amount": 350.5,
                "quantity": 17,
            }
        )
    _logger.info(
        "odock_lab_probe 18.0.2.0.0: %s registro(s) semilla con backfill; total=%s",
        updated,
        records.search_count([]),
    )
