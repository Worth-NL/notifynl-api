from datetime import datetime, timedelta

import pytest
from freezegun import freeze_time
from sqlalchemy import text

from app.celery.scheduled_tasks import switch_current_sms_provider_on_slow_delivery
from app.constants import NOTIFICATION_DELIVERED, NOTIFICATION_SENDING
from app.dao.provider_details_dao import get_provider_details_by_identifier
from tests.app.db import create_notification


def _priorities():
    return (
        get_provider_details_by_identifier("spryng").priority,
        get_provider_details_by_identifier("firetext").priority,
    )


@pytest.fixture
def providers_not_recently_changed(restore_provider_details, notify_db_session, notify_user):
    # Priorities only move if neither provider changed in the last 5 minutes, and the change is attributed to the
    # Notify user, so that row has to exist. provider_details is static data that other tests rely on, so
    # restore_provider_details puts it back as it was.
    notify_db_session.execute(text("UPDATE provider_details SET updated_at = NULL"))
    notify_db_session.commit()


def _send(template, provider, *, sent_ago, delivered_after=None):
    sent_at = datetime.now() - sent_ago
    create_notification(
        template=template,
        sent_by=provider,
        sent_at=sent_at,
        created_at=sent_at,
        status=NOTIFICATION_DELIVERED if delivered_after is not None else NOTIFICATION_SENDING,
        updated_at=sent_at + (delivered_after if delivered_after is not None else timedelta()),
    )


def _send_many(template, provider, *, count, slow, sent_ago):
    for i in range(count):
        if i < slow:
            _send(template, provider, sent_ago=sent_ago)  # still "sending" after the whole window, so slow
        else:
            _send(template, provider, sent_ago=sent_ago, delivered_after=timedelta(seconds=10))


FOUR_TO_EIGHT_MINUTES = timedelta(seconds=300)


@freeze_time()
def test_one_late_message_in_a_short_band_does_not_move_traffic(
    notify_db_session, sample_template, providers_not_recently_changed
):
    # upstream would flag this (1 of 1 undelivered after 45 s = 1.0 in the 30 s band, weighted 0.2)
    _send(sample_template, "spryng", sent_ago=timedelta(seconds=45))
    switch_current_sms_provider_on_slow_delivery()
    assert _priorities() == (100, 0)


@freeze_time()
def test_late_messages_in_the_four_minute_band_at_the_threshold_move_traffic(
    notify_db_session, sample_template, providers_not_recently_changed
):
    _send_many(sample_template, "spryng", count=100, slow=15, sent_ago=FOUR_TO_EIGHT_MINUTES)
    switch_current_sms_provider_on_slow_delivery()
    assert _priorities() == (90, 10)


@freeze_time()
def test_late_messages_in_the_four_minute_band_below_the_threshold_do_not_move_traffic(
    notify_db_session, sample_template, providers_not_recently_changed
):
    _send_many(sample_template, "spryng", count=100, slow=14, sent_ago=FOUR_TO_EIGHT_MINUTES)
    switch_current_sms_provider_on_slow_delivery()
    assert _priorities() == (100, 0)


@freeze_time()
def test_both_providers_slow_does_nothing(notify_db_session, sample_template, providers_not_recently_changed):
    _send_many(sample_template, "spryng", count=100, slow=20, sent_ago=FOUR_TO_EIGHT_MINUTES)
    _send_many(sample_template, "firetext", count=100, slow=20, sent_ago=FOUR_TO_EIGHT_MINUTES)
    switch_current_sms_provider_on_slow_delivery()
    assert _priorities() == (100, 0)


@freeze_time()
def test_running_again_within_five_minutes_does_not_move_more_traffic(
    notify_db_session, sample_template, providers_not_recently_changed
):
    _send_many(sample_template, "spryng", count=100, slow=30, sent_ago=FOUR_TO_EIGHT_MINUTES)
    switch_current_sms_provider_on_slow_delivery()
    switch_current_sms_provider_on_slow_delivery()
    assert _priorities() == (90, 10)


@freeze_time()
def test_a_slow_eight_minute_band_alone_does_not_move_traffic(
    notify_db_session, sample_template, providers_not_recently_changed
):
    _send_many(sample_template, "spryng", count=100, slow=100, sent_ago=timedelta(seconds=600))
    switch_current_sms_provider_on_slow_delivery()
    assert _priorities() == (100, 0)
