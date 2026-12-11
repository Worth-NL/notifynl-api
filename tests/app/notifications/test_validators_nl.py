import pytest

from app.constants import (
    EMAIL_TYPE,
    INTERNATIONAL_LETTERS,
    INTERNATIONAL_SMS_TYPE,
    KEY_TYPE_TEST,
    LETTER_TYPE,
    MESSAGEBOX_TYPE,
    NOTIFICATION_TYPES,
    SMS_TYPE,
)
from app.notifications.validators import (
    get_daily_rate_limit_value,
    validate_address,
    validate_and_format_recipient,
)
from app.serialised_models import SerialisedService
from tests.app.db import (
    create_service,
)

NOTIFICATION_TYPES = [SMS_TYPE, EMAIL_TYPE, LETTER_TYPE]  # noqa: F811
NOTIFICATION_TYPES_INT = [SMS_TYPE, EMAIL_TYPE, LETTER_TYPE, INTERNATIONAL_SMS_TYPE]


@pytest.mark.parametrize(
    "key, address_line_3, expected_postage",
    [
        ("address_line_3", "1234 AB City Name", None),
        ("address_line_5", "CANADA", "rest-of-world"),
        ("address_line_3", "GERMANY", "europe"),
    ],
)
def test_validate_address(notify_db_session, key, address_line_3, expected_postage):
    service = create_service(service_permissions=[LETTER_TYPE, INTERNATIONAL_LETTERS])
    data = {
        "address_line_1": "Prince Harry",
        "address_line_2": "Toronto",
        key: address_line_3,
    }
    postage = validate_address(service, data)
    assert postage == expected_postage


def test_validate_address_international_bfpo_no_error(notify_db_session):
    service = create_service(service_permissions=[LETTER_TYPE, INTERNATIONAL_LETTERS])
    data = {
        "address_line_1": "Test User",
        "address_line_2": "Abroad",
        "address_line_3": "BFPO 1234",
        "address_line_4": "USA",
    }
    postage = validate_address(service, data)

    assert postage == "rest-of-world"


@pytest.mark.parametrize("restricted, expected_value", [(True, 999_999_999), (False, 500)])
def test_get_daily_rate_limit_value_for_test_keys_messagebox(sample_service, restricted, expected_value):
    sample_service.restricted = restricted
    sample_service.messagebox_message_limit = 500

    assert get_daily_rate_limit_value(sample_service, KEY_TYPE_TEST, MESSAGEBOX_TYPE) == expected_value


@pytest.mark.parametrize("key_type", ["test", "normal"])
def test_validate_and_format_recipient_succeeds_when_not_block_ofcom_protected_block(key_type, notify_db_session):
    # A UK number is international in NotifyNL, so it is written with its country code
    service = create_service(service_permissions=[SMS_TYPE, INTERNATIONAL_SMS_TYPE])
    service_model = SerialisedService.from_id(service.id)
    result = validate_and_format_recipient("+447034700000", key_type, service_model, SMS_TYPE)
    assert result["normalised_to"] == "447034700000"
