import csv
import io
import unicodedata
from datetime import UTC, datetime

from fastapi import APIRouter, BackgroundTasks, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from sqlmodel import select

from app.deps import AdminDep, SessionDep, UserDep
from app.models import EmailStatus, Role, Ticket, TicketType, User
from app.services.delivery import deliver_reservation_email, deliver_ticket_email
from app.services.qr import render_qr_png
from app.services.tickets import (
    FORM_FIELDS,
    DuplicateBankReference,
    DuplicateNIC,
    TicketValidationError,
    all_tickets,
    create_ticket,
    event_payment_deadline,
    get_ticket,
    parse_ticket_input,
    record_balance_payment,
    refund_ticket,
    revoke_ticket,
    search_tickets,
)
from app.templating import add_flash, format_local_time, render

router = APIRouter(prefix="/tickets")


def _issued_by_filter(user: User) -> int | None:
    return (user.id or 0) if user.role is Role.ticketer else None


def _accessible_ticket(session: SessionDep, user: User, ticket_id: int) -> Ticket | None:
    ticket = get_ticket(session, ticket_id)
    if ticket is not None and user.role is Role.ticketer and ticket.issued_by != user.id:
        return None
    return ticket


@router.get("", response_class=HTMLResponse)
def list_tickets(
    request: Request,
    user: UserDep,
    session: SessionDep,
    q: str = "",
    email: str = "",
):
    email_filter = {
        "failed": EmailStatus.failed,
        "sent": EmailStatus.sent,
        "pending": EmailStatus.pending,
    }.get(email)
    return render(
        request,
        "tickets_list.html",
        user=user,
        tickets=search_tickets(
            session, q, email_status=email_filter, issued_by=_issued_by_filter(user)
        ),
        q=q,
        email=email_filter.value if email_filter else "",
        payment_overdue=datetime.now(UTC)
        > event_payment_deadline(request.app.state.settings).astimezone(UTC),
    )


@router.get("/new", response_class=HTMLResponse)
def new_ticket_form(request: Request, user: UserDep):
    return render(request, "ticket_new.html", user=user, form={}, errors=[])


CSV_COLUMNS = (
    "Ticket ID",
    "Name",
    "Email",
    "WhatsApp",
    "Batch",
    "Ticket type",
    "Ticket price",
    "Amount paid",
    "Balance due",
    "Balance bank reference",
    "Currency",
    "Bank reference",
    "Status",
    "Issued by",
    "Created at",
    "Checked in at",
    "Checked in by",
    "Ticket email status",
    "Reservation email status",
    "Refund amount",
    "Refund reference",
    "Refunded by",
    "Refunded at",
)


def _spreadsheet_safe(value: str) -> str:
    first_content = next(
        (
            character
            for character in value
            if not (character.isspace() or unicodedata.category(character) == "Cc")
        ),
        "",
    )
    if first_content in {"=", "+", "-", "@"}:
        return "'" + value
    return value


@router.get("/export.csv")
def export_tickets_csv(request: Request, user: AdminDep, session: SessionDep) -> Response:
    settings = request.app.state.settings
    staff = dict(session.exec(select(User.id, User.username)).all())

    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(CSV_COLUMNS)
    for ticket in all_tickets(session):
        writer.writerow(
            [
                ticket.id,
                _spreadsheet_safe(ticket.name),
                _spreadsheet_safe(ticket.email),
                _spreadsheet_safe(ticket.whatsapp_number),
                _spreadsheet_safe(ticket.batch or ""),
                ticket.ticket_type.value,
                f"{ticket.total_price / 100:.2f}",
                f"{ticket.amount_paid / 100:.2f}",
                f"{max(0, ticket.total_price - ticket.amount_paid) / 100:.2f}"
                if ticket.ticket_type.value == "half" and ticket.balance_paid_at is None
                else "0.00",
                _spreadsheet_safe(ticket.balance_payment_reference or ""),
                settings.currency,
                _spreadsheet_safe(ticket.bank_reference),
                ticket.status.value,
                staff.get(ticket.issued_by, ""),
                format_local_time(ticket.created_at, settings.event_timezone),
                (
                    format_local_time(ticket.checked_in_at, settings.event_timezone)
                    if ticket.checked_in_at
                    else ""
                ),
                staff.get(ticket.checked_in_by or 0, ""),
                ticket.email_status.value,
                ticket.reservation_email_status.value if ticket.reservation_email_status else "",
                f"{ticket.refunded_amount / 100:.2f}" if ticket.refunded_amount is not None else "",
                _spreadsheet_safe(ticket.refund_reference or ""),
                staff.get(ticket.refunded_by or 0, ""),
                (
                    format_local_time(ticket.refunded_at, settings.event_timezone)
                    if ticket.refunded_at
                    else ""
                ),
            ]
        )

    today = datetime.now(UTC).date().isoformat()
    return Response(
        content="\ufeff" + buffer.getvalue(),
        media_type="text/csv; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="tickets-{today}.csv"',
            "Cache-Control": "private, no-store",
        },
    )


@router.post("", response_class=HTMLResponse)
async def create_ticket_view(
    request: Request,
    user: UserDep,
    session: SessionDep,
    background: BackgroundTasks,
):
    raw = await request.form()
    form = {field: str(raw.get(field, "")).strip() for field in FORM_FIELDS}

    try:
        parsed = parse_ticket_input(form)
        ticket = create_ticket(
            session,
            parsed,
            issued_by=user.id,
            nic_hmac_key=request.app.state.settings.nic_hmac_key,
        )
    except TicketValidationError as exc:
        form["nic"] = ""
        return render(
            request,
            "ticket_new.html",
            user=user,
            form=form,
            errors=exc.messages,
            status_code=400,
        )
    except DuplicateBankReference:
        form["nic"] = ""
        return render(
            request,
            "ticket_new.html",
            user=user,
            form=form,
            errors=["That bank reference is already attached to another ticket."],
            status_code=400,
        )
    except DuplicateNIC:
        form["nic"] = ""
        return render(
            request,
            "ticket_new.html",
            user=user,
            form=form,
            errors=["A ticket has already been issued for this NIC."],
            status_code=400,
        )

    if ticket.ticket_type is TicketType.half:
        background.add_task(
            deliver_reservation_email, request.app.state.engine, request.app.state.mailer, ticket.id
        )
        add_flash(request, f"Seat reserved for {ticket.name}. Reservation email queued.")
    else:
        background.add_task(
            deliver_ticket_email, request.app.state.engine, request.app.state.mailer, ticket.id
        )
        add_flash(request, f"Ticket for {ticket.name} created. Email queued.")
    return RedirectResponse(f"/tickets/{ticket.id}", status_code=303)


@router.get("/{ticket_id}", response_class=HTMLResponse)
def ticket_detail(ticket_id: int, request: Request, user: UserDep, session: SessionDep):
    ticket = _accessible_ticket(session, user, ticket_id)
    if ticket is None:
        raise HTTPException(status_code=404, detail="Ticket not found")
    return render(
        request,
        "ticket_detail.html",
        user=user,
        ticket=ticket,
        issuer=session.get(User, ticket.issued_by),
        checker=session.get(User, ticket.checked_in_by) if ticket.checked_in_by else None,
        balance_payment_user=session.get(User, ticket.balance_paid_by)
        if ticket.balance_paid_by
        else None,
        refund_user=session.get(User, ticket.refunded_by) if ticket.refunded_by else None,
        payment_deadline=event_payment_deadline(request.app.state.settings),
        payment_overdue=datetime.now(UTC)
        > event_payment_deadline(request.app.state.settings).astimezone(UTC),
    )


@router.post("/{ticket_id}/balance")
async def pay_ticket_balance(
    ticket_id: int,
    request: Request,
    user: AdminDep,
    session: SessionDep,
    background: BackgroundTasks,
):
    ticket = get_ticket(session, ticket_id)
    if ticket is None:
        raise HTTPException(status_code=404, detail="Ticket not found")
    form = await request.form()
    result = record_balance_payment(
        session,
        ticket,
        user,
        str(form.get("bank_reference", "")),
        settings=request.app.state.settings,
        confirm_late=str(form.get("confirm_late", "")) == "yes",
    )
    if result in {"paid", "paid_late"}:
        ticket.email_status = EmailStatus.pending
        session.add(ticket)
        session.commit()
        background.add_task(
            deliver_ticket_email, request.app.state.engine, request.app.state.mailer, ticket_id
        )
    messages = {
        "paid": "Balance payment recorded.",
        "paid_late": "Late balance payment recorded with admin confirmation.",
        "not_half": "Only half tickets have a balance payment.",
        "already_paid": "This ticket balance is already paid.",
        "invalid_reference": "Enter a bank reference between 3 and 80 characters.",
        "duplicate_reference": "That bank reference is already attached to a payment.",
        "late_confirmation_required": (
            "This payment is overdue. Confirm the late payment to continue."
        ),
    }
    if result in {"paid", "paid_late"}:
        add_flash(request, f"{messages[result]} Ticket email queued.")
    else:
        add_flash(request, messages[result])
    return RedirectResponse(f"/tickets/{ticket_id}", status_code=303)


@router.get("/{ticket_id}/qr.png")
def ticket_qr(ticket_id: int, user: UserDep, session: SessionDep):
    ticket = _accessible_ticket(session, user, ticket_id)
    if ticket is None:
        raise HTTPException(status_code=404, detail="Ticket not found")
    return Response(
        content=render_qr_png(ticket.token),
        media_type="image/png",
        headers={"Cache-Control": "private, no-store"},
    )


@router.post("/{ticket_id}/resend", response_class=HTMLResponse)
def resend_ticket_email(
    ticket_id: int,
    request: Request,
    user: UserDep,
    session: SessionDep,
    background: BackgroundTasks,
):
    ticket = _accessible_ticket(session, user, ticket_id)
    if ticket is None:
        raise HTTPException(status_code=404, detail="Ticket not found")

    reservation_only = ticket.ticket_type is TicketType.half and ticket.balance_paid_at is None
    if reservation_only:
        ticket.reservation_email_status = EmailStatus.pending
    else:
        ticket.email_status = EmailStatus.pending
    session.add(ticket)
    session.commit()

    if reservation_only:
        background.add_task(
            deliver_reservation_email, request.app.state.engine, request.app.state.mailer, ticket.id
        )
        add_flash(request, "Reservation email queued. No entry QR is sent until full payment.")
    else:
        background.add_task(
            deliver_ticket_email, request.app.state.engine, request.app.state.mailer, ticket.id
        )
        add_flash(request, "Ticket email queued. The same ticket QR will be sent again.")
    return RedirectResponse(f"/tickets/{ticket.id}", status_code=303)


@router.post("/{ticket_id}/revoke", response_class=HTMLResponse)
def revoke_ticket_view(ticket_id: int, request: Request, user: AdminDep, session: SessionDep):
    outcome = revoke_ticket(session, ticket_id)
    if outcome == "missing":
        raise HTTPException(status_code=404, detail="Ticket not found")

    add_flash(
        request,
        {
            "revoked": "Ticket revoked. That QR will be refused at the door.",
            "already_revoked": "That ticket was already revoked.",
            "checked_in": "That ticket has already been admitted, so it can’t be revoked.",
        }[outcome],
    )
    return RedirectResponse(f"/tickets/{ticket_id}", status_code=303)


@router.post("/{ticket_id}/refund", response_class=HTMLResponse)
async def refund_ticket_view(
    ticket_id: int,
    request: Request,
    user: AdminDep,
    session: SessionDep,
):
    form = await request.form()
    outcome = refund_ticket(
        session,
        ticket_id,
        user,
        str(form.get("refund_reference", "")),
    )
    if outcome == "missing":
        raise HTTPException(status_code=404, detail="Ticket not found")

    messages = {
        "refunded": "Ticket refunded and QR access blocked.",
        "already_refunded": "That ticket was already refunded.",
        "checked_in": "That ticket has already been admitted, so it can’t be refunded.",
        "invalid_reference": "Enter a refund reference between 3 and 80 characters.",
        "duplicate_reference": "That refund reference is already attached to a payment or refund.",
    }
    add_flash(request, messages[outcome])
    return RedirectResponse(f"/tickets/{ticket_id}", status_code=303)
