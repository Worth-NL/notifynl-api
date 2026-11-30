from datetime import datetime, timedelta

import pytest
from ebms_adapter_client import EbmsConnectionError
from ebms_adapter_client.berichtenbox import ParsedBericht, ParsedBerichtenBatch
from ebms_adapter_client.models import (
    DataSource,
    EbMSMessageStatus,
    Message,
    MessageEvent,
    MessageEventType,
    MessageProperties,
    Party,
)
from freezegun import freeze_time

from app.celery import messagebox_scheduled_tasks
from app.celery.messagebox_scheduled_tasks import (
    MESSAGEBOX_NIL_BERICHT_ID,
    MESSAGEBOX_STATUS_DELIVERED,
    MESSAGEBOX_STATUS_FAILED,
    check_if_messagebox_still_pending,
    messagebox_alert_technical_failures,
    messagebox_check_sending_status,
    messagebox_process_unprocessed_messages,
)
from app.config import QueueNamesNL, TaskNamesNL
from app.constants import (
    KEY_TYPE_NORMAL,
    KEY_TYPE_TEAM,
    MESSAGEBOX_TYPE,
    NOTIFICATION_CREATED,
    NOTIFICATION_DELIVERED,
    NOTIFICATION_PENDING_VIRUS_CHECK,
    NOTIFICATION_SENDING,
    NOTIFICATION_TECHNICAL_FAILURE,
)
from app.dao.templates_messagebox_dao import get_messagebox_template
from app.messagebox.constants import (
    TECHNICAL_FAILURE_EBMS_DELIVERY_FAILED,
    TECHNICAL_FAILURE_EBMS_EXPIRED,
    TECHNICAL_FAILURE_NO_RESULT,
    TECHNICAL_FAILURE_SEND_REJECTED,
)
from tests.app.db import create_notification, create_service


@pytest.fixture
def messagebox_notification(notify_db_session, notify_user):
    service = create_service(service_permissions=[MESSAGEBOX_TYPE])
    template = get_messagebox_template(service.id)
    return create_notification(template=template, status=NOTIFICATION_SENDING)


@pytest.fixture(autouse=True)
def ebms_adapter_url_config():
    # "test" (as opposed to "testnl") config doesn't define this NL-only key.
    messagebox_scheduled_tasks.current_app.config["EBMS_ADAPTER_URL"] = "http://ebms-adapter.local"


def _batch(*, total_received: int, successful_count: int, messages: list[ParsedBericht]) -> ParsedBerichtenBatch:
    return ParsedBerichtenBatch(
        batch_id="batch-1",
        berichtleverancier_code="00000000000000000000",
        total_received=total_received,
        successful_count=successful_count,
        geen_actieve_box_of_geabonneerd_count=0,
        technisch_probleem_count=0,
        bericht_type_niet_correct_count=0,
        publicatie_datum_niet_correct_count=0,
        aanmaak_datum_niet_correct_count=0,
        datum_ontvangen=datetime(2024, 1, 1, 9, 0, 0),
        datum_verwerkt=datetime(2024, 1, 1, 9, 1, 30),
        messages=messages,
    )


def _message(content: bytes) -> Message:
    return Message(
        properties=MessageProperties(
            cpa_id="cpa-1",
            from_party=Party(party_id="from"),
            to_party=Party(party_id="to"),
            service="service",
            action="action",
            timestamp=None,
            conversation_id="conv-1",
            message_id="envelope-1",
            message_status=EbMSMessageStatus.DELIVERED,
        ),
        data_sources=[DataSource(content_type="text/xml", content=content)],
    )


def test_messagebox_process_unprocessed_messages_dispatches_delivered_and_marks_processed(mocker):
    mocker.patch("app.celery.messagebox_scheduled_tasks.EbmsAdapterClientConfig")
    mock_core_client = mocker.Mock()
    mock_core_client.__enter__ = mocker.Mock(return_value=mock_core_client)
    mock_core_client.__exit__ = mocker.Mock(return_value=False)
    mock_core_client.list_unprocessed_message_ids.return_value = ["envelope-1"]
    mock_core_client.get_message.return_value = _message(b"<BerichtVerwerkResponse/>")
    mocker.patch("app.celery.messagebox_scheduled_tasks.EbmsCoreClient", return_value=mock_core_client)
    mocker.patch(
        "app.celery.messagebox_scheduled_tasks.parse_berichten_verwerk_response",
        return_value=_batch(
            total_received=1,
            successful_count=1,
            messages=[ParsedBericht(message_id="notif-1", process_code="00", bericht_type="bericht", stadium="NA")],
        ),
    )
    mock_apply_async = mocker.patch(
        "app.celery.messagebox_scheduled_tasks.process_messagebox_client_response.apply_async"
    )

    messagebox_process_unprocessed_messages()

    mock_apply_async.assert_called_once_with(
        [MESSAGEBOX_STATUS_DELIVERED, "notif-1", "ebms-adapter", "00", "NA", "envelope-1"],
        queue=QueueNamesNL.MESSAGEBOX_CALLBACKS,
    )
    mock_core_client.process_message.assert_called_once_with("envelope-1")


def test_messagebox_process_unprocessed_messages_logs_envelope_summary(mocker, caplog):
    mocker.patch("app.celery.messagebox_scheduled_tasks.EbmsAdapterClientConfig")
    mock_core_client = mocker.Mock()
    mock_core_client.__enter__ = mocker.Mock(return_value=mock_core_client)
    mock_core_client.__exit__ = mocker.Mock(return_value=False)
    mock_core_client.list_unprocessed_message_ids.return_value = ["envelope-1"]
    mock_core_client.get_message.return_value = _message(b"<BerichtVerwerkResponse/>")
    mocker.patch("app.celery.messagebox_scheduled_tasks.EbmsCoreClient", return_value=mock_core_client)
    mocker.patch(
        "app.celery.messagebox_scheduled_tasks.parse_berichten_verwerk_response",
        return_value=_batch(
            total_received=1,
            successful_count=1,
            messages=[ParsedBericht(message_id="notif-1", process_code="00", bericht_type="bericht", stadium="NA")],
        ),
    )
    mocker.patch("app.celery.messagebox_scheduled_tasks.process_messagebox_client_response.apply_async")

    with caplog.at_level("INFO"):
        messagebox_process_unprocessed_messages()

    summary_records = [r for r in caplog.records if "poll cycle complete" in r.message]
    assert len(summary_records) == 1
    assert summary_records[0].envelope_id == "envelope-1"
    assert summary_records[0].message_ids == ["notif-1"]
    assert summary_records[0].all_dispatched is True
    assert summary_records[0].acked is True


def test_messagebox_process_unprocessed_messages_failed_batch_status(mocker):
    mocker.patch("app.celery.messagebox_scheduled_tasks.EbmsAdapterClientConfig")
    mock_core_client = mocker.Mock()
    mock_core_client.__enter__ = mocker.Mock(return_value=mock_core_client)
    mock_core_client.__exit__ = mocker.Mock(return_value=False)
    mock_core_client.list_unprocessed_message_ids.return_value = ["envelope-1"]
    mock_core_client.get_message.return_value = _message(b"<BerichtVerwerkResponse/>")
    mocker.patch("app.celery.messagebox_scheduled_tasks.EbmsCoreClient", return_value=mock_core_client)
    mocker.patch(
        "app.celery.messagebox_scheduled_tasks.parse_berichten_verwerk_response",
        return_value=_batch(
            total_received=1,
            successful_count=0,
            messages=[
                ParsedBericht(
                    message_id="notif-1", process_code="TechnischProbleem", bericht_type="bericht", stadium="NA"
                )
            ],
        ),
    )
    mock_apply_async = mocker.patch(
        "app.celery.messagebox_scheduled_tasks.process_messagebox_client_response.apply_async"
    )

    messagebox_process_unprocessed_messages()

    mock_apply_async.assert_called_once_with(
        [MESSAGEBOX_STATUS_FAILED, "notif-1", "ebms-adapter", "TechnischProbleem", "NA", "envelope-1"],
        queue=QueueNamesNL.MESSAGEBOX_CALLBACKS,
    )


def test_messagebox_process_unprocessed_messages_resolves_nil_bericht_id_via_batch_id(mocker, caplog):
    # Logius echoes a nil BerichtID when it can't parse/validate the submitted message
    # (e.g. OinInCPAKomtNietOvereenMetOinInBericht) -- BatchID (which notifynl-api sets to
    # the notification id at send time) is the fallback correlation key in that case.
    mocker.patch("app.celery.messagebox_scheduled_tasks.EbmsAdapterClientConfig")
    mock_core_client = mocker.Mock()
    mock_core_client.__enter__ = mocker.Mock(return_value=mock_core_client)
    mock_core_client.__exit__ = mocker.Mock(return_value=False)
    mock_core_client.list_unprocessed_message_ids.return_value = ["envelope-1"]
    mock_core_client.get_message.return_value = _message(b"<BerichtVerwerkResponse/>")
    mocker.patch("app.celery.messagebox_scheduled_tasks.EbmsCoreClient", return_value=mock_core_client)
    mocker.patch(
        "app.celery.messagebox_scheduled_tasks.parse_berichten_verwerk_response",
        return_value=_batch(
            total_received=1,
            successful_count=0,
            messages=[
                ParsedBericht(
                    message_id=MESSAGEBOX_NIL_BERICHT_ID,
                    process_code="OinInCPAKomtNietOvereenMetOinInBericht",
                    bericht_type="Onbekend",
                    stadium="ValidatieBerichtType",
                )
            ],
        ),
    )
    mock_apply_async = mocker.patch(
        "app.celery.messagebox_scheduled_tasks.process_messagebox_client_response.apply_async"
    )

    with caplog.at_level("INFO"):
        messagebox_process_unprocessed_messages()

    # _batch()'s default batch_id is "batch-1" -- resolved in place of the nil BerichtID.
    mock_apply_async.assert_called_once_with(
        [
            MESSAGEBOX_STATUS_FAILED,
            "batch-1",
            "ebms-adapter",
            "OinInCPAKomtNietOvereenMetOinInBericht",
            "ValidatieBerichtType",
            "envelope-1",
        ],
        queue=QueueNamesNL.MESSAGEBOX_CALLBACKS,
    )
    resolved_records = [r for r in caplog.records if "resolved via batch_id" in r.message]
    assert len(resolved_records) == 1
    assert resolved_records[0].resolved_message_id == "batch-1"


def test_messagebox_process_unprocessed_messages_leaves_envelope_unprocessed_on_parse_failure(mocker, caplog):
    mocker.patch("app.celery.messagebox_scheduled_tasks.EbmsAdapterClientConfig")
    mock_core_client = mocker.Mock()
    mock_core_client.__enter__ = mocker.Mock(return_value=mock_core_client)
    mock_core_client.__exit__ = mocker.Mock(return_value=False)
    mock_core_client.list_unprocessed_message_ids.return_value = ["envelope-1"]
    mock_core_client.get_message.side_effect = Exception("network error")
    mocker.patch("app.celery.messagebox_scheduled_tasks.EbmsCoreClient", return_value=mock_core_client)
    mock_apply_async = mocker.patch(
        "app.celery.messagebox_scheduled_tasks.process_messagebox_client_response.apply_async"
    )
    mock_record_failure = mocker.patch("app.celery.messagebox_scheduled_tasks.record_envelope_fetch_parse_failure")

    with caplog.at_level("ERROR"):
        messagebox_process_unprocessed_messages()

    mock_apply_async.assert_not_called()
    mock_core_client.process_message.assert_not_called()
    mock_record_failure.assert_called_once_with()
    fetch_failure_records = [r for r in caplog.records if "Failed to fetch/parse" in r.message]
    assert len(fetch_failure_records) == 1
    assert fetch_failure_records[0].envelope_id == "envelope-1"
    assert fetch_failure_records[0].exception_type == "Exception"


def test_messagebox_process_unprocessed_messages_leaves_envelope_unprocessed_on_dispatch_failure(mocker):
    mocker.patch("app.celery.messagebox_scheduled_tasks.EbmsAdapterClientConfig")
    mock_core_client = mocker.Mock()
    mock_core_client.__enter__ = mocker.Mock(return_value=mock_core_client)
    mock_core_client.__exit__ = mocker.Mock(return_value=False)
    mock_core_client.list_unprocessed_message_ids.return_value = ["envelope-1"]
    mock_core_client.get_message.return_value = _message(b"<BerichtVerwerkResponse/>")
    mocker.patch("app.celery.messagebox_scheduled_tasks.EbmsCoreClient", return_value=mock_core_client)
    mocker.patch(
        "app.celery.messagebox_scheduled_tasks.parse_berichten_verwerk_response",
        return_value=_batch(
            total_received=1,
            successful_count=1,
            messages=[ParsedBericht(message_id="notif-1", process_code="00", bericht_type="bericht", stadium="NA")],
        ),
    )
    mocker.patch(
        "app.celery.messagebox_scheduled_tasks.process_messagebox_client_response.apply_async",
        side_effect=Exception("broker down"),
    )

    messagebox_process_unprocessed_messages()

    mock_core_client.process_message.assert_not_called()


def test_messagebox_process_unprocessed_messages_no_unprocessed(mocker):
    mocker.patch("app.celery.messagebox_scheduled_tasks.EbmsAdapterClientConfig")
    mock_core_client = mocker.Mock()
    mock_core_client.__enter__ = mocker.Mock(return_value=mock_core_client)
    mock_core_client.__exit__ = mocker.Mock(return_value=False)
    mock_core_client.list_unprocessed_message_ids.return_value = []
    mocker.patch("app.celery.messagebox_scheduled_tasks.EbmsCoreClient", return_value=mock_core_client)

    messagebox_process_unprocessed_messages()

    mock_core_client.get_message.assert_not_called()


def test_check_if_messagebox_still_pending_redispatches_created(mocker, messagebox_notification):
    messagebox_notification.status = NOTIFICATION_CREATED
    messagebox_notification.created_at = datetime.utcnow() - timedelta(minutes=120)
    # fixture defaults to status=sending, which sets updated_at=now on creation --
    # backdate it too so this reflects a notification untouched since creation
    # (the query now uses COALESCE(updated_at, created_at) to tell an actively
    # retrying notification apart from a genuinely stuck one).
    messagebox_notification.updated_at = messagebox_notification.created_at
    mock_send_task = mocker.patch("app.celery.messagebox_scheduled_tasks.notify_celery.send_task")

    check_if_messagebox_still_pending(max_minutes_ago_to_check=60)

    mock_send_task.assert_called_once_with(
        name=TaskNamesNL.MESSAGEBOX_DELIVER,
        kwargs={"notification_id": str(messagebox_notification.id)},
        queue=QueueNamesNL.MESSAGEBOX,
    )


def test_check_if_messagebox_still_pending_never_resends_sending(mocker, messagebox_notification):
    # messagebox_notification fixture defaults to NOTIFICATION_SENDING -- ebms-core
    # already accepted it, so a stuck one must never be blindly resent (it would be
    # rejected as a duplicate BerichtID and race the real async result).
    messagebox_notification.created_at = datetime.utcnow() - timedelta(minutes=120)
    mock_send_task = mocker.patch("app.celery.messagebox_scheduled_tasks.notify_celery.send_task")

    check_if_messagebox_still_pending(max_minutes_ago_to_check=60, max_hours_ago_to_check_sending=24)

    mock_send_task.assert_not_called()


def test_check_if_messagebox_still_pending_alerts_zendesk_for_stuck_sending(mocker, messagebox_notification):
    # messagebox_notification fixture defaults to NOTIFICATION_SENDING.
    messagebox_notification.created_at = datetime.utcnow() - timedelta(hours=48)
    messagebox_scheduled_tasks.current_app.config["SEND_ZENDESK_ALERTS_ENABLED"] = True
    mock_zendesk = mocker.patch("app.celery.messagebox_scheduled_tasks.zendesk_client.send_ticket_to_zendesk")

    check_if_messagebox_still_pending(max_hours_ago_to_check_sending=24)

    mock_zendesk.assert_called_once()


def test_check_if_messagebox_still_pending_ignores_recently_sending(mocker, messagebox_notification):
    # messagebox_notification fixture defaults to NOTIFICATION_SENDING.
    messagebox_notification.created_at = datetime.utcnow()
    mock_zendesk = mocker.patch("app.celery.messagebox_scheduled_tasks.zendesk_client.send_ticket_to_zendesk")

    check_if_messagebox_still_pending(max_hours_ago_to_check_sending=24)

    mock_zendesk.assert_not_called()


def test_check_if_messagebox_still_pending_alerts_zendesk_for_stuck_virus_check(mocker, messagebox_notification):
    messagebox_notification.status = NOTIFICATION_PENDING_VIRUS_CHECK
    messagebox_notification.created_at = datetime.utcnow() - timedelta(minutes=120)
    # fixture defaults to status=sending, which sets updated_at=now on creation --
    # backdate it too so this reflects a notification untouched since creation
    # (the query now uses COALESCE(updated_at, created_at) to tell an actively
    # retrying notification apart from a genuinely stuck one).
    messagebox_notification.updated_at = messagebox_notification.created_at
    messagebox_scheduled_tasks.current_app.config["SEND_ZENDESK_ALERTS_ENABLED"] = True
    mock_zendesk = mocker.patch("app.celery.messagebox_scheduled_tasks.zendesk_client.send_ticket_to_zendesk")

    check_if_messagebox_still_pending(max_minutes_ago_to_check=60)

    mock_zendesk.assert_called_once()


def test_check_if_messagebox_still_pending_ignores_recent_notifications(mocker, messagebox_notification):
    messagebox_notification.status = NOTIFICATION_CREATED
    messagebox_notification.created_at = datetime.utcnow()
    mock_send_task = mocker.patch("app.celery.messagebox_scheduled_tasks.notify_celery.send_task")

    check_if_messagebox_still_pending(max_minutes_ago_to_check=60)

    mock_send_task.assert_not_called()


def test_check_if_messagebox_still_pending_ignores_actively_retrying_created(mocker, messagebox_notification):
    # messagebox_deliver touches updated_at on every retry attempt while it cycles
    # through its own bounded retries (up to 4h: 48 x 300s), so a notification with
    # an old created_at but a recent updated_at is still within its own retry budget
    # and must not get a duplicate messagebox_deliver dispatched on top of it.
    messagebox_notification.status = NOTIFICATION_CREATED
    messagebox_notification.created_at = datetime.utcnow() - timedelta(minutes=120)
    messagebox_notification.updated_at = datetime.utcnow() - timedelta(minutes=5)
    mock_send_task = mocker.patch("app.celery.messagebox_scheduled_tasks.notify_celery.send_task")

    check_if_messagebox_still_pending(max_minutes_ago_to_check=60)

    mock_send_task.assert_not_called()


def test_check_if_messagebox_still_pending_names_team_key_notifications_stuck_sending(
    mocker, messagebox_notification, notify_user
):
    messagebox_notification.created_at = datetime.utcnow() - timedelta(hours=48)
    team_notification = create_notification(
        template=messagebox_notification.template,
        status=NOTIFICATION_SENDING,
        key_type=KEY_TYPE_TEAM,
        created_at=datetime.utcnow() - timedelta(hours=48),
    )
    messagebox_scheduled_tasks.current_app.config["SEND_ZENDESK_ALERTS_ENABLED"] = True
    mock_zendesk = mocker.patch("app.celery.messagebox_scheduled_tasks.zendesk_client.send_ticket_to_zendesk")

    check_if_messagebox_still_pending(max_hours_ago_to_check_sending=24)

    message = mock_zendesk.call_args[0][0].message
    assert f"Notifications: {sorted([str(messagebox_notification.id), str(team_notification.id)])}" in message
    assert f"sent with a team key to Logius pre-production: {[str(team_notification.id)]}" in message


def test_check_if_messagebox_still_pending_names_no_team_keys_when_there_are_none(mocker, messagebox_notification):
    messagebox_notification.created_at = datetime.utcnow() - timedelta(hours=48)
    messagebox_scheduled_tasks.current_app.config["SEND_ZENDESK_ALERTS_ENABLED"] = True
    mock_zendesk = mocker.patch("app.celery.messagebox_scheduled_tasks.zendesk_client.send_ticket_to_zendesk")

    check_if_messagebox_still_pending(max_hours_ago_to_check_sending=24)

    assert "team key" not in mock_zendesk.call_args[0][0].message


@pytest.fixture
def sending_messagebox_notification(notify_db_session, notify_user):
    service = create_service(service_permissions=[MESSAGEBOX_TYPE])
    template = get_messagebox_template(service.id)
    sent = datetime.utcnow() - timedelta(minutes=30)
    return create_notification(
        template=template,
        status=NOTIFICATION_SENDING,
        reference="ebms-message-1@ebms.notifynl.nl",
        created_at=sent,
        updated_at=sent,
    )


def _mock_core_client_for_events(mocker, events=(), *, list_side_effect=None, process_side_effect=None):
    mocker.patch("app.celery.messagebox_scheduled_tasks.EbmsAdapterClientConfig")
    mock_core_client = mocker.Mock()
    mock_core_client.__enter__ = mocker.Mock(return_value=mock_core_client)
    mock_core_client.__exit__ = mocker.Mock(return_value=False)
    if list_side_effect is not None:
        mock_core_client.list_unprocessed_message_events.side_effect = list_side_effect
    else:
        mock_core_client.list_unprocessed_message_events.return_value = list(events)
    mock_core_client.process_message_event.side_effect = process_side_effect
    mocker.patch("app.celery.messagebox_scheduled_tasks.EbmsCoreClient", return_value=mock_core_client)
    return mock_core_client


@pytest.mark.parametrize(
    "event_type, detailed_status_code",
    [
        (MessageEventType.FAILED, TECHNICAL_FAILURE_EBMS_DELIVERY_FAILED),
        (MessageEventType.EXPIRED, TECHNICAL_FAILURE_EBMS_EXPIRED),
    ],
)
def test_messagebox_check_sending_status_fails_notification_on_ebms_failure_event_and_queues_callback(
    mocker, sending_messagebox_notification, event_type, detailed_status_code
):
    mock_core_client = _mock_core_client_for_events(
        mocker, [MessageEvent(message_id="ebms-message-1@ebms.notifynl.nl", type=event_type)]
    )
    mock_callback = mocker.patch("app.messagebox.failures_nl.check_and_queue_callback_task")

    messagebox_check_sending_status()

    mock_core_client.list_unprocessed_message_events.assert_called_once_with(
        event_types=[MessageEventType.FAILED, MessageEventType.EXPIRED], max_nr=500
    )
    assert sending_messagebox_notification.status == NOTIFICATION_TECHNICAL_FAILURE
    assert sending_messagebox_notification.detailed_status_code == detailed_status_code
    # technical-failure is terminal for messagebox, so the BSN is no longer kept
    assert sending_messagebox_notification.to is None
    mock_callback.assert_called_once_with(sending_messagebox_notification)
    mock_core_client.process_message_event.assert_called_once_with("ebms-message-1@ebms.notifynl.nl")


def test_messagebox_check_sending_status_leaves_notifications_without_a_failure_event_alone(
    mocker, sending_messagebox_notification
):
    mock_core_client = _mock_core_client_for_events(mocker)
    mock_callback = mocker.patch("app.messagebox.failures_nl.check_and_queue_callback_task")

    messagebox_check_sending_status()

    assert sending_messagebox_notification.status == NOTIFICATION_SENDING
    mock_callback.assert_not_called()
    mock_core_client.process_message_event.assert_not_called()


@pytest.mark.parametrize(
    "event",
    [
        MessageEvent(message_id="ebms-message-unknown@ebms.notifynl.nl", type=MessageEventType.FAILED),
        # the event_types filter keeps these out; marked processed all the same if one comes through
        MessageEvent(message_id="ebms-message-1@ebms.notifynl.nl", type=MessageEventType.DELIVERED),
    ],
)
def test_messagebox_check_sending_status_logs_an_unmatched_event_once_and_marks_it_processed(
    mocker, sending_messagebox_notification, caplog, event
):
    mock_core_client = _mock_core_client_for_events(mocker, [event])
    mock_callback = mocker.patch("app.messagebox.failures_nl.check_and_queue_callback_task")

    with caplog.at_level("WARNING"):
        messagebox_check_sending_status()

    assert sending_messagebox_notification.status == NOTIFICATION_SENDING
    mock_callback.assert_not_called()
    mock_core_client.process_message_event.assert_called_once_with(event.message_id)
    assert len([r for r in caplog.records if "matches no messagebox notification" in r.message]) == 1


def test_messagebox_check_sending_status_never_overwrites_a_settled_notification(
    mocker, sending_messagebox_notification
):
    # Logius' result was processed before ebms-core's event was: the event is marked processed, nothing else.
    sending_messagebox_notification.status = NOTIFICATION_DELIVERED
    mock_core_client = _mock_core_client_for_events(
        mocker, [MessageEvent(message_id="ebms-message-1@ebms.notifynl.nl", type=MessageEventType.EXPIRED)]
    )
    mock_callback = mocker.patch("app.messagebox.failures_nl.check_and_queue_callback_task")

    messagebox_check_sending_status()

    assert sending_messagebox_notification.status == NOTIFICATION_DELIVERED
    mock_callback.assert_not_called()
    mock_core_client.process_message_event.assert_called_once_with("ebms-message-1@ebms.notifynl.nl")


def test_messagebox_check_sending_status_stops_when_an_event_cannot_be_marked_processed(
    mocker, sending_messagebox_notification, sample_messagebox_template_for_check
):
    other = create_notification(
        template=sample_messagebox_template_for_check,
        status=NOTIFICATION_SENDING,
        reference="ebms-message-2@ebms.notifynl.nl",
    )
    mock_core_client = _mock_core_client_for_events(
        mocker,
        [
            MessageEvent(message_id="ebms-message-1@ebms.notifynl.nl", type=MessageEventType.FAILED),
            MessageEvent(message_id="ebms-message-2@ebms.notifynl.nl", type=MessageEventType.FAILED),
        ],
        process_side_effect=EbmsConnectionError("unreachable"),
    )
    mocker.patch("app.messagebox.failures_nl.check_and_queue_callback_task")

    messagebox_check_sending_status()

    # the first is failed and comes back next run (failing it again is a no-op); the second waits for that run
    assert sending_messagebox_notification.status == NOTIFICATION_TECHNICAL_FAILURE
    assert other.status == NOTIFICATION_SENDING
    mock_core_client.process_message_event.assert_called_once_with("ebms-message-1@ebms.notifynl.nl")


def test_messagebox_check_sending_status_still_times_out_when_ebms_core_is_unreachable(
    mocker, sample_messagebox_template_for_check
):
    stuck = create_notification(
        template=sample_messagebox_template_for_check,
        status=NOTIFICATION_SENDING,
        created_at=datetime.utcnow() - timedelta(hours=73),
    )
    _mock_core_client_for_events(mocker, list_side_effect=EbmsConnectionError("unreachable"))
    mocker.patch("app.messagebox.failures_nl.check_and_queue_callback_task")

    messagebox_check_sending_status()

    assert stuck.status == NOTIFICATION_TECHNICAL_FAILURE
    assert stuck.detailed_status_code == TECHNICAL_FAILURE_NO_RESULT


def test_messagebox_check_sending_status_times_out_sending_after_72_hours_and_queues_callback(
    mocker, sample_messagebox_template_for_check
):
    now = datetime.utcnow()

    def sending(created_at, status=NOTIFICATION_SENDING):
        return create_notification(template=sample_messagebox_template_for_check, status=status, created_at=created_at)

    timed_out = sending(now - timedelta(hours=72, minutes=1))
    # no lower bound: notifications stuck since before this check existed are cleaned up too
    long_stuck = sending(now - timedelta(days=14))
    waiting = sending(now - timedelta(hours=71))
    settled = sending(now - timedelta(days=14), status=NOTIFICATION_DELIVERED)
    _mock_core_client_for_events(mocker)
    mock_callback = mocker.patch("app.messagebox.failures_nl.check_and_queue_callback_task")

    messagebox_check_sending_status()

    for notification in (timed_out, long_stuck):
        assert notification.status == NOTIFICATION_TECHNICAL_FAILURE
        assert notification.detailed_status_code == TECHNICAL_FAILURE_NO_RESULT
        assert notification.to is None
    assert waiting.status == NOTIFICATION_SENDING
    assert settled.status == NOTIFICATION_DELIVERED
    assert sorted(call.args[0].id for call in mock_callback.call_args_list) == sorted([timed_out.id, long_stuck.id])


def test_messagebox_check_sending_status_prefers_the_ebms_failure_over_the_timeout(
    mocker, sample_messagebox_template_for_check
):
    stuck = create_notification(
        template=sample_messagebox_template_for_check,
        status=NOTIFICATION_SENDING,
        reference="ebms-message-3@ebms.notifynl.nl",
        created_at=datetime.utcnow() - timedelta(days=5),
    )
    _mock_core_client_for_events(
        mocker, [MessageEvent(message_id="ebms-message-3@ebms.notifynl.nl", type=MessageEventType.EXPIRED)]
    )
    mock_callback = mocker.patch("app.messagebox.failures_nl.check_and_queue_callback_task")

    messagebox_check_sending_status()

    assert stuck.detailed_status_code == TECHNICAL_FAILURE_EBMS_EXPIRED
    mock_callback.assert_called_once_with(stuck)


@pytest.fixture
def sample_messagebox_template_for_check(sending_messagebox_notification):
    return get_messagebox_template(sending_messagebox_notification.service_id)


def _technical_failure(template, updated_at, *, detailed_status_code, key_type=KEY_TYPE_NORMAL):
    notification = create_notification(
        template=template,
        status=NOTIFICATION_TECHNICAL_FAILURE,
        key_type=key_type,
        created_at=updated_at - timedelta(minutes=10),
        updated_at=updated_at,
    )
    # set together: updated_at's onupdate would otherwise move it to "now" when detailed_status_code is saved
    notification.detailed_status_code = detailed_status_code
    notification.updated_at = updated_at
    return notification


@freeze_time("2026-11-27 12:00:30")
def test_messagebox_alert_technical_failures_alerts_once_on_last_hours_failures(mocker, messagebox_notification):
    template = messagebox_notification.template
    rejected = _technical_failure(
        template, datetime(2026, 11, 27, 11, 30), detailed_status_code=TECHNICAL_FAILURE_SEND_REJECTED
    )
    expired = _technical_failure(
        template, datetime(2026, 11, 27, 11, 0), detailed_status_code=TECHNICAL_FAILURE_EBMS_EXPIRED
    )
    team = _technical_failure(
        template,
        datetime(2026, 11, 27, 11, 59, 59),
        detailed_status_code=TECHNICAL_FAILURE_SEND_REJECTED,
        key_type=KEY_TYPE_TEAM,
    )
    # previous hour's window, already reported by the run at 11:00
    _technical_failure(
        template, datetime(2026, 11, 27, 10, 59, 59), detailed_status_code=TECHNICAL_FAILURE_EBMS_DELIVERY_FAILED
    )
    # this hour's window, reported by the run at 13:00
    _technical_failure(
        template, datetime(2026, 11, 27, 12, 0), detailed_status_code=TECHNICAL_FAILURE_EBMS_DELIVERY_FAILED
    )
    mocker.patch.dict(messagebox_scheduled_tasks.current_app.config, {"SEND_ZENDESK_ALERTS_ENABLED": True})
    mock_zendesk = mocker.patch("app.celery.messagebox_scheduled_tasks.zendesk_client.send_ticket_to_zendesk")

    messagebox_alert_technical_failures()

    mock_zendesk.assert_called_once()
    ticket = mock_zendesk.call_args[0][0]
    assert ticket.subject == "[test] Messagebox notifications in technical-failure"
    assert "between 2026-11-27 11:00 and 12:00 UTC" in ticket.message
    assert f"By cause: {{'{TECHNICAL_FAILURE_EBMS_EXPIRED}': 1, '{TECHNICAL_FAILURE_SEND_REJECTED}': 2}}" in (
        ticket.message
    )
    assert "'unknown' means Logius answered with a status Notify doesn't recognise" in ticket.message
    assert "messagebox-no-result got no result from Logius within 72 hours" in ticket.message
    assert f"Notifications: {sorted(str(n.id) for n in (rejected, expired, team))}" in ticket.message
    assert f"sent with a team key to Logius pre-production: {[str(team.id)]}" in ticket.message


@freeze_time("2026-11-27 12:00:30")
def test_messagebox_alert_technical_failures_names_no_team_keys_when_there_are_none(mocker, messagebox_notification):
    _technical_failure(
        messagebox_notification.template,
        datetime(2026, 11, 27, 11, 30),
        detailed_status_code=TECHNICAL_FAILURE_SEND_REJECTED,
    )
    mocker.patch.dict(messagebox_scheduled_tasks.current_app.config, {"SEND_ZENDESK_ALERTS_ENABLED": True})
    mock_zendesk = mocker.patch("app.celery.messagebox_scheduled_tasks.zendesk_client.send_ticket_to_zendesk")

    messagebox_alert_technical_failures()

    assert "team key" not in mock_zendesk.call_args[0][0].message


@freeze_time("2026-11-27 12:00:30")
def test_messagebox_alert_technical_failures_logs_without_zendesk(mocker, messagebox_notification, caplog):
    _technical_failure(
        messagebox_notification.template,
        datetime(2026, 11, 27, 11, 30),
        detailed_status_code=TECHNICAL_FAILURE_SEND_REJECTED,
    )
    mocker.patch.dict(messagebox_scheduled_tasks.current_app.config, {"SEND_ZENDESK_ALERTS_ENABLED": False})
    mock_zendesk = mocker.patch("app.celery.messagebox_scheduled_tasks.zendesk_client.send_ticket_to_zendesk")

    with caplog.at_level("ERROR"):
        messagebox_alert_technical_failures()

    mock_zendesk.assert_not_called()
    assert [r for r in caplog.records if r.message == "Messagebox notifications in technical-failure"]


@freeze_time("2026-11-27 12:00:30")
def test_messagebox_alert_technical_failures_sends_nothing_without_failures(mocker, messagebox_notification):
    mocker.patch.dict(messagebox_scheduled_tasks.current_app.config, {"SEND_ZENDESK_ALERTS_ENABLED": True})
    mock_zendesk = mocker.patch("app.celery.messagebox_scheduled_tasks.zendesk_client.send_ticket_to_zendesk")

    messagebox_alert_technical_failures()

    mock_zendesk.assert_not_called()


@freeze_time("2026-11-27 12:00:30")
def test_messagebox_alert_technical_failures_names_a_sample_of_many_failures(mocker, messagebox_notification, caplog):
    mocker.patch.object(messagebox_scheduled_tasks, "MESSAGEBOX_TECHNICAL_FAILURE_ALERT_MAX_IDS", 2)
    failed = [
        _technical_failure(
            messagebox_notification.template,
            datetime(2026, 11, 27, 11, minute),
            detailed_status_code=TECHNICAL_FAILURE_EBMS_DELIVERY_FAILED,
            key_type=KEY_TYPE_TEAM,
        )
        for minute in (10, 20, 30)
    ]
    mocker.patch.dict(messagebox_scheduled_tasks.current_app.config, {"SEND_ZENDESK_ALERTS_ENABLED": True})
    mock_zendesk = mocker.patch("app.celery.messagebox_scheduled_tasks.zendesk_client.send_ticket_to_zendesk")

    with caplog.at_level("ERROR"):
        messagebox_alert_technical_failures()

    sample = sorted(str(n.id) for n in failed)[:2]
    message = mock_zendesk.call_args[0][0].message
    assert message.startswith("3 messagebox notifications moved to technical-failure")
    assert f"Notifications: {sample} (first 2 of 3)" in message
    assert f"Logius pre-production: {sample} (first 2 of 3)" in message
    (record,) = [r for r in caplog.records if r.message == "Messagebox notifications in technical-failure"]
    assert record.number_of_notifications == 3
    assert record.notification_ids == sample


@freeze_time("2026-11-27 12:00:30")
def test_check_if_messagebox_still_pending_leaves_technical_failures_to_their_own_alert(
    mocker, messagebox_notification
):
    _technical_failure(
        messagebox_notification.template,
        datetime(2026, 11, 27, 11, 30),
        detailed_status_code=TECHNICAL_FAILURE_SEND_REJECTED,
    )
    mocker.patch.dict(messagebox_scheduled_tasks.current_app.config, {"SEND_ZENDESK_ALERTS_ENABLED": True})
    mock_zendesk = mocker.patch("app.celery.messagebox_scheduled_tasks.zendesk_client.send_ticket_to_zendesk")

    check_if_messagebox_still_pending()

    mock_zendesk.assert_not_called()
