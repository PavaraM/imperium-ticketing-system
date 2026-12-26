"""The additive ticket payment migration preserves legacy ticket rows."""

from sqlalchemy import create_engine, text

from app.migrations.ticket_nic import migrate_ticket_nic
from app.migrations.ticket_payments import migrate_ticket_payments
from app.migrations.ticket_refunds import migrate_ticket_refunds


def test_legacy_tickets_migrate_as_paid_full_tickets(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'legacy.db'}")
    with engine.begin() as connection:
        connection.execute(text("CREATE TABLE users (id INTEGER PRIMARY KEY)"))
        connection.execute(
            text("CREATE TABLE tickets (id INTEGER PRIMARY KEY, amount_paid INTEGER NOT NULL)")
        )
        connection.execute(text("INSERT INTO tickets (id, amount_paid) VALUES (1, 150000)"))

    migrate_ticket_payments(engine)
    migrate_ticket_payments(engine)
    migrate_ticket_nic(engine)
    migrate_ticket_nic(engine)
    migrate_ticket_refunds(engine)
    migrate_ticket_refunds(engine)

    with engine.connect() as connection:
        row = connection.execute(
            text(
                "SELECT amount_paid, total_price, ticket_type, reservation_email_status "
                "FROM tickets WHERE id = 1"
            )
        ).one()
    assert row == (150000, 150000, "full", None)
    with engine.connect() as connection:
        columns = {row[1] for row in connection.execute(text("PRAGMA table_info(tickets)"))}
        indexes = {row[1]: row[2] for row in connection.execute(text("PRAGMA index_list(tickets)"))}
    assert "nic_fingerprint" in columns
    assert indexes["uq_tickets_nic_fingerprint"] == 1
    assert indexes["uq_tickets_refund_reference"] == 1
    engine.dispose()
