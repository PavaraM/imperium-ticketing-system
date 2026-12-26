"""Add audited ticket refund fields without discarding ticket data."""

from sqlalchemy import Engine, inspect, text


def migrate_ticket_refunds(engine: Engine) -> None:
    """Add nullable refund fields so existing tickets remain unchanged."""
    columns = {column["name"] for column in inspect(engine).get_columns("tickets")}
    additions = {
        "refunded_amount": "INTEGER",
        "refund_reference": "VARCHAR",
        "refunded_at": "DATETIME",
        "refunded_by": "INTEGER REFERENCES users(id)",
    }
    with engine.begin() as connection:
        for name, definition in additions.items():
            if name not in columns:
                connection.execute(text(f"ALTER TABLE tickets ADD COLUMN {name} {definition}"))
        connection.execute(
            text(
                "CREATE UNIQUE INDEX IF NOT EXISTS "
                "uq_tickets_refund_reference ON tickets(refund_reference)"
            )
        )
