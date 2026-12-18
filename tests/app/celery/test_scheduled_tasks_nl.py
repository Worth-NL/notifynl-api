from collections import deque
from datetime import datetime, timedelta
from unittest import mock
from unittest.mock import ANY, call

import pytest
from freezegun import freeze_time
from notifications_utils.clients.zendesk.zendesk_client import (
    NotifySupportTicket,
    NotifyTicketType,
)
from notifications_utils.testing.comparisons import RestrictedAny
from opentelemetry.metrics import Observation
from redis.exceptions import RedisError

from app import redis_store
from app.celery.letters_pdf_tasks import get_pdf_for_templated_letter
from app.celery.provider_tasks import deliver_email, deliver_sms
from app.celery.scheduled_tasks import (
    SMS_SLOW_DELIVERY_BANDS,
    check_if_letters_still_pending_virus_check,
    generate_sms_delivery_stats,
    switch_current_sms_provider_on_slow_delivery,
)
from app.celery.scheduled_tasks_nl import (
    MAX_CONSECUTIVE_ENQUEUE_FAILURES,
    REPLAY_INTERVAL_SECONDS,
    replay_created_notifications_nl,
)
from app.config import QueueNames, TaskNames, TaskNamesNL
from app.constants import (
    KEY_TYPE_TEST,
    NOTIFICATION_DELIVERED,
    NOTIFICATION_PENDING_VIRUS_CHECK,
)
from app.dao.notifications_dao import BandedSlowProviderDeliveryReport, SlowProviderDeliveryReport
from app.models import Notification, ProviderDetails
from tests.app.db import (
    create_notification,
    create_template,
)
from tests.conftest import _with_message_group_id, set_config


@freeze_time("2019-05-30 14:00:00")
def test_check_if_letters_still_pending_virus_check_raises_zendesk_if_files_cant_be_found(
    sample_letter_template, mocker
):
    mock_file_exists = mocker.patch("app.aws.s3.file_exists", return_value=False)
    mocker.patch("app.celery.scheduled_tasks.get_letter_attachment_keys", return_value=[])
    mock_create_ticket = mocker.spy(NotifySupportTicket, "__init__")
    mock_celery = mocker.patch("app.celery.scheduled_tasks.notify_celery.send_task")
    mock_send_ticket_to_zendesk = mocker.patch(
        "app.celery.scheduled_tasks.zendesk_client.send_ticket_to_zendesk",
        autospec=True,
    )

    create_notification(
        template=sample_letter_template,
        status=NOTIFICATION_PENDING_VIRUS_CHECK,
        created_at=datetime.utcnow() - timedelta(seconds=900),
        reference="ignore as still has time",
    )
    create_notification(
        template=sample_letter_template,
        status=NOTIFICATION_DELIVERED,
        created_at=datetime.utcnow() - timedelta(seconds=1000),
        reference="ignore as status in delivered",
    )
    notification_1 = create_notification(
        template=sample_letter_template,
        status=NOTIFICATION_PENDING_VIRUS_CHECK,
        created_at=datetime.utcnow() - timedelta(seconds=901),
        reference="one",
    )
    notification_2 = create_notification(
        template=sample_letter_template,
        status=NOTIFICATION_PENDING_VIRUS_CHECK,
        created_at=datetime.utcnow() - timedelta(seconds=1000),
        reference="two",
    )

    check_if_letters_still_pending_virus_check()

    assert mock_file_exists.call_count == 2
    mock_file_exists.assert_has_calls(
        [
            call("test-letters-scan", "NOTIFY.ONE.D.1.C.20190530134459.PDF"),
            call("test-letters-scan", "NOTIFY.TWO.D.1.C.20190530134320.PDF"),
        ],
        any_order=True,
    )
    assert mock_celery.called is False

    mock_create_ticket.assert_called_once_with(
        ANY,
        subject="[test] Letters still pending virus check",
        message=ANY,
        ticket_type="task",
        notify_ticket_type=NotifyTicketType.TECHNICAL,
        notify_task_type="notify_task_letters_pending_scan",
    )
    assert "2 precompiled letters have been pending-virus-check" in mock_create_ticket.call_args.kwargs["message"]
    assert f"{(str(notification_1.id), notification_1.reference)}" in mock_create_ticket.call_args.kwargs["message"]
    assert f"{(str(notification_2.id), notification_2.reference)}" in mock_create_ticket.call_args.kwargs["message"]
    mock_send_ticket_to_zendesk.assert_called_once()


@freeze_time("2019-05-30 14:00:00")
def test_check_if_letters_still_pending_virus_check_restarts_scan_for_stuck_letters(mocker, sample_letter_template):
    mock_file_exists = mocker.patch("app.aws.s3.file_exists", return_value=True)
    mock_create_ticket = mocker.spy(NotifySupportTicket, "__init__")
    mock_celery = mocker.patch("app.celery.scheduled_tasks.notify_celery.send_task")

    create_notification(
        template=sample_letter_template,
        status=NOTIFICATION_PENDING_VIRUS_CHECK,
        created_at=datetime.utcnow() - timedelta(minutes=15, seconds=1),
        reference="one",
    )
    create_notification(
        template=sample_letter_template,
        status=NOTIFICATION_PENDING_VIRUS_CHECK,
        created_at=datetime.utcnow() - timedelta(minutes=14, seconds=59),
        reference="still has time to send",
    )
    create_notification(
        template=sample_letter_template,
        status=NOTIFICATION_PENDING_VIRUS_CHECK,
        created_at=datetime.utcnow() - timedelta(minutes=30, seconds=1),
        reference="too old for us to bother with",
    )
    expected_filename = "NOTIFY.ONE.D.1.C.20190530134459.PDF"

    check_if_letters_still_pending_virus_check()

    mock_file_exists.assert_called_once_with("test-letters-scan", expected_filename)

    mock_celery.assert_called_once_with(
        name=TaskNames.SCAN_FILE,
        kwargs={"filename": expected_filename},
        queue=QueueNames.ANTIVIRUS,
        MessageGroupId=str(sample_letter_template.service_id),
    )

    assert mock_create_ticket.called is False


@freeze_time("2019-05-30 14:00:00")
def test_check_if_letters_still_pending_virus_check_restarts_scan_for_stuck_letter_attachments(
    mocker, sample_letter_template
):
    # generate_letter_pdf_filename is mocked out here (rather than exercised for real) to
    # sidestep postage resolution: this test only covers the ad-hoc attachments branch.
    mocker.patch("app.celery.scheduled_tasks.generate_letter_pdf_filename", return_value="LETTER.PDF")
    mocker.patch("app.aws.s3.file_exists", return_value=False)
    mock_create_ticket = mocker.spy(NotifySupportTicket, "__init__")
    mock_celery = mocker.patch("app.celery.scheduled_tasks.notify_celery.send_task")
    mocker.patch("app.celery.scheduled_tasks.zendesk_client.send_ticket_to_zendesk", autospec=True)

    stuck_with_attachments = create_notification(
        template=sample_letter_template,
        status=NOTIFICATION_PENDING_VIRUS_CHECK,
        created_at=datetime.utcnow() - timedelta(minutes=15, seconds=1),
        reference="has-attachments",
    )
    stuck_without_attachments = create_notification(
        template=sample_letter_template,
        status=NOTIFICATION_PENDING_VIRUS_CHECK,
        created_at=datetime.utcnow() - timedelta(minutes=15, seconds=1),
        reference="no-attachments",
    )

    def fake_get_letter_attachment_keys(notification_id):
        if str(notification_id) == str(stuck_with_attachments.id):
            return [f"{notification_id}/attachment-1.pdf"]
        return []

    mocker.patch("app.celery.scheduled_tasks.get_letter_attachment_keys", side_effect=fake_get_letter_attachment_keys)

    check_if_letters_still_pending_virus_check()

    mock_celery.assert_called_once_with(
        name=TaskNamesNL.SCAN_LETTER_ATTACHMENTS,
        kwargs={"notification_id": str(stuck_with_attachments.id)},
        queue=QueueNames.ANTIVIRUS,
    )
    # the notification with no ad-hoc attachments still falls through to the Zendesk alert,
    # not an auto-retry - only stuck_with_attachments.id got a SCAN_LETTER_ATTACHMENTS redispatch
    assert mock_create_ticket.called is True
    assert str(stuck_without_attachments.id) in mock_create_ticket.call_args.kwargs["message"]


def _observation_key(obs):
    return tuple(sorted(str(x) for x in obs.attributes.items())) if obs.attributes else ()


# Twin of the upstream test: NotifyNL also has Spryng (the priority provider in tests), MMG is inactive and
# Firetext supports international SMS.
@pytest.mark.parametrize(
    "slow_delivery_config_option, expect_check_slow_delivery",
    (
        (
            False,
            False,
        ),
        (
            True,
            True,
        ),
    ),
)
def test_generate_sms_delivery_stats(
    slow_delivery_config_option, expect_check_slow_delivery, notify_api, mocker, restore_provider_details
):
    # The provider metrics report the rows as they are. restore_provider_details gives them the priorities asserted
    # below and puts the rows back afterwards, which leaves updated_at to set here.
    ProviderDetails.query.filter(ProviderDetails.notification_type == "sms").update(
        {"updated_at": datetime(2016, 1, 1)}
    )

    mock_undelivered_notification_age_metric_deque = deque()
    mocker.patch(
        "app.metrics.notification._undelivered_notification_age_next_observations_deque",
        new=mock_undelivered_notification_age_metric_deque,
    )
    mock_sms_not_delivered_within_metric_deque = deque()
    mocker.patch(
        "app.metrics.provider._sms_legacy_not_delivered_within_next_observations_deque",
        new=mock_sms_not_delivered_within_metric_deque,
    )
    mock_sms_banded_not_delivered_within_metric_deque = deque()
    mocker.patch(
        "app.metrics.provider._sms_banded_not_delivered_within_next_observations_deque",
        new=mock_sms_banded_not_delivered_within_metric_deque,
    )
    mock_sms_banded_not_delivered_within_absolute_metric_deque = deque()
    mocker.patch(
        "app.metrics.provider._sms_banded_not_delivered_within_absolute_next_observations_deque",
        new=mock_sms_banded_not_delivered_within_absolute_metric_deque,
    )
    mock_sms_banded_not_delivered_within_total_metric_deque = deque()
    mocker.patch(
        "app.metrics.provider._sms_banded_not_delivered_within_total_next_observations_deque",
        new=mock_sms_banded_not_delivered_within_total_metric_deque,
    )
    mock_priority_metric_deque = deque()
    mocker.patch("app.metrics.provider._priority_next_observations_deque", new=mock_priority_metric_deque)
    mock_updated_at_metric_deque = deque()
    mocker.patch("app.metrics.provider._updated_at_next_observations_deque", new=mock_updated_at_metric_deque)
    mock_info_metric_deque = deque()
    mocker.patch("app.metrics.provider._info_next_observations_deque", new=mock_info_metric_deque)

    mock_get_recent_undelivered_notification_ages = mocker.patch(
        "app.celery.scheduled_tasks.get_recent_undelivered_notification_ages",
        return_value={
            ("mmg", "sms", "normal"): tuple(range(3)),
            ("mmg", "sms", "test"): tuple(range(6, 3, -1)),
            ("firetext", "sms", "normal"): tuple(range(10, 13)),
            ("ses", "email", "normal"): tuple(range(20, 23)),
        },
    )
    # reduce the volume of args/output we need to mock
    mocker.patch(
        "app.celery.scheduled_tasks.UNDELIVERED_NOTIFICATION_AGE_HISTOGRAM_BUCKETS",
        [20, 30, 40],
    )

    slow_delivery_reports = [
        SlowProviderDeliveryReport(provider="mmg", slow_ratio=0.4, slow_notifications=40, total_notifications=100),
        SlowProviderDeliveryReport(provider="firetext", slow_ratio=0.8, slow_notifications=80, total_notifications=100),
    ]
    mock_get_slow_text_message_delivery_reports_by_provider = mocker.patch(
        "app.celery.scheduled_tasks.get_slow_text_message_delivery_reports_by_provider",
        return_value=slow_delivery_reports,
    )

    banded_slow_delivery_reports = {
        "mmg": (
            BandedSlowProviderDeliveryReport(
                provider="mmg",
                slow_ratio=0.4,
                slow_notifications=40,
                total_notifications=100,
                sent_after_ago=timedelta(seconds=120),
                delivered_within=timedelta(seconds=60),
            ),
            BandedSlowProviderDeliveryReport(
                provider="mmg",
                slow_ratio=0.45,
                slow_notifications=45,
                total_notifications=100,
                sent_after_ago=timedelta(seconds=240),
                delivered_within=timedelta(seconds=120),
            ),
        ),
        "firetext": (
            BandedSlowProviderDeliveryReport(
                provider="firetext",
                slow_ratio=0.8,
                slow_notifications=80,
                total_notifications=100,
                sent_after_ago=timedelta(seconds=120),
                delivered_within=timedelta(seconds=60),
            ),
            BandedSlowProviderDeliveryReport(
                provider="firetext",
                slow_ratio=0.85,
                slow_notifications=85,
                total_notifications=100,
                sent_after_ago=timedelta(seconds=240),
                delivered_within=timedelta(seconds=120),
            ),
        ),
    }
    mock_get_banded_slow_text_message_delivery_reports_by_provider = mocker.patch(
        "app.celery.scheduled_tasks.get_banded_slow_text_message_delivery_reports_by_provider",
        return_value=banded_slow_delivery_reports,
    )

    mock_check_slow_delivery = mocker.patch(
        "app.celery.scheduled_tasks._check_slow_text_message_delivery_reports_and_raise_error_if_needed"
    )

    with set_config(notify_api, "CHECK_SLOW_TEXT_MESSAGE_DELIVERY", slow_delivery_config_option):
        generate_sms_delivery_stats()

    assert mock_get_recent_undelivered_notification_ages.call_args_list == [
        call((timedelta(seconds=20), timedelta(seconds=30), timedelta(seconds=40)), session=mock.ANY)
    ]

    assert mock_get_slow_text_message_delivery_reports_by_provider.call_args_list == [
        call(created_within_minutes=15, delivered_within_minutes=1),
        call(created_within_minutes=15, delivered_within_minutes=5),
        call(created_within_minutes=15, delivered_within_minutes=10),
    ]

    assert mock_get_banded_slow_text_message_delivery_reports_by_provider.call_args_list == [
        call(
            (
                (timedelta(seconds=30), timedelta(seconds=60)),
                (timedelta(seconds=60), timedelta(seconds=120)),
                (timedelta(seconds=120), timedelta(seconds=240)),
                (timedelta(seconds=240), timedelta(seconds=480)),
                (timedelta(seconds=480), timedelta(seconds=960)),
            ),
            session=mock.ANY,
        )
    ]

    assert mock_check_slow_delivery.call_args_list == (
        [call(slow_delivery_reports)] if expect_check_slow_delivery else []
    )

    # normalizing order of following Observations using _observation_key

    assert sorted(mock_undelivered_notification_age_metric_deque, key=_observation_key) == sorted(
        (
            Observation(
                20,
                {
                    "key.type": "normal",
                    "notification.type": "email",
                    "provider.name": "ses",
                    "time_window.evaluation": 40.0,
                    "le": 20.0,
                },
            ),
            Observation(
                10,
                {
                    "key.type": "normal",
                    "notification.type": "sms",
                    "provider.name": "firetext",
                    "time_window.evaluation": 40.0,
                    "le": 20.0,
                },
            ),
            Observation(
                0,
                {
                    "key.type": "normal",
                    "notification.type": "sms",
                    "provider.name": "mmg",
                    "time_window.evaluation": 40.0,
                    "le": 20.0,
                },
            ),
            Observation(
                21,
                {
                    "key.type": "normal",
                    "notification.type": "email",
                    "provider.name": "ses",
                    "time_window.evaluation": 40.0,
                    "le": 30.0,
                },
            ),
            Observation(
                11,
                {
                    "key.type": "normal",
                    "notification.type": "sms",
                    "provider.name": "firetext",
                    "time_window.evaluation": 40.0,
                    "le": 30.0,
                },
            ),
            Observation(
                1,
                {
                    "key.type": "normal",
                    "notification.type": "sms",
                    "provider.name": "mmg",
                    "time_window.evaluation": 40.0,
                    "le": 30.0,
                },
            ),
            Observation(
                22,
                {
                    "key.type": "normal",
                    "notification.type": "email",
                    "provider.name": "ses",
                    "time_window.evaluation": 40.0,
                    "le": 40.0,
                },
            ),
            Observation(
                12,
                {
                    "key.type": "normal",
                    "notification.type": "sms",
                    "provider.name": "firetext",
                    "time_window.evaluation": 40.0,
                    "le": 40.0,
                },
            ),
            Observation(
                2,
                {
                    "key.type": "normal",
                    "notification.type": "sms",
                    "provider.name": "mmg",
                    "time_window.evaluation": 40.0,
                    "le": 40.0,
                },
            ),
            Observation(
                6,
                {
                    "key.type": "test",
                    "notification.type": "sms",
                    "provider.name": "mmg",
                    "time_window.evaluation": 40.0,
                    "le": 20.0,
                },
            ),
            Observation(
                5,
                {
                    "key.type": "test",
                    "notification.type": "sms",
                    "provider.name": "mmg",
                    "time_window.evaluation": 40.0,
                    "le": 30.0,
                },
            ),
            Observation(
                4,
                {
                    "key.type": "test",
                    "notification.type": "sms",
                    "provider.name": "mmg",
                    "time_window.evaluation": 40.0,
                    "le": 40.0,
                },
            ),
        ),
        key=_observation_key,
    )

    assert sorted(mock_sms_not_delivered_within_metric_deque, key=_observation_key) == sorted(
        (
            Observation(0.4, {"provider.name": "mmg", "time_window.evaluation": 900, "time_window.delivery": 60}),
            Observation(0.8, {"provider.name": "firetext", "time_window.evaluation": 900, "time_window.delivery": 60}),
            Observation(0.4, {"provider.name": "mmg", "time_window.evaluation": 900, "time_window.delivery": 300}),
            Observation(0.8, {"provider.name": "firetext", "time_window.evaluation": 900, "time_window.delivery": 300}),
            Observation(0.4, {"provider.name": "mmg", "time_window.evaluation": 900, "time_window.delivery": 600}),
            Observation(0.8, {"provider.name": "firetext", "time_window.evaluation": 900, "time_window.delivery": 600}),
        ),
        key=_observation_key,
    )

    assert sorted(mock_sms_banded_not_delivered_within_metric_deque, key=_observation_key) == sorted(
        (
            Observation(
                0.8,
                {
                    "provider.name": "firetext",
                    "time_window.evaluation": 60.0,
                    "time_window.delivery": 60.0,
                    "time_window.delay": 60.0,
                },
            ),
            Observation(
                0.85,
                {
                    "provider.name": "firetext",
                    "time_window.evaluation": 120.0,
                    "time_window.delivery": 120.0,
                    "time_window.delay": 120.0,
                },
            ),
            Observation(
                0.4,
                {
                    "provider.name": "mmg",
                    "time_window.evaluation": 60.0,
                    "time_window.delivery": 60.0,
                    "time_window.delay": 60.0,
                },
            ),
            Observation(
                0.45,
                {
                    "provider.name": "mmg",
                    "time_window.evaluation": 120.0,
                    "time_window.delivery": 120.0,
                    "time_window.delay": 120.0,
                },
            ),
        ),
        key=_observation_key,
    )

    assert sorted(mock_sms_banded_not_delivered_within_absolute_metric_deque, key=_observation_key) == sorted(
        (
            Observation(
                80,
                {
                    "provider.name": "firetext",
                    "time_window.evaluation": 60.0,
                    "time_window.delivery": 60.0,
                    "time_window.delay": 60.0,
                },
            ),
            Observation(
                85,
                {
                    "provider.name": "firetext",
                    "time_window.evaluation": 120.0,
                    "time_window.delivery": 120.0,
                    "time_window.delay": 120.0,
                },
            ),
            Observation(
                40,
                {
                    "provider.name": "mmg",
                    "time_window.evaluation": 60.0,
                    "time_window.delivery": 60.0,
                    "time_window.delay": 60.0,
                },
            ),
            Observation(
                45,
                {
                    "provider.name": "mmg",
                    "time_window.evaluation": 120.0,
                    "time_window.delivery": 120.0,
                    "time_window.delay": 120.0,
                },
            ),
        ),
        key=_observation_key,
    )

    assert sorted(mock_sms_banded_not_delivered_within_total_metric_deque, key=_observation_key) == sorted(
        (
            Observation(
                100,
                {
                    "provider.name": "firetext",
                    "time_window.evaluation": 60.0,
                    "time_window.delivery": 60.0,
                    "time_window.delay": 60.0,
                },
            ),
            Observation(
                100,
                {
                    "provider.name": "firetext",
                    "time_window.evaluation": 120.0,
                    "time_window.delivery": 120.0,
                    "time_window.delay": 120.0,
                },
            ),
            Observation(
                100,
                {
                    "provider.name": "mmg",
                    "time_window.evaluation": 60.0,
                    "time_window.delivery": 60.0,
                    "time_window.delay": 60.0,
                },
            ),
            Observation(
                100,
                {
                    "provider.name": "mmg",
                    "time_window.evaluation": 120.0,
                    "time_window.delivery": 120.0,
                    "time_window.delay": 120.0,
                },
            ),
        ),
        key=_observation_key,
    )

    assert sorted(mock_priority_metric_deque, key=_observation_key) == sorted(
        (
            Observation(0, {"provider.name": "firetext"}),
            Observation(0, {"provider.name": "mmg"}),
            Observation(100, {"provider.name": "spryng"}),
        ),
        key=_observation_key,
    )

    assert sorted(mock_updated_at_metric_deque, key=_observation_key) == sorted(
        (
            Observation(RestrictedAny(lambda x: x < datetime.utcnow().timestamp()), {"provider.name": "firetext"}),
            Observation(RestrictedAny(lambda x: x < datetime.utcnow().timestamp()), {"provider.name": "mmg"}),
            Observation(RestrictedAny(lambda x: x < datetime.utcnow().timestamp()), {"provider.name": "spryng"}),
        ),
        key=_observation_key,
    )

    assert sorted(mock_info_metric_deque, key=_observation_key) == sorted(
        (
            Observation(
                1,
                {
                    "provider.name": "firetext",
                    "provider.active": True,
                    "provider.supports_international": True,
                    "notification.type": "sms",
                },
            ),
            Observation(
                1,
                {
                    "provider.name": "mmg",
                    "provider.active": False,
                    "provider.supports_international": True,
                    "notification.type": "sms",
                },
            ),
            Observation(
                1,
                {
                    "provider.name": "spryng",
                    "provider.active": True,
                    "provider.supports_international": True,
                    "notification.type": "sms",
                },
            ),
        ),
        key=_observation_key,
    )


# The migrations leave updated_at empty until something changes the provider
def test_generate_sms_delivery_stats_reports_no_updated_at_for_a_provider_never_updated(
    notify_api, mocker, restore_provider_details
):
    ProviderDetails.query.filter(ProviderDetails.notification_type == "sms").update(
        {"updated_at": datetime(2016, 1, 1)}
    )
    ProviderDetails.query.filter(ProviderDetails.identifier == "firetext").update({"updated_at": None})
    updated_at_metric = deque()
    mocker.patch("app.metrics.provider._updated_at_next_observations_deque", new=updated_at_metric)
    info_metric = deque()
    mocker.patch("app.metrics.provider._info_next_observations_deque", new=info_metric)

    generate_sms_delivery_stats()

    assert sorted(o.attributes["provider.name"] for o in updated_at_metric) == ["mmg", "spryng"]
    # the providers after the one without a date are still reported
    assert sorted(o.attributes["provider.name"] for o in info_metric) == ["firetext", "mmg", "spryng"]


def _banded_reports(provider_name, slow_ratios):
    """One report per band of SMS_SLOW_DELIVERY_BANDS, shortest band first, with the given slow ratios."""
    return tuple(
        BandedSlowProviderDeliveryReport(
            provider=provider_name,
            slow_ratio=slow_ratio,
            slow_notifications=round(slow_ratio * 100),
            total_notifications=100,
            sent_after_ago=sent_after_ago,
            delivered_within=delivered_within,
        )
        for slow_ratio, (delivered_within, sent_after_ago) in zip(
            slow_ratios, sorted(SMS_SLOW_DELIVERY_BANDS), strict=True
        )
    )


def _run_switch_task(mocker, spryng_ratios, firetext_ratios):
    mocker.patch(
        "app.celery.scheduled_tasks.get_banded_slow_text_message_delivery_reports_by_provider",
        return_value={
            "spryng": _banded_reports("spryng", spryng_ratios),
            "firetext": _banded_reports("firetext", firetext_ratios),
        },
    )
    mock_reduce_priority = mocker.patch("app.celery.scheduled_tasks.dao_reduce_sms_provider_priority")
    weighted_metric_deque = deque()
    mocker.patch(
        "app.metrics.provider._sms_banded_not_delivered_within_weighted_next_observations_deque",
        new=weighted_metric_deque,
    )

    assert switch_current_sms_provider_on_slow_delivery() is None

    return mock_reduce_priority.mock_calls, tuple(weighted_metric_deque)


@pytest.mark.parametrize(
    "spryng_ratios, firetext_ratios, expected_slow_providers",
    (
        # nothing is slow
        ((0, 0, 0, 0, 0), (0, 0, 0, 0, 0), []),
        # the 4 minute band is at the threshold
        ((0, 0, 0, 0.15, 0), (0, 0, 0, 0, 0), ["spryng"]),
        # the 4 minute band is just under the threshold
        ((0, 0, 0, 0.149, 0), (0, 0, 0, 0, 0), []),
        # messages that are late after 30 seconds to 2 minutes do not count, upstream would switch here
        ((1.0, 1.0, 1.0, 0, 0), (0, 0, 0, 0, 0), []),
        # the 8 minute band does not decide on its own
        ((0, 0, 0, 0, 1.0), (0, 0, 0, 0, 0), []),
        # a provider that is slow while the other is not is reduced, whichever it is
        ((0, 0, 0, 0, 0), (0, 0, 0, 0.3, 0), ["firetext"]),
        # when both are slow nothing changes
        ((0, 0, 0, 0.5, 0), (0, 0, 0, 0.3, 0), []),
    ),
)
def test_switch_current_sms_provider_on_slow_delivery_decides_on_the_four_minute_band(
    spryng_ratios, firetext_ratios, expected_slow_providers, mocker
):
    reduce_priority_calls, weighted_metric = _run_switch_task(mocker, spryng_ratios, firetext_ratios)

    assert reduce_priority_calls == [
        call(name, time_threshold=timedelta(seconds=300)) for name in expected_slow_providers
    ]
    # the weighted value is the 4 minute band's ratio, the other bands have no weight
    assert weighted_metric == (
        Observation(pytest.approx(spryng_ratios[3]), {"provider.name": "spryng"}),
        Observation(pytest.approx(firetext_ratios[3]), {"provider.name": "firetext"}),
    )


@pytest.fixture
def upstream_slow_delivery_rule(mocker):
    """Upstream's equal weights and threshold, so the tests of how the weights work do not depend on NL's."""
    mocker.patch("app.celery.scheduled_tasks.SMS_SLOW_DELIVERY_THRESHOLD", new=0.2)
    return dict.fromkeys(SMS_SLOW_DELIVERY_BANDS, 1.0)


def test_switch_current_sms_provider_on_slow_delivery_altered_weights(upstream_slow_delivery_rule, mocker):
    weights = upstream_slow_delivery_rule
    weights[(timedelta(seconds=120), timedelta(seconds=240))] = 0.01
    weights[(timedelta(seconds=240), timedelta(seconds=480))] = 100.0
    mocker.patch("app.celery.scheduled_tasks.SMS_SLOW_DELIVERY_BANDS", new=weights)

    reduce_priority_calls, weighted_metric = _run_switch_task(
        mocker, (0.6, 0.06, 0.8, 0.0, 0.5), (0.1, 0.2, 0.05, 0.25, 0.0)
    )

    assert weighted_metric == (
        Observation(pytest.approx(0.0113387), {"provider.name": "spryng"}),
        Observation(pytest.approx(0.2456121), {"provider.name": "firetext"}),
    )
    # the heavy 4 minute band flips the outcome that equal weights would give
    assert reduce_priority_calls == [call("firetext", time_threshold=timedelta(seconds=300))]


@pytest.mark.parametrize("scale_weights", (False, True))
def test_switch_current_sms_provider_on_slow_delivery_scaled_weights(
    scale_weights, upstream_slow_delivery_rule, mocker
):
    scale = 10 if scale_weights else 1
    mocker.patch(
        "app.celery.scheduled_tasks.SMS_SLOW_DELIVERY_BANDS",
        new={band: weight * scale for band, weight in upstream_slow_delivery_rule.items()},
    )

    reduce_priority_calls, weighted_metric = _run_switch_task(
        mocker, (0.6, 0.06, 0.8, 0.0, 0.5), (0.1, 0.2, 0.05, 0.25, 0.0)
    )

    # the same result whether the weights are scaled or not
    assert weighted_metric == (
        Observation(pytest.approx(0.392), {"provider.name": "spryng"}),
        Observation(pytest.approx(0.12), {"provider.name": "firetext"}),
    )
    assert reduce_priority_calls == [call("spryng", time_threshold=timedelta(seconds=300))]


class FakeRedis:
    """The raw redis client calls the NL replay makes: SET with EX/NX, and DEL."""

    def __init__(self):
        self.keys = {}
        self.expiry = {}

    def set(self, key, value, ex=None, nx=False):
        if nx and key in self.keys:
            return None
        self.keys[key] = value
        self.expiry[key] = ex
        return True

    def delete(self, key):
        self.keys.pop(key, None)


@pytest.fixture
def replay_redis(mocker):
    fake = FakeRedis()
    mocker.patch.object(redis_store, "active", True)
    mocker.patch.object(redis_store, "redis_store", fake)
    return fake


@pytest.fixture
def old_created_notifications(sample_service):
    older_than = timedelta(hours=1, minutes=15)
    sms_template = create_template(service=sample_service, template_type="sms")
    email_template = create_template(service=sample_service, template_type="email")
    old_sms = create_notification(template=sms_template, created_at=datetime.utcnow() - older_than, status="created")
    old_email = create_notification(
        template=email_template, created_at=datetime.utcnow() - older_than, status="created"
    )
    # not to be re-sent: already sent, or too recent
    create_notification(template=sms_template, created_at=datetime.utcnow() - older_than, status="sending")
    create_notification(template=email_template, created_at=datetime.utcnow() - older_than, status="delivered")
    create_notification(template=sms_template, created_at=datetime.utcnow(), status="created")
    return old_sms, old_email


def test_replay_created_notifications_nl_resends_old_created_notifications(
    sample_service, old_created_notifications, mock_celery_task
):
    old_sms, old_email = old_created_notifications
    with _with_message_group_id(deliver_email, str(sample_service.id)):
        email_delivery_queue = mock_celery_task(deliver_email)
    with _with_message_group_id(deliver_sms, str(sample_service.id)):
        sms_delivery_queue = mock_celery_task(deliver_sms)

    replay_created_notifications_nl()

    email_delivery_queue.assert_called_once_with(
        [str(old_email.id)], queue=QueueNames.SEND_EMAIL, MessageGroupId=str(sample_service.id)
    )
    sms_delivery_queue.assert_called_once_with(
        [str(old_sms.id)], queue=QueueNames.SEND_SMS, MessageGroupId=str(sample_service.id)
    )


def test_replay_created_notifications_nl_sends_test_key_notifications_to_research_mode(
    sample_email_template, mock_celery_task
):
    notification = create_notification(
        template=sample_email_template,
        created_at=datetime.utcnow() - timedelta(hours=2),
        status="created",
        key_type=KEY_TYPE_TEST,
    )
    email_delivery_queue = mock_celery_task(deliver_email)

    replay_created_notifications_nl()

    email_delivery_queue.assert_called_once_with(
        [str(notification.id)], queue=QueueNames.RESEARCH_MODE, MessageGroupId=str(notification.service_id)
    )


def test_replay_created_notifications_nl_resends_a_notification_at_most_once_an_hour(
    old_created_notifications, mock_celery_task, replay_redis
):
    old_sms, old_email = old_created_notifications
    email_delivery_queue = mock_celery_task(deliver_email)
    sms_delivery_queue = mock_celery_task(deliver_sms)

    replay_created_notifications_nl()
    replay_created_notifications_nl()  # the next run, 15 minutes later

    assert email_delivery_queue.call_count == 1
    assert sms_delivery_queue.call_count == 1
    assert replay_redis.expiry == {
        f"replayed-notification-{old_sms.id}": REPLAY_INTERVAL_SECONDS,
        f"replayed-notification-{old_email.id}": REPLAY_INTERVAL_SECONDS,
    }


def test_replay_created_notifications_nl_resends_once_the_hour_has_passed(
    old_created_notifications, mock_celery_task, replay_redis
):
    email_delivery_queue = mock_celery_task(deliver_email)
    mock_celery_task(deliver_sms)

    replay_created_notifications_nl()
    replay_redis.keys.clear()  # the markers expired
    replay_created_notifications_nl()

    assert email_delivery_queue.call_count == 2


def test_replay_marker_expires_between_the_third_and_fourth_run():
    # the task runs every 15 minutes, and the fourth run must find the marker gone
    assert 45 * 60 < REPLAY_INTERVAL_SECONDS < 60 * 60


def test_replay_created_notifications_nl_resends_without_the_limit_when_redis_fails(
    old_created_notifications, mock_celery_task, mocker
):
    mocker.patch.object(redis_store, "active", True)
    failing_redis = mocker.Mock(set=mocker.Mock(side_effect=RedisError("down")))
    mocker.patch.object(redis_store, "redis_store", failing_redis)
    email_delivery_queue = mock_celery_task(deliver_email)
    sms_delivery_queue = mock_celery_task(deliver_sms)

    replay_created_notifications_nl()
    replay_created_notifications_nl()

    assert email_delivery_queue.call_count == 2
    assert sms_delivery_queue.call_count == 2
    # a Redis that hangs costs one socket timeout per run, not one per notification
    assert failing_redis.set.call_count == 2


def test_replay_created_notifications_nl_keeps_the_notification_when_the_enqueue_fails(
    sample_email_template, mocker, replay_redis
):
    notification = create_notification(
        template=sample_email_template, created_at=datetime.utcnow() - timedelta(hours=2), status="created"
    )
    mocker.patch.object(deliver_email, "apply_async", side_effect=ConnectionError("SQS unreachable"))

    replay_created_notifications_nl()

    # upstream's send_notification_to_queue would have deleted it
    assert Notification.query.get(notification.id).status == "created"
    # and the next run tries again
    assert replay_redis.keys == {}


def _old_created_notifications(template, count):
    return [
        create_notification(template=template, created_at=datetime.utcnow() - timedelta(hours=2), status="created")
        for _ in range(count)
    ]


def test_replay_created_notifications_nl_stops_a_type_after_consecutive_enqueue_failures(
    sample_service, mocker, mock_celery_task, replay_redis, caplog
):
    email_template = create_template(service=sample_service, template_type="email")
    sms_template = create_template(service=sample_service, template_type="sms")
    _old_created_notifications(email_template, MAX_CONSECUTIVE_ENQUEUE_FAILURES + 1)
    (old_sms,) = _old_created_notifications(sms_template, 1)
    email_enqueue = mocker.patch.object(deliver_email, "apply_async", side_effect=ConnectionError("SQS unreachable"))
    sms_delivery_queue = mock_celery_task(deliver_sms)

    with caplog.at_level("ERROR"):
        replay_created_notifications_nl()

    assert email_enqueue.call_count == MAX_CONSECUTIVE_ENQUEUE_FAILURES
    assert [message for message in caplog.messages if message.startswith("Stopping the")] == [
        (
            f"Stopping the email replay after {MAX_CONSECUTIVE_ENQUEUE_FAILURES} consecutive enqueue failures: "
            "the queue is not accepting tasks"
        )
    ]
    # the other types still run
    sms_delivery_queue.assert_called_once()
    assert replay_redis.keys == {f"replayed-notification-{old_sms.id}": 1}


def test_replay_created_notifications_nl_resets_the_failure_count_after_an_enqueue(
    sample_email_template, mocker, replay_redis
):
    failures = MAX_CONSECUTIVE_ENQUEUE_FAILURES - 1
    _old_created_notifications(sample_email_template, 2 * failures + 1)
    outage = ConnectionError("SQS unreachable")
    email_enqueue = mocker.patch.object(
        deliver_email, "apply_async", side_effect=[outage] * failures + [None] + [outage] * failures
    )

    replay_created_notifications_nl()

    assert email_enqueue.call_count == 2 * failures + 1


def test_replay_created_notifications_nl_recreates_pdf_tasks_for_letters_not_ready_to_send(
    sample_letter_template, mock_celery_task
):
    mock_task = mock_celery_task(get_pdf_for_templated_letter)
    create_notification(
        template=sample_letter_template, billable_units=0, created_at=datetime.utcnow() - timedelta(minutes=20)
    )
    old_letter = create_notification(
        template=sample_letter_template, billable_units=0, created_at=datetime.utcnow() - timedelta(hours=2)
    )

    replay_created_notifications_nl()

    mock_task.assert_called_once_with(
        [str(old_letter.id)], queue=QueueNames.CREATE_LETTERS_PDF, MessageGroupId=str(old_letter.service_id)
    )


def test_replay_created_notifications_nl_recreates_a_letter_pdf_at_most_once_an_hour(
    sample_letter_template, mock_celery_task, replay_redis
):
    mock_task = mock_celery_task(get_pdf_for_templated_letter)
    old_letter = create_notification(
        template=sample_letter_template, billable_units=0, created_at=datetime.utcnow() - timedelta(hours=2)
    )

    replay_created_notifications_nl()
    replay_created_notifications_nl()  # the next run, 15 minutes later

    assert mock_task.call_count == 1
    assert replay_redis.expiry == {f"replayed-notification-{old_letter.id}": REPLAY_INTERVAL_SECONDS}


def test_replay_created_notifications_nl_releases_the_letter_claim_when_the_enqueue_fails(
    sample_letter_template, mocker, replay_redis
):
    create_notification(
        template=sample_letter_template, billable_units=0, created_at=datetime.utcnow() - timedelta(hours=2)
    )
    mocker.patch.object(get_pdf_for_templated_letter, "apply_async", side_effect=ConnectionError("SQS unreachable"))

    replay_created_notifications_nl()

    assert replay_redis.keys == {}
