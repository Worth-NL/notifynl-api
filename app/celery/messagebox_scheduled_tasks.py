import logging
from collections import Counter
from datetime import datetime, timedelta

from ebms_adapter_client import EbmsAdapterClientConfig, EbmsAdapterError
from ebms_adapter_client.berichtenbox import parse_berichten_verwerk_response
from ebms_adapter_client.client import EbmsAdapterClient as EbmsCoreClient
from ebms_adapter_client.models import MessageEvent, MessageEventType
from flask import current_app
from notifications_utils.clients.zendesk.zendesk_client import NotifySupportTicket, NotifyTicketType

from app import notify_celery, zendesk_client
from app.celery.process_messagebox_client_response_tasks import process_messagebox_client_response
from app.config import ConfigNL, QueueNamesNL, TaskNamesNL
from app.constants import (
    KEY_TYPE_TEAM,
    NOTIFICATION_CREATED,
    NOTIFICATION_PENDING_VIRUS_CHECK,
    NOTIFICATION_TECHNICAL_FAILURE,
)
from app.dao.messagebox_notifications_dao_nl import (
    dao_messagebox_notification_ids_sending_created_before,
    dao_messagebox_notifications_by_reference,
    dao_messagebox_notifications_technical_failure_between,
)
from app.dao.notifications_dao import (
    dao_messagebox_notifications_still_pending,
    dao_messagebox_notifications_stuck_sending,
)
from app.messagebox.constants import (
    TECHNICAL_FAILURE_EBMS_DELIVERY_FAILED,
    TECHNICAL_FAILURE_EBMS_EXPIRED,
    TECHNICAL_FAILURE_NO_RESULT,
)
from app.messagebox.failures_nl import fail_messagebox_notification
from app.otel_metrics.messagebox_nl import record_envelope_fetch_parse_failure

MESSAGEBOX_STATUS_DELIVERED = "10"
MESSAGEBOX_STATUS_FAILED = "20"

# Logius echoes this literal nil UUID as BerichtID when it can't extract our real
# notification id from the submitted message (e.g. XSD validation failure, or
# VerwerkingsCode=OinInCPAKomtNietOvereenMetOinInBericht) -- BatchID (which
# app/clients/messagebox/ebms_adapter.py sets to the notification id itself, and which
# Logius always echoes back verbatim regardless of BerichtID) is the fallback correlation
# key in that case.
MESSAGEBOX_NIL_BERICHT_ID = "00000000-0000-0000-0000-000000000000"


@notify_celery.task(name=TaskNamesNL.MESSAGEBOX_PROCESS_UNPROCESSED, early_log_level=logging.DEBUG)
def messagebox_process_unprocessed_messages():
    """Polls the ebms-adapter for unprocessed envelope messages, parses each
    envelope's BerichtVerwerkResponse content, and dispatches
    process_messagebox_client_response per contained Bericht (matched by
    BerichtID == notification.id, falling back to BatchID when Logius echoes
    back a nil BerichtID -- see MESSAGEBOX_NIL_BERICHT_ID). Marks each
    envelope processed only after all its messages have been successfully
    enqueued -- at-least-once, safe
    to re-poll on partial failure."""
    config = EbmsAdapterClientConfig(base_url=current_app.config["EBMS_ADAPTER_URL"])
    with EbmsCoreClient(config) as core_client:
        envelope_ids = core_client.list_unprocessed_message_ids()
        current_app.logger.info("Messagebox poll found %s unprocessed envelope(s)", len(envelope_ids))

        for envelope_id in envelope_ids:
            try:
                message = core_client.get_message(envelope_id)
                batch = parse_berichten_verwerk_response(message.data_sources[0].content)
            except Exception as e:
                record_envelope_fetch_parse_failure()
                current_app.logger.exception(
                    "Failed to fetch/parse messagebox envelope %s, will retry next poll",
                    envelope_id,
                    extra={"envelope_id": envelope_id, "exception_type": type(e).__name__},
                )
                continue

            status = MESSAGEBOX_STATUS_DELIVERED if batch.batch_success else MESSAGEBOX_STATUS_FAILED

            all_dispatched = True
            for bericht in batch.messages:
                resolved_message_id = (
                    batch.batch_id if bericht.message_id == MESSAGEBOX_NIL_BERICHT_ID else bericht.message_id
                )
                if resolved_message_id != bericht.message_id:
                    current_app.logger.info(
                        "Messagebox message in envelope %s has nil BerichtID, resolved via batch_id to %s",
                        envelope_id,
                        resolved_message_id,
                        extra={"envelope_id": envelope_id, "resolved_message_id": resolved_message_id},
                    )
                try:
                    process_messagebox_client_response.apply_async(
                        [
                            status,
                            resolved_message_id,
                            "ebms-adapter",
                            bericht.process_code,
                            bericht.stadium,
                            envelope_id,
                        ],
                        queue=QueueNamesNL.MESSAGEBOX_CALLBACKS,
                    )
                except Exception:
                    current_app.logger.exception(
                        "Failed to queue status update for messagebox message %s in envelope %s",
                        resolved_message_id,
                        envelope_id,
                    )
                    all_dispatched = False

            acked = False
            if all_dispatched:
                try:
                    core_client.process_message(envelope_id)
                    acked = True
                except Exception:
                    current_app.logger.exception(
                        "Failed to mark messagebox envelope %s processed, will retry next poll", envelope_id
                    )

            current_app.logger.info(
                "Messagebox envelope %s poll cycle complete: %d message(s), batch_status=%s, "
                "all_dispatched=%s, acked=%s",
                envelope_id,
                len(batch.messages),
                status,
                all_dispatched,
                acked,
                extra={
                    "envelope_id": envelope_id,
                    "message_ids": [bericht.message_id for bericht in batch.messages],
                    "batch_status": status,
                    "all_dispatched": all_dispatched,
                    "acked": acked,
                },
            )


@notify_celery.task(name=TaskNamesNL.MESSAGEBOX_CHECK_STILL_PENDING)
def check_if_messagebox_still_pending(max_minutes_ago_to_check: int = 60, max_hours_ago_to_check_sending: int = 24):
    """Finds messagebox notifications stuck in pending-virus-check or created
    for longer than max_minutes_ago_to_check. `created` is re-dispatched to
    messagebox_deliver (e.g. the trigger was lost). pending-virus-check only
    alerts, it never re-triggers a scan itself -- a scan that errored out is
    already being retried by messagebox_virus_scan_error (see
    app/celery/messagebox_tasks.py), so a notification that's still stuck
    here despite that has no other automatic recovery path (e.g. the initial
    scan dispatch itself was lost) and needs a human to look.

    Separately, alerts (never resends) on notifications stuck `sending` for
    longer than max_hours_ago_to_check_sending: `sending` means ebms-core
    already accepted the message and we're only waiting on its async result,
    which has no fixed SLA -- blindly resending would duplicate the outbound
    call and race the real result (ebms-core rejects the duplicate as
    BerichtBestaatAl), so a stuck one always needs human investigation into
    whether messagebox_process_unprocessed_messages has stopped draining the
    unprocessed envelope queue."""
    cutoff_time = datetime.utcnow() - timedelta(minutes=max_minutes_ago_to_check)
    notifications = dao_messagebox_notifications_still_pending(cutoff_time)

    stuck_pending_virus_check = []
    for notification in notifications:
        if notification.status == NOTIFICATION_CREATED:
            current_app.logger.warning(
                "Messagebox notification %s stuck in %s. Re-dispatching messagebox_deliver.",
                notification.id,
                notification.status,
            )
            notify_celery.send_task(
                name=TaskNamesNL.MESSAGEBOX_DELIVER,
                kwargs={"notification_id": str(notification.id)},
                queue=QueueNamesNL.MESSAGEBOX,
            )
        elif notification.status == NOTIFICATION_PENDING_VIRUS_CHECK:
            stuck_pending_virus_check.append(notification)

    if stuck_pending_virus_check:
        notification_ids = sorted(str(notification.id) for notification in stuck_pending_virus_check)

        msg = (
            f"{len(stuck_pending_virus_check)} messagebox notifications have been pending-virus-check for over "
            f"{max_minutes_ago_to_check} minutes. This needs manual investigation.\n\n"
            f"Notifications: {notification_ids}"
        )

        if current_app.should_send_zendesk_alerts:  # type: ignore[attr-defined]
            environment = current_app.config["NOTIFY_ENVIRONMENT"]
            ticket = NotifySupportTicket(
                subject=f"[{environment}] Messagebox notifications still pending virus check",
                message=msg,
                ticket_type=NotifySupportTicket.TYPE_TASK,
                notify_ticket_type=NotifyTicketType.TECHNICAL,
                notify_task_type="notify_task_messagebox_pending_scan",
            )
            zendesk_client.send_ticket_to_zendesk(ticket)  # type: ignore[attr-defined]
            current_app.logger.error(
                "Messagebox notifications still pending virus check",
                extra={"number_of_notifications": len(stuck_pending_virus_check), "notification_ids": notification_ids},
            )

    sending_cutoff_time = datetime.utcnow() - timedelta(hours=max_hours_ago_to_check_sending)
    stuck_sending = dao_messagebox_notifications_stuck_sending(sending_cutoff_time)

    if stuck_sending:
        notification_ids = sorted(str(notification.id) for notification in stuck_sending)

        msg = (
            f"{len(stuck_sending)} messagebox notifications have been sending for over "
            f"{max_hours_ago_to_check_sending} hours with no result from ebms-core. This likely means "
            "messagebox_process_unprocessed_messages has stopped draining the unprocessed envelope queue -- "
            "needs manual investigation. Do not resend.\n\n"
            f"Notifications: {notification_ids}"
        )
        # Team-key notifications went to Logius pre-production (app/messagebox/contract_nl.py), which may be down
        # or slow on its own without anything being wrong with production.
        team_key_ids = sorted(
            str(notification.id) for notification in stuck_sending if notification.key_type == KEY_TYPE_TEAM
        )
        if team_key_ids:
            msg += f"\n\nOf these, sent with a team key to Logius pre-production: {team_key_ids}"

        if current_app.should_send_zendesk_alerts:  # type: ignore[attr-defined]
            environment = current_app.config["NOTIFY_ENVIRONMENT"]
            ticket = NotifySupportTicket(
                subject=f"[{environment}] Messagebox notifications stuck sending",
                message=msg,
                ticket_type=NotifySupportTicket.TYPE_TASK,
                notify_ticket_type=NotifyTicketType.TECHNICAL,
                notify_task_type="notify_task_messagebox_stuck_sending",
            )
            zendesk_client.send_ticket_to_zendesk(ticket)  # type: ignore[attr-defined]
            current_app.logger.error(
                "Messagebox notifications stuck sending",
                extra={"number_of_notifications": len(stuck_sending), "notification_ids": notification_ids},
            )


# A broken CPA or ebms-adapter fails every message, so the ticket and log line name a sample, not all of them.
MESSAGEBOX_TECHNICAL_FAILURE_ALERT_MAX_IDS = 50


def _sample_ids(ids: list[str]) -> str:
    sample = sorted(ids)[:MESSAGEBOX_TECHNICAL_FAILURE_ALERT_MAX_IDS]
    if len(ids) > len(sample):
        return f"{sample} (first {len(sample)} of {len(ids)})"
    return f"{sample}"


@notify_celery.task(name=TaskNamesNL.MESSAGEBOX_ALERT_TECHNICAL_FAILURES)
def messagebox_alert_technical_failures() -> None:
    """One Zendesk ticket for the messagebox notifications that moved to
    technical-failure in the previous whole hour. The service falls back to
    another channel (e.g. a letter), so the citizen still gets the message, but
    the cause is on our side or in the delivery chain (a bug, the CPA, the
    ebms-adapter) and needs looking into. One ticket per hour rather than per
    notification, since a bug fails every message.

    Runs on the hour (its own beat entry), and the window ends at the start of
    the current hour, so every failure falls in exactly one window. There's no
    catch-up: a skipped run drops that hour's failures, and a later change to
    `updated_at` reports a failure again. Acceptable for an alert."""
    end = datetime.utcnow().replace(minute=0, second=0, microsecond=0)
    start = end - timedelta(hours=1)
    failed = dao_messagebox_notifications_technical_failure_between(start, end)
    if not failed:
        return

    notification_ids = [str(notification.id) for notification in failed]
    counts_by_code = Counter(notification.detailed_status_code or "unknown" for notification in failed)

    msg = (
        f"{len(failed)} messagebox notifications moved to technical-failure between {start:%Y-%m-%d %H:%M} and "
        f"{end:%H:%M} UTC. Services with a delivery-status callback were told, so they can fall back to another "
        "channel. This needs investigation: it points at a bug or a misconfiguration (CPA, ebms-adapter).\n\n"
        f"By cause: {dict(sorted(counts_by_code.items()))}\n"
        "messagebox-send-* and ebms-* never reached Logius. messagebox-no-result got no result from Logius within "
        f"{ConfigNL.MESSAGEBOX_SENDING_TIMEOUT_PERIOD // 3600} hours. 'unknown' means Logius answered with a status "
        "Notify doesn't recognise.\n\n"
        f"Notifications: {_sample_ids(notification_ids)}"
    )
    # Team-key notifications went to Logius pre-production (app/messagebox/contract_nl.py): no citizen is affected.
    team_key_ids = [str(notification.id) for notification in failed if notification.key_type == KEY_TYPE_TEAM]
    if team_key_ids:
        msg += f"\n\nOf these, sent with a team key to Logius pre-production: {_sample_ids(team_key_ids)}"

    current_app.logger.error(
        "Messagebox notifications in technical-failure",
        extra={
            "number_of_notifications": len(failed),
            "notification_ids": sorted(notification_ids)[:MESSAGEBOX_TECHNICAL_FAILURE_ALERT_MAX_IDS],
            "detailed_status_codes": dict(counts_by_code),
        },
    )

    if current_app.should_send_zendesk_alerts:  # type: ignore[attr-defined]
        environment = current_app.config["NOTIFY_ENVIRONMENT"]
        ticket = NotifySupportTicket(
            subject=f"[{environment}] Messagebox notifications in technical-failure",
            message=msg,
            ticket_type=NotifySupportTicket.TYPE_TASK,
            notify_ticket_type=NotifyTicketType.TECHNICAL,
            notify_task_type="notify_task_messagebox_technical_failure",
        )
        zendesk_client.send_ticket_to_zendesk(ticket)  # type: ignore[attr-defined]


# ebms-core's events for our own outgoing messages that will never reach Logius: the counterparty rejected it at ebMS
# level (e.g. an unknown CPAId), or ebms-core gave up retrying before the ebMS TimeToLive. Logius then never sends a
# BerichtVerwerkResponse, so messagebox_process_unprocessed_messages can't settle the notification. These are local
# ebms-core records, no round trip to Logius (unlike get_message_status, see ADR 0013). ebms-core only stores them
# with eventListener.type=DAO (notifynl-charts-private); without it the list is always empty.
EBMS_FAILURE_EVENT_STATUS_CODES = {
    MessageEventType.FAILED: TECHNICAL_FAILURE_EBMS_DELIVERY_FAILED,
    MessageEventType.EXPIRED: TECHNICAL_FAILURE_EBMS_EXPIRED,
}
# Per run. Each event is marked processed once handled, so a backlog drains over the next runs.
MESSAGEBOX_EBMS_FAILURE_EVENTS_BATCH_SIZE = 500
MESSAGEBOX_SENDING_TIMEOUT_BATCH_SIZE = 500


@notify_celery.task(name=TaskNamesNL.MESSAGEBOX_CHECK_SENDING_STATUS, early_log_level=logging.DEBUG)
def messagebox_check_sending_status() -> None:
    """Moves messagebox notifications in `sending` that will never get a result from Logius to technical-failure,
    with a service callback, so the service can fall back to another channel, and their BSN is purged (ADR 0015):
    1. the ones ebms-core reports it couldn't deliver (its FAILED and EXPIRED events);
    2. anything else still in `sending` after ConfigNL.MESSAGEBOX_SENDING_TIMEOUT_PERIOD, whatever the reason.

    The events go first, so a notification that's both gets the more precise cause. technical-failure rather than
    permanent-failure: the cause is the delivery chain (CPA, certificate, endpoint), not the recipient, so the
    service may send it again once that's fixed."""
    _fail_notifications_from_ebms_failure_events()
    _time_out_sending_notifications()


def _fail_notifications_from_ebms_failure_events() -> None:
    config = EbmsAdapterClientConfig(base_url=current_app.config["EBMS_ADAPTER_URL"])
    with EbmsCoreClient(config) as core_client:
        try:
            events = core_client.list_unprocessed_message_events(
                event_types=list(EBMS_FAILURE_EVENT_STATUS_CODES), max_nr=MESSAGEBOX_EBMS_FAILURE_EVENTS_BATCH_SIZE
            )
        except EbmsAdapterError:
            current_app.logger.exception("Couldn't list ebms-core's delivery failure events, will retry next run")
            return

        failed = 0
        for event in events:
            failed += _fail_notifications_for_ebms_event(event)
            try:
                core_client.process_message_event(event.message_id)
            except EbmsAdapterError:
                # The next run sees the event again; failing the same notification twice is a no-op.
                current_app.logger.exception(
                    "Couldn't mark ebms-core event for message %s processed, will retry next run",
                    event.message_id,
                    extra={"ebms_message_id": event.message_id, "ebms_event_type": event.type},
                )
                break

    if events:
        current_app.logger.info(
            "Messagebox ebms-core delivery failure events: %s received, %s notification(s) moved to %s",
            len(events),
            failed,
            NOTIFICATION_TECHNICAL_FAILURE,
            extra={"number_of_events": len(events), "number_failed": failed},
        )


def _fail_notifications_for_ebms_event(event: MessageEvent) -> int:
    """Fails the notifications sent as this ebMS message and returns how many moved. An event that matches nothing is
    logged here once: the caller marks it processed either way, so it never comes back."""
    extra = {"ebms_message_id": event.message_id, "ebms_event_type": event.type}
    detailed_status_code = EBMS_FAILURE_EVENT_STATUS_CODES.get(event.type)
    notifications = dao_messagebox_notifications_by_reference(event.message_id) if detailed_status_code else []
    if not detailed_status_code or not notifications:
        current_app.logger.warning(
            "ebms-core %s event for message %s matches no messagebox notification, marking it processed",
            event.type,
            event.message_id,
            extra=extra,
        )
        return 0

    failed = 0
    for notification in notifications:
        # None if the notification already moved on, e.g. Logius' result was processed first: never overwritten.
        if fail_messagebox_notification(notification.id, detailed_status_code) is None:
            continue
        failed += 1
        current_app.logger.warning(
            "Messagebox notification %s not delivered by ebms-core (%s), moved to %s",
            notification.id,
            event.type,
            NOTIFICATION_TECHNICAL_FAILURE,
            extra={**extra, "notification_id": str(notification.id), "detailed_status_code": detailed_status_code},
        )
    return failed


def _time_out_sending_notifications() -> None:
    created_before = datetime.utcnow() - timedelta(seconds=ConfigNL.MESSAGEBOX_SENDING_TIMEOUT_PERIOD)
    notification_ids = dao_messagebox_notification_ids_sending_created_before(
        created_before, limit=MESSAGEBOX_SENDING_TIMEOUT_BATCH_SIZE
    )
    timed_out = [
        str(notification_id)
        for notification_id in notification_ids
        if fail_messagebox_notification(notification_id, TECHNICAL_FAILURE_NO_RESULT) is not None
    ]
    if timed_out:
        current_app.logger.warning(
            "%s messagebox notification(s) got no result from Logius within %s hours, moved to %s",
            len(timed_out),
            ConfigNL.MESSAGEBOX_SENDING_TIMEOUT_PERIOD // 3600,
            NOTIFICATION_TECHNICAL_FAILURE,
            extra={
                "number_of_notifications": len(timed_out),
                "notification_ids": timed_out,
                "detailed_status_code": TECHNICAL_FAILURE_NO_RESULT,
            },
        )
