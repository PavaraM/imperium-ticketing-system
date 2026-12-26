from sqlmodel import Session

from app.models import Ticket, TicketStatus
from tests.conftest import (
    ADMIN_PASSWORD,
    ADMIN_USERNAME,
    TICKETER_PASSWORD,
    TICKETER_USERNAME,
    login,
)
from tests.helpers import fresh, issue_ticket


def refund(client, ticket_id: int, reference: str = "REFUND-0001"):
    return client.post(
        f"/tickets/{ticket_id}/refund",
        data={"refund_reference": reference},
        follow_redirects=False,
    )


def test_admin_refunds_ticket_and_blocks_scanning(admin_client, session: Session):
    ticket = issue_ticket(admin_client, session, reference="REF-ISSUE-001")

    response = refund(admin_client, ticket.id or 0)

    assert response.status_code == 303
    updated = fresh(session, Ticket, ticket.id or 0)
    assert updated.status is TicketStatus.refunded
    assert updated.refunded_amount == updated.total_price
    assert updated.refund_reference == "REFUND-0001"
    assert updated.refunded_at is not None
    assert updated.refunded_by is not None
    lookup = admin_client.post("/api/scan/lookup", json={"token": ticket.token})
    assert lookup.json()["state"] == "refunded"
    assert admin_client.post("/api/scan/checkin", json={"token": ticket.token}).status_code == 409
    dashboard = admin_client.get("/")
    assert "<dt>Tickets sold</dt>\n      <dd>0</dd>" in dashboard.text
    assert "Refunded tickets are left out" in dashboard.text


def test_half_ticket_refund_records_deposit_or_full_payment(admin_client, session: Session):
    deposit = issue_ticket(
        admin_client, session, reference="REF-HALF-001", ticket_type="half", amount="2000"
    )
    assert refund(admin_client, deposit.id or 0, "REFUND-HALF-001").status_code == 303
    assert fresh(session, Ticket, deposit.id or 0).refunded_amount == 100_000

    paid = issue_ticket(
        admin_client, session, reference="REF-HALF-002", ticket_type="half", amount="2000"
    )
    payment = admin_client.post(
        f"/tickets/{paid.id}/balance",
        data={"bank_reference": "REF-BALANCE-002"},
        follow_redirects=False,
    )
    assert payment.status_code == 303
    assert refund(admin_client, paid.id or 0, "REFUND-HALF-002").status_code == 303
    assert fresh(session, Ticket, paid.id or 0).refunded_amount == 200_000


def test_refunded_revoked_ticket_is_allowed_but_checked_in_is_not(admin_client, session: Session):
    revoked = issue_ticket(admin_client, session, reference="REF-REVOKED-001")
    revoked.status = TicketStatus.revoked
    session.add(revoked)
    session.commit()
    assert refund(admin_client, revoked.id or 0, "REFUND-REVOKED-001").status_code == 303

    admitted = issue_ticket(admin_client, session, reference="REF-ADMITTED-001")
    assert admin_client.post("/api/scan/checkin", json={"token": admitted.token}).status_code == 200
    response = refund(admin_client, admitted.id or 0, "REFUND-ADMITTED-001")
    assert response.status_code == 303
    assert "already been admitted" in admin_client.get(f"/tickets/{admitted.id}").text
    assert fresh(session, Ticket, admitted.id or 0).status is TicketStatus.checked_in


def test_refund_is_admin_only_and_reference_is_unique(
    admin_client, ticketer_client, anon_client, session
):
    ticket = issue_ticket(admin_client, session, reference="REF-AUTH-001")
    assert refund(anon_client, ticket.id or 0).status_code == 303
    admin_client.post("/logout", follow_redirects=False)
    assert login(admin_client, TICKETER_USERNAME, TICKETER_PASSWORD).status_code == 303
    assert refund(ticketer_client, ticket.id or 0).status_code == 403

    ticketer_client.post("/logout", follow_redirects=False)
    assert login(ticketer_client, ADMIN_USERNAME, ADMIN_PASSWORD).status_code == 303
    second = issue_ticket(ticketer_client, session, reference="REF-AUTH-002")
    assert refund(ticketer_client, second.id or 0, "REFUND-0001").status_code == 303
    assert fresh(session, Ticket, second.id or 0).status is TicketStatus.valid
    assert "already attached" in ticketer_client.get(f"/tickets/{second.id}").text


def test_refund_reference_validation_and_idempotency(admin_client, session: Session):
    ticket = issue_ticket(admin_client, session, reference="REF-VALIDATE-001")
    assert refund(admin_client, ticket.id or 0, "no").status_code == 303
    assert fresh(session, Ticket, ticket.id or 0).status is TicketStatus.valid

    assert refund(admin_client, ticket.id or 0, "REFUND-VALIDATE-001").status_code == 303
    again = refund(admin_client, ticket.id or 0, "REFUND-VALIDATE-002")
    assert again.status_code == 303
    assert "already refunded" in admin_client.get(f"/tickets/{ticket.id}").text
