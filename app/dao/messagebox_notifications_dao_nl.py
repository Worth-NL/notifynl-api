from datetime import datetime
from uuid import UUID

from sqlalchemy.engine import Row

from app import db
from app.constants import MESSAGEBOX_TYPE, NOTIFICATION_SENDING, NOTIFICATION_TECHNICAL_FAILURE
from app.models import Notification


def dao_messagebox_notifications_by_reference(reference: str) -> list[Notification]:
    """Messagebox notifications whose `reference` is this ebMS message id, which messagebox_deliver stores once
    ebms-core accepted the message. One per message in practice; a list so a duplicate can't make the lookup fail."""
    return Notification.query.filter(
        Notification.notification_type == MESSAGEBOX_TYPE,
        Notification.reference == reference,
    ).all()


def dao_messagebox_notification_ids_sending_created_before(created_before: datetime, *, limit: int) -> list[UUID]:
    """Ids of messagebox notifications still in `sending` that were created before `created_before`, oldest first.
    No lower bound, so notifications stuck since before this check existed are picked up too. Settling them takes
    them out of `sending`, so the next run gets the next batch."""
    rows = (
        db.session.query(Notification.id)
        .filter(
            Notification.notification_type == MESSAGEBOX_TYPE,
            Notification.status == NOTIFICATION_SENDING,
            Notification.created_at < created_before,
        )
        .order_by(Notification.created_at)
        .limit(limit)
        .all()
    )
    return [row.id for row in rows]


def dao_messagebox_notifications_technical_failure_between(start: datetime, end: datetime) -> list[Row]:
    """Id, detailed_status_code and key_type of the messagebox notifications that moved to technical-failure in
    [start, end), going by `updated_at`, which the status change sets. Non-overlapping windows from an hourly check
    report each failure once. Only those columns, since a broken delivery chain can fail thousands in an hour."""
    return (
        db.session.query(Notification.id, Notification.detailed_status_code, Notification.key_type)
        .filter(
            Notification.notification_type == MESSAGEBOX_TYPE,
            Notification.status == NOTIFICATION_TECHNICAL_FAILURE,
            Notification.updated_at >= start,
            Notification.updated_at < end,
        )
        .order_by(Notification.updated_at)
        .all()
    )
