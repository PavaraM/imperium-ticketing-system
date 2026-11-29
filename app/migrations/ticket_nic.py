"""Add the nullable NIC fingerprint column and its uniqueness constraint."""

from sqlalchemy import Engine, inspect, text


def migrate_ticket_nic(engine: Engine) -> None:
    """Keep existing ticket rows and prevent duplicate fingerprints going forward."""
    columns = {column["name"] for column in inspect(engine).get_columns("tickets")}
    with engine.begin() as connection:
        if "nic_fingerprint" not in columns:
            connection.execute(text("ALTER TABLE tickets ADD COLUMN nic_fingerprint VARCHAR(64)"))
        connection.execute(
            text(
                "CREATE UNIQUE INDEX IF NOT EXISTS "
                "uq_tickets_nic_fingerprint ON tickets(nic_fingerprint)"
            )
        )
