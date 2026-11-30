"""NL replacements for upstream scheduled tasks, swapped in through ConfigNL's beat schedule."""

from datetime import timedelta

from flask import current_app
from redis.exceptions import RedisError

from app import db, notify_celery, redis_store
from app.celery import provider_tasks
from app.celery.letters_pdf_tasks import get_pdf_for_templated_letter
from app.config import QueueNames, TaskNamesNL
from app.constants import EMAIL_TYPE, KEY_TYPE_TEST, SMS_TYPE
from app.dao.notifications_dao import letters_missing_from_sending_bucket, notifications_not_yet_sent

REPLAY_GRACE_PERIOD = timedelta(hours=1)
REPLAY_INTERVAL_SECONDS = 60 * 60


@notify_celery.task(name=TaskNamesNL.REPLAY_CREATED_NOTIFICATIONS)
def replay_created_notifications_nl() -> None:
    """Upstream replay-created-notifications, with two changes for when a delivery queue stalls.

    - Each notification is re-queued at most once per REPLAY_INTERVAL_SECONDS. Upstream re-queues every notification
      still in `created` on every run (every 15 minutes), so a stalled worker's backlog multiplied with each run.
    - A failed enqueue leaves the notification in `created` for the next run. Upstream goes through
      send_notification_to_queue, which deletes the notification when the enqueue fails, so an SQS outage during a
      replay would delete notifications the API had already accepted.
    """
    for notification_type in (EMAIL_TYPE, SMS_TYPE):
        notifications_to_resend = notifications_not_yet_sent(
            REPLAY_GRACE_PERIOD, notification_type, session=db.session_bulk, inner_retry_attempts=2
        )
        for notification in notifications_to_resend:
            _replay_notification(notification)

    # unchanged from upstream: if the letter has not been sent after an hour, (re)create its PDF task
    letters = letters_missing_from_sending_bucket(REPLAY_GRACE_PERIOD, session=db.session_bulk, inner_retry_attempts=2)

    for letter in letters:
        current_app.logger.warning(
            "Letter notification %s is over an hour old but does not have an updated_at timestamp or "
            "billable units: (re)creating get-pdf-for-templated-letter task",
            letter.id,
            extra={"notification_id": letter.id},
        )
        get_pdf_for_templated_letter.apply_async(
            [str(letter.id)],
            queue=QueueNames.CREATE_LETTERS_PDF,
            MessageGroupId=str(letter.service_id),
        )


def _replay_notification(notification) -> None:
    extra = {"notification_id": notification.id, "notification_status": notification.status}
    if not _claim_replay(notification.id):
        current_app.logger.info(
            "Not re-sending notification %(notification_id)s: it was already re-sent within the last hour",
            extra,
            extra=extra,
        )
        return

    current_app.logger.warning(
        "Re-sending notification %(notification_id)s to the delivery queue because the "
        "notification status is %(notification_status)r and it is over an hour old",
        extra,
        extra=extra,
    )
    deliver_task, queue = _delivery_task_and_queue(notification)
    try:
        deliver_task.apply_async([str(notification.id)], queue=queue, MessageGroupId=str(notification.service_id))
    except Exception:
        _release_replay(notification.id)
        current_app.logger.exception(
            "Could not re-send notification %(notification_id)s; it stays %(notification_status)r for the next run",
            extra,
            extra=extra,
        )


def _delivery_task_and_queue(notification):
    # the routing of send_notification_to_queue_detached, for the two types replayed here
    if notification.notification_type == SMS_TYPE:
        deliver_task, queue = provider_tasks.deliver_sms, QueueNames.SEND_SMS
    else:
        deliver_task, queue = provider_tasks.deliver_email, QueueNames.SEND_EMAIL
    if notification.key_type == KEY_TYPE_TEST:
        queue = QueueNames.RESEARCH_MODE
    return deliver_task, queue


def _replay_key(notification_id) -> str:
    return f"replayed-notification-{notification_id}"


def _claim_replay(notification_id) -> bool:
    """Whether this run may re-send the notification. Fails open: without a working Redis, replay as upstream does."""
    if not redis_store.active:
        return True
    try:
        # the raw client, because RedisClient.set doesn't return whether the NX set happened
        return bool(redis_store.redis_store.set(_replay_key(notification_id), 1, ex=REPLAY_INTERVAL_SECONDS, nx=True))
    except RedisError:
        current_app.logger.warning(
            "Redis unavailable; re-sending notification %s without the hourly limit", notification_id, exc_info=True
        )
        return True


def _release_replay(notification_id) -> None:
    if not redis_store.active:
        return
    try:
        redis_store.redis_store.delete(_replay_key(notification_id))
    except RedisError:
        current_app.logger.warning("Could not clear the replay marker of notification %s", notification_id)
