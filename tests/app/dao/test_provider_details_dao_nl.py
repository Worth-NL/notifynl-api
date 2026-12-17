from datetime import datetime, timedelta

from freezegun import freeze_time

from app.constants import LETTER_TYPE
from app.dao.provider_details_dao import _get_sms_providers_for_update, get_provider_details_by_notification_type
from app.models import ProviderDetails


def test_dvla_stays_the_first_letter_provider_by_priority(notify_db_session):
    # the legacy DVLA delivery path takes the first letter provider by priority as `sent_by`
    providers = get_provider_details_by_notification_type(LETTER_TYPE)

    assert [provider.identifier for provider in providers] == ["dvla", "pingen", "rest-endpoint"]


# Twin of the upstream test, which marks MMG as recently updated. MMG is inactive in NL, so here it is Spryng.
@freeze_time("2016-01-01 01:00")
def test_get_sms_providers_for_update_returns_nothing_if_recent_updates(restore_provider_details):
    fifty_nine_minutes_ago = datetime(2016, 1, 1, 0, 1)
    ProviderDetails.query.filter(ProviderDetails.identifier == "spryng").update({"updated_at": fifty_nine_minutes_ago})
    ProviderDetails.query.filter(ProviderDetails.identifier == "firetext").update({"updated_at": None})

    resp = _get_sms_providers_for_update(timedelta(hours=1))

    assert not resp
