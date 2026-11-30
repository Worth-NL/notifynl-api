from datetime import datetime, timedelta

from app.dao.messagebox_notifications_dao_nl import (
    dao_messagebox_notification_ids_sending_created_before,
    dao_messagebox_notifications_by_reference,
    dao_messagebox_notifications_technical_failure_between,
)
from tests.app.db import create_notification, create_service, create_template


def test_dao_messagebox_notifications_by_reference(notify_db_session):
    service = create_service()
    messagebox_template = create_template(service=service, template_type="messagebox")
    email_template = create_template(service=service, template_type="email")

    match = create_notification(template=messagebox_template, status="sending", reference="ebms-1")
    # another ebMS message
    create_notification(template=messagebox_template, status="sending", reference="ebms-2")
    # not messagebox
    create_notification(template=email_template, status="sending", reference="ebms-1")

    results = dao_messagebox_notifications_by_reference("ebms-1")

    assert [n.id for n in results] == [match.id]
    assert dao_messagebox_notifications_by_reference("unknown") == []


def test_dao_messagebox_notification_ids_sending_created_before(notify_db_session):
    service = create_service()
    messagebox_template = create_template(service=service, template_type="messagebox")
    email_template = create_template(service=service, template_type="email")

    now = datetime.utcnow()
    created_before = now - timedelta(hours=72)

    def notification(template=messagebox_template, status="sending", created_at=now - timedelta(hours=73)):
        return create_notification(template=template, status=status, created_at=created_at)

    timed_out = notification()
    # no lower bound: stuck for weeks is picked up too
    long_stuck = notification(created_at=now - timedelta(days=30))
    # not yet past the timeout
    notification(created_at=now - timedelta(hours=71))
    # already settled
    notification(status="delivered")
    notification(status="technical-failure")
    # not messagebox
    notification(template=email_template)

    results = dao_messagebox_notification_ids_sending_created_before(created_before, limit=10)

    assert results == [long_stuck.id, timed_out.id]


def test_dao_messagebox_notification_ids_sending_created_before_limits_oldest_first(notify_db_session):
    service = create_service()
    messagebox_template = create_template(service=service, template_type="messagebox")
    now = datetime.utcnow()

    oldest, middle, _newest = (
        create_notification(template=messagebox_template, status="sending", created_at=now - timedelta(days=days))
        for days in (6, 5, 4)
    )

    results = dao_messagebox_notification_ids_sending_created_before(now - timedelta(hours=72), limit=2)

    assert results == [oldest.id, middle.id]


def test_dao_messagebox_notifications_technical_failure_between(notify_db_session):
    service = create_service()
    messagebox_template = create_template(service=service, template_type="messagebox")
    email_template = create_template(service=service, template_type="email")

    start = datetime(2026, 11, 27, 11, 0)
    end = datetime(2026, 11, 27, 12, 0)

    def notification(template=messagebox_template, status="technical-failure", updated_at=start):
        return create_notification(
            template=template, status=status, created_at=updated_at - timedelta(minutes=10), updated_at=updated_at
        )

    at_start = notification()
    just_before_end = notification(updated_at=end - timedelta(seconds=1))
    # not in the window: before it, or at its end (which is the next window's start)
    notification(updated_at=start - timedelta(seconds=1))
    notification(updated_at=end)
    # not technical-failure
    notification(status="permanent-failure", updated_at=start + timedelta(minutes=30))
    # not messagebox
    notification(template=email_template, updated_at=start + timedelta(minutes=30))

    results = dao_messagebox_notifications_technical_failure_between(start, end)

    assert [n.id for n in results] == [at_start.id, just_before_end.id]
