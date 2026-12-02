"""NL replacements for upstream scheduled tasks, swapped in through ConfigNL's beat schedule."""

from datetime import timedelta

from flask import current_app
from redis.exceptions import RedisError

from app import db, notify_celery, redis_store
from app.celery import provider_tasks
from app.celery.letters_pdf_tasks import get_pdf_for_templated_letter
from app.config import QueueNames, TaskNamesNL
from app.constants import EMAIL_TYPE, KEY_TYPE_TEST, LETTER_TYPE, SMS_TYPE
from app.dao.notifications_dao import letters_missing_from_sending_bucket, notifications_not_yet_sent

REPLAY_GRACE_PERIOD = timedelta(hours=1)
# one replay every fourth 15-minute run: the marker expires before that run reaches the notification
REPLAY_INTERVAL_SECONDS = 55 * 60
MAX_CONSECUTIVE_ENQUEUE_FAILURES = 5


@notify_celery.task(name=TaskNamesNL.REPLAY_CREATED_NOTIFICATIONS)
def replay_created_notifications_nl() -> None:
    """Upstream replay-created-notifications, with three changes for when a delivery queue stalls.

    - Each notification and letter is re-queued at most once per REPLAY_INTERVAL_SECONDS. Upstream re-queues every
      one still unsent on every run (every 15 minutes), so a stalled worker's backlog multiplied with each run.
    - A failed enqueue leaves the notification in `created` for the next run. Upstream goes through
      send_notification_to_queue, which deletes the notification when the enqueue fails, so an SQS outage during a
      replay would delete notifications the API had already accepted.
    - After MAX_CONSECUTIVE_ENQUEUE_FAILURES failed enqueues in a row, the run stops re-queuing that type, so a queue
      that accepts nothing costs a few failed publishes per run instead of one per backlogged notification.
    """
    claims = _ReplayClaims()
    for notification_type in (EMAIL_TYPE, SMS_TYPE):
        notifications_to_resend = notifications_not_yet_sent(
            REPLAY_GRACE_PERIOD, notification_type, session=db.session_bulk, inner_retry_attempts=2
        )
        _replay_all(notifications_to_resend, claims, notification_type)

    letters = letters_missing_from_sending_bucket(REPLAY_GRACE_PERIOD, session=db.session_bulk, inner_retry_attempts=2)
    _replay_all(letters, claims, LETTER_TYPE)


def _replay_all(notifications, claims: "_ReplayClaims", notification_type: str) -> None:
    consecutive_failures = 0
    for notification in notifications:
        consecutive_failures = 0 if _replay_notification(notification, claims) else consecutive_failures + 1
        if consecutive_failures >= MAX_CONSECUTIVE_ENQUEUE_FAILURES:
            current_app.logger.error(
                "Stopping the %s replay after %d consecutive enqueue failures: the queue is not accepting tasks",
                notification_type,
                consecutive_failures,
            )
            return


def _replay_notification(notification, claims: "_ReplayClaims") -> bool:
    """Re-queue one notification. False only when the enqueue failed; a notification skipped by its claim is True."""
    extra = {"notification_id": notification.id, "notification_status": notification.status}
    if not claims.claim(notification.id):
        current_app.logger.info(
            "Not re-sending notification %(notification_id)s: it was already re-sent within the last hour",
            extra,
            extra=extra,
        )
        return True

    if notification.notification_type == LETTER_TYPE:
        current_app.logger.warning(
            "Letter notification %(notification_id)s is over an hour old but does not have an updated_at timestamp "
            "or billable units: (re)creating get-pdf-for-templated-letter task",
            extra,
            extra=extra,
        )
    else:
        current_app.logger.warning(
            "Re-sending notification %(notification_id)s to the delivery queue because the "
            "notification status is %(notification_status)r and it is over an hour old",
            extra,
            extra=extra,
        )
    task, queue = _replay_task_and_queue(notification)
    try:
        task.apply_async([str(notification.id)], queue=queue, MessageGroupId=str(notification.service_id))
    except Exception:
        claims.release(notification.id)
        current_app.logger.exception(
            "Could not re-send notification %(notification_id)s; it stays %(notification_status)r for the next run",
            extra,
            extra=extra,
        )
        return False
    return True


def _replay_task_and_queue(notification):
    # letters keep upstream's PDF task and queue, which has no research-mode switch
    if notification.notification_type == LETTER_TYPE:
        return get_pdf_for_templated_letter, QueueNames.CREATE_LETTERS_PDF
    # the routing of send_notification_to_queue_detached for email and SMS
    if notification.notification_type == SMS_TYPE:
        task, queue = provider_tasks.deliver_sms, QueueNames.SEND_SMS
    else:
        task, queue = provider_tasks.deliver_email, QueueNames.SEND_EMAIL
    if notification.key_type == KEY_TYPE_TEST:
        queue = QueueNames.RESEARCH_MODE
    return task, queue


def _replay_key(notification_id) -> str:
    return f"replayed-notification-{notification_id}"


class _ReplayClaims:
    """One run's Redis markers that limit each notification to one replay per REPLAY_INTERVAL_SECONDS.

    Fails open: without a working Redis, replay as upstream does. The first Redis error turns the markers off for the
    rest of the run, so a Redis that hangs costs one socket timeout per run instead of one per notification.
    """

    def __init__(self) -> None:
        self.enabled = redis_store.active

    def claim(self, notification_id) -> bool:
        """Whether this run may re-send the notification."""
        if not self.enabled:
            return True
        try:
            # the raw client, because RedisClient.set doesn't return whether the NX set happened
            return bool(
                redis_store.redis_store.set(_replay_key(notification_id), 1, ex=REPLAY_INTERVAL_SECONDS, nx=True)
            )
        except RedisError:
            self._disable()
            return True

    def release(self, notification_id) -> None:
        if not self.enabled:
            return
        try:
            redis_store.redis_store.delete(_replay_key(notification_id))
        except RedisError:
            self._disable()

    def _disable(self) -> None:
        self.enabled = False
        current_app.logger.warning(
            "Redis unavailable; replaying the rest of this run without the hourly limit", exc_info=True
        )
