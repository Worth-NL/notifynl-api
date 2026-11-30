from uuid import UUID

from app.constants import NOTIFICATION_TECHNICAL_FAILURE
from app.dao import notifications_dao
from app.models import Notification
from app.notifications.notifications_ses_callback import check_and_queue_callback_task


def fail_messagebox_notification(notification_id: UUID | str, detailed_status_code: str) -> Notification | None:
    """Moves a messagebox notification that never reached Logius, or never got a result from it, to technical-failure,
    and queues the service callback: without it the service never learns the citizen didn't get the message, so it
    can't fall back to another channel. update_notification_status_by_id returns None for a notification that already
    moved on, which then gets no second callback and is never overwritten."""
    updated_notification = notifications_dao.update_notification_status_by_id(
        notification_id, NOTIFICATION_TECHNICAL_FAILURE, detailed_status_code=detailed_status_code
    )
    if updated_notification:
        check_and_queue_callback_task(updated_notification)
    return updated_notification
