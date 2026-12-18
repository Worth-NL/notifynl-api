import json
import os
from datetime import timedelta
from typing import Any

from celery.schedules import crontab
from kombu import Exchange, Queue

from app.constants import (
    EMAIL_TYPE,
    INTERNATIONAL_SMS_TYPE,
    LETTER_TYPE,
    MESSAGEBOX_TYPE,
    SMS_TYPE,
)


class QueueNames:
    PERIODIC = "periodic-tasks"
    DATABASE = "database-tasks"
    DATABASE_DOCUMENTS = "database-tasks-documents"
    SEND_SMS = "send-sms-tasks"
    SEND_EMAIL = "send-email-tasks"
    SEND_LETTER = "send-letter-tasks"
    RESEARCH_MODE = "research-mode-tasks"
    REPORTING = "reporting-tasks"
    JOBS = "job-tasks"
    RETRY = "retry-tasks"
    NOTIFY = "notify-internal-tasks"
    CREATE_LETTERS_PDF = "create-letters-pdf-tasks"
    CALLBACKS = "service-callbacks"
    CALLBACKS_RETRY = "service-callbacks-retry"
    LETTERS = "letter-tasks"
    SES_CALLBACKS = "ses-callbacks"
    SMS_CALLBACKS = "sms-callbacks"
    MESSAGEBOX_CALLBACKS = "messagebox-callbacks"
    LETTER_CALLBACKS = "letter-callbacks"
    ANTIVIRUS = "antivirus-tasks"
    SANITISE_LETTERS = "sanitise-letter-tasks"
    REPORT_REQUESTS_NOTIFICATIONS = "report-requests-notifications-tasks"

    @staticmethod
    def all_queues():
        return [
            QueueNames.PERIODIC,
            QueueNames.DATABASE,
            QueueNames.DATABASE_DOCUMENTS,
            QueueNames.SEND_SMS,
            QueueNames.SEND_EMAIL,
            QueueNames.SEND_LETTER,
            QueueNames.RESEARCH_MODE,
            QueueNames.REPORTING,
            QueueNames.JOBS,
            QueueNames.RETRY,
            QueueNames.NOTIFY,
            QueueNames.CREATE_LETTERS_PDF,
            QueueNames.CALLBACKS,
            QueueNames.CALLBACKS_RETRY,
            QueueNames.LETTERS,
            QueueNames.SES_CALLBACKS,
            QueueNames.SMS_CALLBACKS,
            QueueNames.MESSAGEBOX_CALLBACKS,
            QueueNames.LETTER_CALLBACKS,
            QueueNames.REPORT_REQUESTS_NOTIFICATIONS,
        ]

    @staticmethod
    def external_queues():
        return [
            QueueNames.ANTIVIRUS,
            QueueNames.SANITISE_LETTERS,
        ]

    @staticmethod
    def predefined_queues(prefix, aws_region, aws_account_id, endpoint_url=None):
        base = endpoint_url or f"https://sqs.{aws_region}.amazonaws.com"
        return {
            f"{prefix}{queue}": {"url": f"{base}/{aws_account_id}/{prefix}{queue}"}
            for queue in list(set(QueueNames.all_queues() + QueueNames.external_queues()))
        }


class TaskNames:
    PROCESS_INCOMPLETE_JOBS = "process-incomplete-jobs"
    ZIP_AND_SEND_LETTER_PDFS = "zip-and-send-letter-pdfs"
    SCAN_FILE = "scan-file"
    SANITISE_LETTER = "sanitise-and-upload-letter"
    CREATE_PDF_FOR_TEMPLATED_LETTER = "create-pdf-for-templated-letter"
    RECREATE_PDF_FOR_PRECOMPILED_LETTER = "recreate-pdf-for-precompiled-letter"
    RECREATE_PDF_FOR_TEMPLATE_LETTER_ATTACHMENTS = "recreate-pdf-for-template-letter-attachments"


class Config:
    # URL of admin app
    ADMIN_BASE_URL = os.getenv("ADMIN_BASE_URL", "http://localhost:6012")

    # URL of api app (on AWS this is the internal api endpoint)
    API_HOST_NAME = os.getenv("API_HOST_NAME")
    API_HOST_NAME_INTERNAL = os.getenv("API_HOST_NAME_INTERNAL")

    # Celery log levels
    CELERY_WORKER_LOG_LEVEL = os.getenv("CELERY_WORKER_LOG_LEVEL", "CRITICAL").upper()
    CELERY_BEAT_LOG_LEVEL = os.getenv("CELERY_BEAT_LOG_LEVEL", "INFO").upper()

    # secrets that internal apps, such as the admin app or document download, must use to authenticate with the API
    ADMIN_CLIENT_ID = "notify-admin"
    FUNCTIONAL_TESTS_CLIENT_ID = "notify-functional-tests"

    INTERNAL_CLIENT_API_KEYS = json.loads(os.environ.get("INTERNAL_CLIENT_API_KEYS", "{}"))

    DEFAULT_LIVE_SERVICE_RATE_LIMITS = {
        EMAIL_TYPE: 250_000,
        SMS_TYPE: 250_000,
        LETTER_TYPE: 20_000,
        INTERNATIONAL_SMS_TYPE: 100,
        MESSAGEBOX_TYPE: 999_999_999,
    }

    # signing secret/salt (itsdangerous) -- this is NOT encryption, it only
    # provides tamper-evidence: anything signed via notifications_utils'
    # Signing client is still recoverable by anyone via base64 decoding alone.
    SECRET_KEY = os.getenv("SECRET_KEY")
    TOKEN_SECRET_KEY = os.getenv("TOKEN_SECRET_KEY")
    DANGEROUS_SALT = os.getenv("DANGEROUS_SALT")

    # Fernet encryption key for fields that need genuine confidentiality
    # (currently: the messagebox BSN). Deliberately a separate secret from
    # SECRET_KEY/DANGEROUS_SALT above -- must be a Fernet.generate_key() value.
    ENCRYPTION_SECRET_KEY = os.getenv("BSN_ENCRYPTION_KEY")

    # DB conection string
    SQLALCHEMY_DATABASE_URI = os.getenv("SQLALCHEMY_DATABASE_URI")
    SQLALCHEMY_BINDS = {
        "bulk": {
            # see https://docs.sqlalchemy.org/en/20/dialects/postgresql.html#specifying-multiple-fallback-hosts for
            # the unusual uri syntax sqlalchemy requires if specifying multiple postgres hosts here
            "url": os.getenv("SQLALCHEMY_DATABASE_URI_BULK") or os.getenv("SQLALCHEMY_DATABASE_URI"),
        },
    }

    # MMG API Key
    MMG_API_KEY = os.getenv("MMG_API_KEY")

    # MMG Callback URL for delivery receipts
    # If this is not set, MMG will send to the URL that they have set up in their system
    MMG_RECEIPT_URL = os.getenv("MMG_RECEIPT_URL")
    MMG_DELIVERY_STATUS_CALLBACK_BASIC_AUTH_CREDENTIALS = json.loads(
        os.environ.get("MMG_DELIVERY_STATUS_CALLBACK_BASIC_AUTH_CREDENTIALS") or "null"
    )
    # expected to be a dict of usernames -> bcrypt hash of password
    MMG_DELIVERY_STATUS_CALLBACK_ALLOWED_BASIC_AUTH_CREDENTIALS = json.loads(
        os.environ.get("MMG_DELIVERY_STATUS_CALLBACK_ALLOWED_BASIC_AUTH_CREDENTIALS") or "{}"
    )

    # Firetext API Key
    FIRETEXT_API_KEY = os.getenv("FIRETEXT_API_KEY")
    FIRETEXT_INTERNATIONAL_API_KEY = os.getenv("FIRETEXT_INTERNATIONAL_API_KEY", "placeholder")

    # Firetext Callback URL for delivery receipts
    # If this is not set, Firetext will send to the URL that is set in the Firetext dashboard
    FIRETEXT_RECEIPT_URL = os.getenv("FIRETEXT_RECEIPT_URL")
    FIRETEXT_DELIVERY_STATUS_CALLBACK_BASIC_AUTH_CREDENTIALS = json.loads(
        os.environ.get("FIRETEXT_DELIVERY_STATUS_CALLBACK_BASIC_AUTH_CREDENTIALS") or "null"
    )
    # expected to be a dict of usernames -> bcrypt hash of password
    FIRETEXT_DELIVERY_STATUS_CALLBACK_ALLOWED_BASIC_AUTH_CREDENTIALS = json.loads(
        os.environ.get("FIRETEXT_DELIVERY_STATUS_CALLBACK_ALLOWED_BASIC_AUTH_CREDENTIALS") or "{}"
    )

    # Prefix to identify queues in SQS
    NOTIFICATION_QUEUE_PREFIX = os.getenv("NOTIFICATION_QUEUE_PREFIX")

    # URL of redis instance
    REDIS_URL = os.getenv("REDIS_URL")
    REDIS_ENABLED = False if os.environ.get("REDIS_ENABLED") == "0" else True
    REDIS_SOCKET_TIMEOUT = 5
    REDIS_SOCKET_CONNECT_TIMEOUT = 5

    ENABLE_SQS_MESSAGE_GROUP_IDS = os.environ.get("ENABLE_SQS_MESSAGE_GROUP_IDS", "1") == "1"

    EXPIRE_CACHE_TEN_MINUTES = 600
    EXPIRE_CACHE_EIGHT_DAYS = 8 * 24 * 60 * 60

    # Zendesk
    ZENDESK_API_KEY = os.environ.get("ZENDESK_API_KEY")

    # Logging
    DEBUG = False

    NOTIFY_LOG_LEVEL = os.getenv("NOTIFY_LOG_LEVEL", "INFO")
    NOTIFY_LOG_LEVEL_HANDLERS = os.getenv("NOTIFY_LOG_LEVEL_HANDLERS", NOTIFY_LOG_LEVEL)

    NOTIFY_REQUEST_LOG_INCLUDE_BASIC_AUTH_USERNAME = True
    NOTIFY_REQUEST_LOG_LEVEL = os.getenv("NOTIFY_REQUEST_LOG_LEVEL", "INFO")

    # Cronitor
    CRONITOR_ENABLED = os.environ.get("CRONITOR_ENABLED", "0") == "1"
    CRONITOR_KEYS = json.loads(os.environ.get("CRONITOR_KEYS", "{}"))

    # Antivirus
    ANTIVIRUS_ENABLED = True

    NOTIFY_GREENLET_STATS = os.getenv("NOTIFY_GREENLET_STATS", "0") == "1"

    ###########################
    # Default config values ###
    ###########################

    NOTIFY_ENVIRONMENT = os.environ.get("NOTIFY_ENVIRONMENT", "development")
    AWS_REGION = "eu-west-1"
    INVITATION_EXPIRATION_DAYS = 2
    NOTIFY_APP_NAME = "api"

    SQLALCHEMY_ENGINE_OPTIONS: dict[str, Any] = {
        "pool_logging_name": "None",
        "pool_size": int(os.environ.get("SQLALCHEMY_POOL_SIZE", 5)),
        "pool_timeout": 30,
        "pool_recycle": 300,
        "connect_args": {
            "connect_timeout": "5",  # seconds
            "tcp_user_timeout": "5000",  # milliseconds
            # statement_timeout is overridden in setup_sqlalchemy_events, but not all our
            # invocations heed those event hooks (e.g. alembic migrations), so this is set
            # as a fallback
            "options": "-c statement_timeout=1200000",
        },
    }
    SQLALCHEMY_BINDS["bulk"] = {
        **SQLALCHEMY_ENGINE_OPTIONS,
        **SQLALCHEMY_BINDS["bulk"],
        "pool_logging_name": "bulk",
    }

    # allow different settings for connections that end up on the replica or primary
    # database, as we will want to prioritize small transactional queries on the
    # primary, rather than potentially allowing long-running, resource-occupying
    # analytic-style queries to inhibit our critical transactional workload.
    #
    # note how alternate db settings are explicitly targeted at the actual *replica*,
    # rather than just the "bulk" binding, which could potentially fall back to the
    # primary database if no replica is available.
    _db_max_parallel_workers = os.getenv("DATABASE_MAX_PARALLEL_WORKERS")
    _db_max_parallel_workers_replica = os.getenv("DATABASE_MAX_PARALLEL_WORKERS_REPLICA")

    DATABASE_MAX_PARALLEL_WORKERS = (
        0
        if (os.getenv("DATABASE_DEFAULT_DISABLE_PARALLEL_QUERY") == "1")
        else (int(_db_max_parallel_workers) if _db_max_parallel_workers else None)
    )
    DATABASE_MAX_PARALLEL_WORKERS_REPLICA = (
        int(_db_max_parallel_workers_replica) if _db_max_parallel_workers_replica else None
    )
    DATABASE_STATEMENT_TIMEOUT_MS = int(os.getenv("DATABASE_STATEMENT_TIMEOUT_MS", 1_200_000))
    DATABASE_STATEMENT_TIMEOUT_REPLICA_MS = int(os.getenv("DATABASE_STATEMENT_TIMEOUT_REPLICA_MS", 1_200_000))

    ENABLE_DATABASE_CONNECTION_CHECKOUT_OUTSIDE_CONTEXT_WARNING = True

    PAGE_SIZE = 50
    API_PAGE_SIZE = 250
    TEST_MESSAGE_FILENAME = "Test message"
    ONE_OFF_MESSAGE_FILENAME = "Report"
    MAX_VERIFY_CODE_COUNT = 5
    MAX_FAILED_LOGIN_COUNT = 10

    TEMPLATE_EMAIL_FILE_ARCHIVE_PERIOD_IN_HOURS = 24

    # these should always add up to 100%
    SMS_PROVIDER_RESTING_POINTS = {"mmg": 51, "firetext": 49}

    NOTIFY_SERVICE_ID = "d6aa2c68-a2d9-4437-ab19-3ae8eb202553"
    NOTIFY_USER_ID = "6af522d0-2915-4e52-83a3-3690455a5fe6"
    INVITATION_EMAIL_TEMPLATE_ID = "4f46df42-f795-4cc4-83bb-65ca312f49cc"
    SMS_CODE_TEMPLATE_ID = "36fb0730-6259-4da1-8a80-c8de22ad4246"
    EMAIL_2FA_TEMPLATE_ID = "299726d2-dba6-42b8-8209-30e1d66ea164"
    NEW_USER_EMAIL_VERIFICATION_TEMPLATE_ID = "ece42649-22a8-4d06-b87f-d52d5d3f0a27"
    PASSWORD_RESET_TEMPLATE_ID = "474e9242-823b-4f99-813d-ed392e7f1201"
    ALREADY_REGISTERED_EMAIL_TEMPLATE_ID = "0880fbb1-a0c6-46f0-9a8e-36c986381ceb"
    CHANGE_EMAIL_CONFIRMATION_TEMPLATE_ID = "eb4d9930-87ab-4aef-9bce-786762687884"
    SERVICE_NOW_LIVE_TEMPLATE_ID = "618185c6-3636-49cd-b7d2-6f6f5eb3bdde"
    MANAGING_YOUR_SERVICE_TEMPLATE_ID = "999813a9-d7d2-4b61-bc68-73b59937ca4e"
    ORGANISATION_INVITATION_EMAIL_TEMPLATE_ID = "203566f0-d835-47c5-aa06-932439c86573"
    TEAM_MEMBER_EDIT_EMAIL_TEMPLATE_ID = "c73f1d71-4049-46d5-a647-d013bdeca3f0"
    TEAM_MEMBER_EDIT_MOBILE_TEMPLATE_ID = "8a31520f-4751-4789-8ea1-fe54496725eb"
    REPLY_TO_EMAIL_ADDRESS_VERIFICATION_TEMPLATE_ID = "a42f1d17-9404-46d5-a647-d013bdfca3e1"
    MOU_SIGNER_RECEIPT_TEMPLATE_ID = "4fd2e43c-309b-4e50-8fb8-1955852d9d71"
    MOU_SIGNED_ON_BEHALF_SIGNER_RECEIPT_TEMPLATE_ID = "c20206d5-bf03-4002-9a90-37d5032d9e84"
    MOU_SIGNED_ON_BEHALF_ON_BEHALF_RECEIPT_TEMPLATE_ID = "522b6657-5ca5-4368-a294-6b527703bd0b"
    GO_LIVE_NEW_REQUEST_FOR_ORG_APPROVERS_TEMPLATE_ID = "5c7cfc0f-c3f4-4bd6-9a84-5a144aad5425"
    GO_LIVE_NEW_REQUEST_FOR_ORG_REQUESTER_TEMPLATE_ID = "c7083bfe-1b9a-4ff9-bd5c-30508727df6e"
    GO_LIVE_REQUEST_NEXT_STEPS_FOR_ORG_USER_TEMPLATE_ID = "62f12a62-742b-4458-9336-741521b131c7"
    GO_LIVE_REQUEST_REJECTED_BY_ORG_USER_TEMPLATE_ID = "507d0796-9e23-4ad7-b83b-5efbd9496866"
    NOTIFY_INTERNATIONAL_SMS_SENDER = "07984404008"
    LETTERS_VOLUME_EMAIL_TEMPLATE_ID = "11fad854-fd38-4a7c-bd17-805fb13dfc12"
    NHS_EMAIL_BRANDING_ID = "a7dc4e56-660b-4db7-8cff-12c37b12b5ea"
    NHS_LETTER_BRANDING_ID = "2cd354bb-6b85-eda3-c0ad-6b613150459f"
    NHS_NOTIFY_ORG_ID = "477f8870-af2b-4b81-9a2c-1fad12028919"
    REQUEST_INVITE_TO_SERVICE_TEMPLATE_ID = "77677459-f862-44ee-96d9-b8cb2323d407"
    RECEIPT_FOR_REQUEST_INVITE_TO_SERVICE_TEMPLATE_ID = "38bcd263-6ce8-431f-979d-8e637c1f0576"
    USER_RESEARCH_EMAIL_FOR_NEW_USERS_TEMPLATE_ID = "55bcb671-4924-46c5-a00d-1a9d48458008"
    SERVICE_JOIN_REQUEST_APPROVED_TEMPLATE_ID = "4d8ee728-100e-4f0e-8793-5638cfa4ffa4"
    # we only need real email in Live environment (production)
    DVLA_EMAIL_ADDRESSES = json.loads(os.environ.get("DVLA_EMAIL_ADDRESSES", "[]"))
    NOTIFY_SUPPORT_EMAIL_ADDRESS = "support@notificatie.nl"

    AWS_ACCOUNT_ID = os.environ.get("AWS_ACCOUNT_ID", "123456789012")
    CELERY: dict[str, Any] = {
        "broker_url": "https://sqs.eu-west-1.amazonaws.com",
        "broker_transport": "sqs",
        "task_ignore_result": True,
        "broker_transport_options": {
            "region": AWS_REGION,
            "queue_name_prefix": NOTIFICATION_QUEUE_PREFIX,
            "is_secure": True,
            "predefined_queues": QueueNames.predefined_queues(
                NOTIFICATION_QUEUE_PREFIX,
                AWS_REGION,
                AWS_ACCOUNT_ID,
            ),
        },
        "result_expires": 0,
        "timezone": "UTC",
        "worker_max_tasks_per_child": int(os.getenv("CELERYD_WORKER_MAX_TASKS_PER_CHILD", 20_000)),
        "imports": [
            "app.celery.tasks",
            "app.celery.scheduled_tasks",
            "app.celery.reporting_tasks",
            "app.celery.nightly_tasks",
        ],
        # this is overriden by the -Q command, but locally, we should read from all queues
        "task_queues": [Queue(queue, Exchange("default"), routing_key=queue) for queue in QueueNames.all_queues()],
        "beat_schedule": {
            # app/celery/scheduled_tasks.py
            "run-scheduled-jobs": {
                "task": "run-scheduled-jobs",
                "schedule": crontab(minute="0,15,30,45"),
                "options": {"queue": QueueNames.PERIODIC},
            },
            "delete-verify-codes": {
                "task": "delete-verify-codes",
                "schedule": timedelta(minutes=63),
                "options": {"queue": QueueNames.PERIODIC},
            },
            "delete-invitations": {
                "task": "delete-invitations",
                "schedule": timedelta(minutes=66),
                "options": {"queue": QueueNames.PERIODIC},
            },
            "generate-sms-delivery-stats": {
                "task": "generate-sms-delivery-stats",
                "schedule": crontab(),  # Every minute
                "options": {"queue": QueueNames.PERIODIC},
            },
            "switch-current-sms-provider-on-slow-delivery": {
                "task": "switch-current-sms-provider-on-slow-delivery",
                "schedule": crontab(),  # Every minute
                "options": {"queue": QueueNames.PERIODIC},
            },
            "check-job-status": {
                "task": "check-job-status",
                "schedule": crontab(),
                "options": {"queue": QueueNames.PERIODIC},
            },
            "tend-providers-back-to-middle": {
                "task": "tend-providers-back-to-middle",
                "schedule": crontab(minute="*/5"),
                "options": {"queue": QueueNames.PERIODIC},
            },
            "check-for-missing-rows-in-completed-jobs": {
                "task": "check-for-missing-rows-in-completed-jobs",
                "schedule": crontab(minute="*/10"),
                "options": {"queue": QueueNames.PERIODIC},
            },
            "update-status-of-fully-processed-jobs": {
                "task": "update-status-of-fully-processed-jobs",
                "schedule": crontab(minute="*/1"),
                "options": {"queue": QueueNames.PERIODIC},
            },
            "replay-created-notifications": {
                "task": "replay-created-notifications",
                "schedule": crontab(minute="0, 15, 30, 45"),
                "options": {"queue": QueueNames.PERIODIC},
            },
            "run-populate-annual-billing": {
                "task": "run-populate-annual-billing",
                "schedule": crontab(minute=1, hour=2, day_of_month=1, month_of_year=4),
                "options": {"queue": QueueNames.PERIODIC},
            },
            # app/celery/nightly_tasks.py
            "timeout-sending-notifications": {
                "task": "timeout-sending-notifications",
                "schedule": crontab(hour=0, minute=5),
                "options": {"queue": QueueNames.PERIODIC},
            },
            "archive-unsubscribe-requests": {
                "task": "archive-unsubscribe-requests",
                "schedule": crontab(hour=0, minute=5),
                "options": {"queue": QueueNames.REPORTING},
            },
            "deep-archive-notification-history-up-to-limit": {
                "task": "deep-archive-notification-history-up-to-limit",
                "schedule": crontab(hour=1, minute=35),
                "options": {"queue": QueueNames.REPORTING},
            },
            "create-nightly-billing": {
                "task": "create-nightly-billing",
                "schedule": crontab(hour=0, minute=15),
                "options": {"queue": QueueNames.REPORTING},
            },
            "update-ft-billing-for-today": {
                "task": "update-ft-billing-for-today",
                "schedule": crontab(hour="*", minute=0),
                "options": {"queue": QueueNames.REPORTING},
            },
            "create-nightly-notification-status": {
                "task": "create-nightly-notification-status",
                "schedule": crontab(hour=0, minute=30),  # after 'timeout-sending-notifications'
                "options": {"queue": QueueNames.REPORTING},
            },
            "delete-notifications-older-than-retention": {
                "task": "delete-notifications-older-than-retention",
                "schedule": crontab(hour=3, minute=0),  # after 'create-nightly-notification-status'
                "options": {"queue": QueueNames.REPORTING},
            },
            "delete-inbound-sms": {
                "task": "delete-inbound-sms",
                "schedule": crontab(hour=1, minute=40),
                "options": {"queue": QueueNames.PERIODIC},
            },
            "save-daily-notification-processing-time": {
                "task": "save-daily-notification-processing-time",
                "schedule": crontab(hour=2, minute=0),
                "options": {"queue": QueueNames.PERIODIC},
            },
            "update-report-status-to-deleted": {
                "task": "update-report-status-to-deleted",
                "schedule": crontab(hour=2, minute=00),
                "options": {"queue": QueueNames.PERIODIC},
            },
            "remove_sms_email_jobs": {
                "task": "remove_sms_email_jobs",
                "schedule": crontab(hour=4, minute=0),
                "options": {"queue": QueueNames.PERIODIC},
            },
            "remove_letter_jobs": {
                "task": "remove_letter_jobs",
                "schedule": crontab(hour=4, minute=20),
                # since we mark jobs as archived
                "options": {"queue": QueueNames.PERIODIC},
            },
            "remove-archived-letter-attachments-from-s3": {
                "task": "remove-archived-letter-attachments-from-s3",
                "schedule": crontab(hour=4, minute=30),
                "options": {"queue": QueueNames.PERIODIC},
            },
            "remove-archived-template-email-files-from-s3": {
                "task": "remove-archived-template-email-files-from-s3",
                "schedule": crontab(hour=4, minute=40),
                "options": {"queue": QueueNames.PERIODIC},
            },
            "check-if-letters-still-in-created": {
                "task": "check-if-letters-still-in-created",
                "schedule": crontab(day_of_week="mon-fri", hour=7, minute=0),
                "options": {"queue": QueueNames.PERIODIC},
            },
            "check-if-letters-in-technical-failure": {
                "task": "check-if-letters-in-technical-failure",
                "schedule": crontab(hour=7, minute=0),
                "options": {"queue": QueueNames.PERIODIC},
            },
            "check-if-letters-still-pending-virus-check-fifteen-minutely": {
                "task": "check-if-letters-still-pending-virus-check",
                "schedule": crontab(minute="*/15"),
                # check last two hours, every fifteen minutes
                "kwargs": {"max_minutes_ago_to_check": 120},
                "options": {"queue": QueueNames.PERIODIC},
            },
            "check-if-letters-still-pending-virus-check-nightly": {
                "task": "check-if-letters-still-pending-virus-check-nightly",
                "schedule": crontab(hour=20, minute=0),
                # check back 5 entire days, attempting to rescan the last 3 days, once per day,
                # just in case things slipped through the net somehow
                "kwargs": {
                    "max_minutes_ago_to_check_only": 60 * 24 * 5,
                    "max_minutes_ago_to_check_and_rescan": 60 * 24 * 3,
                },
                "options": {"queue": QueueNames.PERIODIC},
            },
            "check-for-services-with-high-failure-rates-or-sending-to-tv-numbers": {
                "task": "check-for-services-with-high-failure-rates-or-sending-to-tv-numbers",
                "schedule": crontab(day_of_week="mon-fri", hour=10, minute=30),
                "options": {"queue": QueueNames.PERIODIC},
            },
            "raise-alert-if-letter-notifications-still-sending": {
                "task": "raise-alert-if-letter-notifications-still-sending",
                "schedule": crontab(hour=19, minute=00),
                "options": {"queue": QueueNames.PERIODIC},
            },
            # The check-time-to-collate-letters does assume it is called in an hour that BST does not make a
            # difference to the truncate date which translates to the filename to process
            # We schedule it for 16:50 and 17:50 UTC. This task is then responsible for determining if the local time
            # is 17:50, and if so, actually kicking off letter collation.
            # If updating the cron schedule, you should update the task as well.
            "check-time-to-collate-letters": {
                "task": "check-time-to-collate-letters",
                "schedule": crontab(hour="16,17", minute=50),
                "options": {"queue": QueueNames.PERIODIC},
            },
            "delete-old-records-from-events-table": {
                "task": "delete-old-records-from-events-table",
                "schedule": crontab(hour=3, minute=4),
                "options": {"queue": QueueNames.PERIODIC},
            },
            "zendesk-new-email-branding-report": {
                "task": "zendesk-new-email-branding-report",
                "schedule": crontab(hour=0, minute=30, day_of_week="mon-fri"),
                "options": {"queue": QueueNames.PERIODIC},
            },
            "check-for-low-available-inbound-sms-numbers": {
                "task": "check-for-low-available-inbound-sms-numbers",
                "schedule": crontab(hour=9, minute=0, day_of_week="mon"),
                "options": {"queue": QueueNames.PERIODIC},
            },
            "weekly-dwp-report": {
                "task": "weekly-dwp-report",
                "schedule": crontab(hour=9, minute=0, day_of_week="mon"),
                "options": {"queue": QueueNames.REPORTING},
            },
            "weekly-user-research-email": {
                "task": "weekly-user-research-email",
                "schedule": crontab(hour=10, minute=0, day_of_week="wed"),
                "options": {"queue": QueueNames.PERIODIC},
            },
            "archive-pending-files": {
                "task": "archive-pending-files",
                "schedule": crontab(hour=3, minute=33),
                "options": {"queue": QueueNames.PERIODIC},
            },
            # first tuesday of every month
            "change-dvla-api-key": {
                "task": "change-dvla-api-key",
                "schedule": crontab(hour=9, minute=0, day_of_week="tue", day_of_month="1-7"),
                "options": {"queue": QueueNames.PERIODIC},
            },
            # the wednesday immediately following the first tuesday of every month
            "change-dvla-password": {
                "task": "change-dvla-password",
                "schedule": crontab(hour=9, minute=0, day_of_week="wed", day_of_month="2-8"),
                "options": {"queue": QueueNames.PERIODIC},
            },
        },
    }

    # we can set celeryd_prefetch_multiplier to be 1 for celery apps which handle only long running tasks
    if os.getenv("CELERYD_PREFETCH_MULTIPLIER"):
        CELERY["worker_prefetch_multiplier"] = os.getenv("CELERYD_PREFETCH_MULTIPLIER")

    if os.getenv("CELERYD_WORKER_SOFT_SHUTDOWN_TIMEOUT"):
        CELERY["worker_soft_shutdown_timeout"] = float(os.getenv("CELERYD_WORKER_SOFT_SHUTDOWN_TIMEOUT", ""))
        CELERY["worker_enable_soft_shutdown_on_idle"] = True

    SENDING_NOTIFICATIONS_TIMEOUT_PERIOD = 259200  # 3 days

    SIMULATED_EMAIL_ADDRESSES = (
        "simulate-delivered@notifications.service.gov.uk",
        "simulate-delivered-2@notifications.service.gov.uk",
        "simulate-delivered-3@notifications.service.gov.uk",
    )

    SIMULATED_SMS_NUMBERS = ("+447700900000", "+447700900111", "+447700900222")

    FREE_SMS_TIER_FRAGMENT_COUNT = 250000

    SMS_INBOUND_WHITELIST = json.loads(os.environ.get("SMS_INBOUND_WHITELIST", "[]"))
    # both expected to be a dict of usernames -> bcrypt hash of password
    MMG_INBOUND_SMS_CALLBACK_ALLOWED_BASIC_AUTH_CREDENTIALS = json.loads(
        os.environ.get("MMG_INBOUND_SMS_CALLBACK_ALLOWED_BASIC_AUTH_CREDENTIALS", "{}")
    )
    FIRETEXT_INBOUND_SMS_CALLBACK_ALLOWED_BASIC_AUTH_CREDENTIALS = json.loads(
        os.environ.get("FIRETEXT_INBOUND_SMS_CALLBACK_ALLOWED_BASIC_AUTH_CREDENTIALS", "{}")
    )
    LOW_INBOUND_SMS_NUMBER_THRESHOLD = 50

    # not normally needed as we're generally only *checking* these credentials,
    # for which the hashes from the _ALLOWED_ settings are enough
    MMG_INBOUND_SMS_CALLBACK_BASIC_AUTH_CREDENTIALS = json.loads(
        os.environ.get("MMG_INBOUND_SMS_CALLBACK_BASIC_AUTH_CREDENTIALS", "null")
    )
    FIRETEXT_INBOUND_SMS_CALLBACK_BASIC_AUTH_CREDENTIALS = json.loads(
        os.environ.get("FIRETEXT_INBOUND_SMS_CALLBACK_BASIC_AUTH_CREDENTIALS", "null")
    )

    TEMPLATE_PREVIEW_API_HOST = os.environ.get("TEMPLATE_PREVIEW_API_HOST", "http://localhost:6013")
    TEMPLATE_PREVIEW_API_KEY = os.environ.get("TEMPLATE_PREVIEW_API_KEY", "my-secret-key")

    DOCUMENT_DOWNLOAD_API_HOST = os.environ.get("DOCUMENT_DOWNLOAD_API_HOST", "http://localhost:7000")
    DOCUMENT_DOWNLOAD_API_HOST_INTERNAL = os.environ.get("DOCUMENT_DOWNLOAD_API_HOST_INTERNAL", "http://localhost:7000")
    DOCUMENT_DOWNLOAD_API_KEY = os.environ.get("DOCUMENT_DOWNLOAD_API_KEY", "auth-token")

    MMG_URL = os.environ.get("MMG_URL", "https://api.mmg.co.uk/jsonv2a/api.php")
    FIRETEXT_URL = os.environ.get("FIRETEXT_URL", "https://www.firetext.co.uk/api/sendsms/json")
    SES_STUB_URL = os.environ.get("SES_STUB_URL")

    RESEARCH_MODE_SELF_CALLBACK_MMG_BASIC_AUTH_CREDENTIALS = json.loads(
        os.environ.get("RESEARCH_MODE_SELF_CALLBACK_MMG_BASIC_AUTH_CREDENTIALS") or "null"
    )
    RESEARCH_MODE_SELF_CALLBACK_FIRETEXT_BASIC_AUTH_CREDENTIALS = json.loads(
        os.environ.get("RESEARCH_MODE_SELF_CALLBACK_FIRETEXT_BASIC_AUTH_CREDENTIALS") or "null"
    )

    DVLA_API_BASE_URL = os.environ.get("DVLA_API_BASE_URL", "https://uat.driver-vehicle-licensing.api.gov.uk")
    DVLA_API_TLS_CIPHERS = os.environ.get("DVLA_API_TLS_CIPHERS")

    # We don't expect to have any zendesk reporting beyond this. If someone is looking here and thinking of adding
    # something new, let's consider a more holistic approach first please. We should be revisiting this approach in
    # Q1 2023.
    # Our manifest builder takes our JSON string from notifications-credentials and passes it through the Jinja2
    # `tojson` filter, which escapes things like ' < > to their \uxxxx form. We need to turn those back into
    # real characters. We do that by turning the env var unicode string to bytes and then decoding that back to
    # a unicode string via the unicode-escape encoding, which will automatically decode \uxxxx forms back to their
    # basic representation.
    ZENDESK_REPORTING = json.loads(os.environ.get("ZENDESK_REPORTING", "{}").encode().decode("unicode-escape"))

    NOTIFY_EMAIL_DOMAIN = os.environ.get("NOTIFY_EMAIL_DOMAIN")

    S3_BUCKET_CSV_UPLOAD = os.environ.get("S3_BUCKET_CSV_UPLOAD")
    S3_BUCKET_CONTACT_LIST = os.environ.get("S3_BUCKET_CONTACT_LIST")
    S3_BUCKET_TEMPLATE_EMAIL_FILES = os.environ.get("S3_BUCKET_TEMPLATE_EMAIL_FILES")

    S3_BUCKET_TEST_LETTERS = os.environ.get("S3_BUCKET_TEST_LETTERS")
    S3_BUCKET_LETTERS_PDF = os.environ.get("S3_BUCKET_LETTERS_PDF")
    S3_BUCKET_LETTERS_SCAN = os.environ.get("S3_BUCKET_LETTERS_SCAN")
    S3_BUCKET_INVALID_PDF = os.environ.get("S3_BUCKET_INVALID_PDF")
    S3_BUCKET_TRANSIENT_UPLOADED_LETTERS = os.environ.get("S3_BUCKET_TRANSIENT_UPLOADED_LETTERS")
    S3_BUCKET_LETTER_SANITISE = os.environ.get("S3_BUCKET_LETTER_SANITISE")
    S3_BUCKET_LETTER_ATTACHMENTS = os.environ.get("S3_BUCKET_LETTER_ATTACHMENTS", "local-letter-attachments")

    S3_BUCKET_REPORT_REQUESTS_DOWNLOAD = os.environ.get("S3_BUCKET_REPORT_REQUESTS_DOWNLOAD")

    S3_BUCKET_NOTIFICATION_DEEP_HISTORY = os.environ.get("S3_BUCKET_NOTIFICATION_DEEP_HISTORY")

    FROM_NUMBER = os.environ.get("FROM_NUMBER")
    API_RATE_LIMIT_ENABLED = os.environ.get("API_RATE_LIMIT_ENABLED", "1") == "1"

    TEST_LETTERS_FAKE_DELIVERY = os.environ.get("TEST_LETTERS_FAKE_DELIVERY", "1") == "1"
    REGISTER_FUNCTIONAL_TESTING_BLUEPRINT = os.environ.get("REGISTER_FUNCTIONAL_TESTING_BLUEPRINT", "0") == "1"
    SEND_ZENDESK_ALERTS_ENABLED = os.environ.get("SEND_ZENDESK_ALERTS_ENABLED", "0") == "1"
    CHECK_SLOW_TEXT_MESSAGE_DELIVERY = os.environ.get("CHECK_SLOW_TEXT_MESSAGE_DELIVERY", "0") == "1"
    WEEKLY_USER_RESEARCH_EMAIL_ENABLED = os.environ.get("WEEKLY_USER_RESEARCH_EMAIL_ENABLED", "0") == "1"

    NOTIFICATION_DEEP_HISTORY_MIN_AGE_DAYS = int(os.environ.get("NOTIFICATION_DEEP_HISTORY_MIN_AGE_DAYS", 365))
    NOTIFICATION_DEEP_HISTORY_MAX_HOURS_ARCHIVED_IN_RUN = int(
        os.environ.get("NOTIFICATION_DEEP_HISTORY_MAX_HOURS_ARCHIVED_IN_RUN", 24 * 10)
    )
    NOTIFICATION_DEEP_HISTORY_S3_KEY_PREFIX = os.environ.get("NOTIFICATION_DEEP_HISTORY_S3_KEY_PREFIX", "")
    NOTIFICATION_DEEP_HISTORY_DELETE_ARCHIVED = os.environ.get("NOTIFICATION_DEEP_HISTORY_DELETE_ARCHIVED", "1") == "1"

    REPORT_REQUEST_NOTIFICATIONS_TIMEOUT_MINUTES = 30
    REPORT_REQUEST_NOTIFICATIONS_CSV_BATCH_SIZE = 2500


######################
# Config overrides ###
######################


class Development(Config):
    DEBUG = True
    SQLALCHEMY_ECHO = False

    CELERY_WORKER_LOG_LEVEL = "INFO"

    CELERY = {
        **Config.CELERY,
        "broker_transport_options": {
            key: value for key, value in Config.CELERY["broker_transport_options"].items() if key != "predefined_queues"
        },
    }

    SERVER_NAME = os.getenv("SERVER_NAME")

    REDIS_ENABLED = os.getenv("REDIS_ENABLED") == "1"
    ENABLE_SQS_MESSAGE_GROUP_IDS = os.environ.get("ENABLE_SQS_MESSAGE_GROUP_IDS", "1") == "1"

    S3_BUCKET_CSV_UPLOAD = "development-notifications-csv-upload"
    S3_BUCKET_CONTACT_LIST = "development-contact-list"
    S3_BUCKET_TEMPLATE_EMAIL_FILES = "development-template-email-files"

    S3_BUCKET_TEST_LETTERS = "development-test-letters"
    S3_BUCKET_LETTERS_PDF = "development-letters-pdf"
    S3_BUCKET_LETTERS_SCAN = "development-letters-scan"
    S3_BUCKET_INVALID_PDF = "development-letters-invalid-pdf"
    S3_BUCKET_TRANSIENT_UPLOADED_LETTERS = "development-transient-uploaded-letters"
    S3_BUCKET_LETTER_SANITISE = "development-letters-sanitise"
    S3_BUCKET_LETTER_ATTACHMENTS = "development-letter-attachments"

    S3_BUCKET_REPORT_REQUESTS_DOWNLOAD = "development-report-requests-download"
    S3_BUCKET_NOTIFICATION_DEEP_HISTORY = "development-notification-deep-history"

    INTERNAL_CLIENT_API_KEYS = {
        Config.ADMIN_CLIENT_ID: ["dev-notify-secret-key"],
        Config.FUNCTIONAL_TESTS_CLIENT_ID: ["functional-tests-secret-key"],
    }

    SECRET_KEY = "dev-notify-secret-key"
    TOKEN_SECRET_KEY = "5YNWU0e_pN5ZyaSZvBd5uZb_sZlrVDFeOjiea6dq4zQ="
    DANGEROUS_SALT = "dev-notify-salt"
    ENCRYPTION_SECRET_KEY = "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA="

    MMG_INBOUND_SMS_CALLBACK_ALLOWED_BASIC_AUTH_CREDENTIALS = {
        "username": "$2b$04$JqCB477L3RTbIiENavb2EOPyv9dkWdL0XjSSCftcw7wynETJa/HgO",  # "testkey"
    }
    FIRETEXT_INBOUND_SMS_CALLBACK_ALLOWED_BASIC_AUTH_CREDENTIALS = {
        "notify": "$2b$04$JqCB477L3RTbIiENavb2EOPyv9dkWdL0XjSSCftcw7wynETJa/HgO",  # "testkey"
    }

    NOTIFY_ENVIRONMENT = "development"
    NOTIFY_EMAIL_DOMAIN = "notify.tools"

    SQLALCHEMY_DATABASE_URI = os.getenv("SQLALCHEMY_DATABASE_URI", "postgresql+psycopg2://localhost/notification_api")
    SQLALCHEMY_BINDS = {
        **Config.SQLALCHEMY_BINDS,
        "bulk": {
            **Config.SQLALCHEMY_BINDS["bulk"],
            "url": SQLALCHEMY_DATABASE_URI,
        },
    }
    REDIS_URL = os.getenv("REDIS_URL", "redis://localhost:6379/0")

    ANTIVIRUS_ENABLED = os.getenv("ANTIVIRUS_ENABLED") == "1"

    API_HOST_NAME = os.getenv("API_HOST_NAME", "http://localhost:6011")
    API_HOST_NAME_INTERNAL = os.getenv("API_HOST_NAME_INTERNAL", "http://localhost:6011")
    API_RATE_LIMIT_ENABLED = True
    DVLA_EMAIL_ADDRESSES = ["success@simulator.amazonses.com"]

    CBC_PROXY_ENABLED = False

    REGISTER_FUNCTIONAL_TESTING_BLUEPRINT = True

    FROM_NUMBER = "development"


class Test(Development):
    NOTIFY_EMAIL_DOMAIN = "test.notify.com"
    FROM_NUMBER = "testing"
    NOTIFY_ENVIRONMENT = "test"
    TESTING = True

    S3_BUCKET_CSV_UPLOAD = "test-notifications-csv-upload"
    S3_BUCKET_CONTACT_LIST = "test-contact-list"
    S3_BUCKET_TEMPLATE_EMAIL_FILES = "test-template-email-files"

    S3_BUCKET_TEST_LETTERS = "test-test-letters"
    S3_BUCKET_LETTERS_PDF = "test-letters-pdf"
    S3_BUCKET_LETTERS_SCAN = "test-letters-scan"
    S3_BUCKET_INVALID_PDF = "test-letters-invalid-pdf"
    S3_BUCKET_TRANSIENT_UPLOADED_LETTERS = "test-transient-uploaded-letters"
    S3_BUCKET_LETTER_SANITISE = "test-letters-sanitise"
    S3_BUCKET_LETTER_ATTACHMENTS = "test-letter-attachments"

    S3_BUCKET_REPORT_REQUESTS_DOWNLOAD = "test-report-requests-download"
    S3_BUCKET_NOTIFICATION_DEEP_HISTORY = "test-notification-deep-history"

    # when testing, the SQLALCHEMY_DATABASE_URI is used for the postgres server's location
    # but the database name is set in the _notify_db fixture
    SQLALCHEMY_RECORD_QUERIES = True

    CELERY = {
        **Config.CELERY,
        "broker_url": "you-forgot-to-mock-celery-in-your-tests://",
        "broker_transport": None,
        "broker_transport_options": {
            key: value for key, value in Config.CELERY["broker_transport_options"].items() if key != "predefined_queues"
        },
    }

    ANTIVIRUS_ENABLED = True

    API_RATE_LIMIT_ENABLED = True
    API_HOST_NAME = "http://localhost:6011"
    API_HOST_NAME_INTERNAL = "http://localhost:6011"

    SMS_INBOUND_WHITELIST = ["203.0.113.195"]
    TEMPLATE_PREVIEW_API_HOST = "http://localhost:9999"

    MMG_URL = "https://example.com/mmg"
    FIRETEXT_URL = "https://example.com/firetext"

    CBC_PROXY_ENABLED = True
    DVLA_EMAIL_ADDRESSES = ["success@simulator.amazonses.com", "success+2@simulator.amazonses.com"]

    DVLA_API_BASE_URL = "https://test-dvla-api.com"

    REGISTER_FUNCTIONAL_TESTING_BLUEPRINT = True

    SEND_LETTERS_ENABLED = True

    SEND_ZENDESK_ALERTS_ENABLED = True

    ASSET_PATH = "https://static.test.notifynl.nl/"


class CloudFoundryConfig(Config):
    pass


# CloudFoundry sandbox
class Sandbox(CloudFoundryConfig):
    NOTIFY_EMAIL_DOMAIN = "notify.works"
    NOTIFY_ENVIRONMENT = "sandbox"
    S3_BUCKET_CSV_UPLOAD = "cf-sandbox-notifications-csv-upload"
    S3_BUCKET_CONTACT_LIST = "cf-sandbox-contact-list"
    S3_BUCKET_LETTERS_PDF = "cf-sandbox-letters-pdf"
    S3_BUCKET_TEST_LETTERS = "cf-sandbox-test-letters"
    S3_BUCKET_LETTERS_SCAN = "cf-sandbox-letters-scan"
    S3_BUCKET_INVALID_PDF = "cf-sandbox-letters-invalid-pdf"
    FROM_NUMBER = "sandbox"


################
### NotifyNL ###
################
NL_PREFIX = "notifynl"


class QueueNamesNL(QueueNames):
    MESSAGEBOX = "messagebox-tasks"

    @staticmethod
    def all_queues():
        return QueueNames.all_queues() + [QueueNamesNL.MESSAGEBOX]

    @staticmethod
    def predefined_queues(prefix, aws_region, aws_account_id, endpoint_url=None):
        base = endpoint_url or f"https://sqs.{aws_region}.amazonaws.com"
        return {
            f"{prefix}{queue}": {"url": f"{base}/{aws_account_id}/{prefix}{queue}"}
            for queue in list(set(QueueNamesNL.all_queues() + QueueNamesNL.external_queues()))
        }


class TaskNamesNL(TaskNames):
    MESSAGEBOX_DELIVER = "messagebox.deliver"
    MESSAGEBOX_PROCESS_CALLBACKS = "messagebox.process-callbacks"
    MESSAGEBOX_SCAN_ATTACHMENTS = "messagebox.virus-scan"
    MESSAGEBOX_VIRUS_SCAN_SUCCESS = "messagebox.virus-scan-success"
    MESSAGEBOX_VIRUS_SCAN_ERROR = "messagebox.virus-scan-error"
    MESSAGEBOX_VIRUS_SCAN_FAILED = "messagebox.virus-scan-failed"
    MESSAGEBOX_PROCESS_UNPROCESSED = "messagebox.process-unprocessed"
    MESSAGEBOX_CHECK_STILL_PENDING = "messagebox.check-still-pending"
    MESSAGEBOX_CHECK_SENDING_STATUS = "messagebox.check-sending-status"
    MESSAGEBOX_ALERT_TECHNICAL_FAILURES = "messagebox.alert-technical-failures"
    DELIVER_LETTER_VIA_PROVIDER = "deliver-letter-via-provider"
    CHECK_LETTER_ENDPOINT_CONNECTION = "check-letter-endpoint-connection"
    DISPATCH_STRANDED_LETTERS = "dispatch-stranded-letters"
    CHECK_LETTERS_STUCK_SENDING = "check-letters-stuck-sending"
    CHECK_PROVIDER_LETTERS_IN_TECHNICAL_FAILURE = "check-provider-letters-in-technical-failure"
    PROCESS_LETTER_PROVIDER_STATUS = "process-letter-provider-status"
    REPLAY_CREATED_NOTIFICATIONS = "replay-created-notifications-nl"
    # Precompiled letters submitted as multiple PDFs, merged into one letter before delivery -
    # own dedicated task flow, parallel to (and independent of) the single-PDF SCAN_FILE/
    # SANITISE_LETTER/PROCESS_VIRUS_SCAN_* flow above.
    SCAN_LETTER_PARTS = "scan-letter-parts"
    SANITISE_LETTER_PARTS = "sanitise-letter-parts"
    SANITISE_AND_MERGE_LETTER_PARTS = "sanitise-and-merge-letter-parts"
    PROCESS_VIRUS_SCAN_FAILED_LETTER_PARTS = "process-virus-scan-failed-letter-parts"
    PROCESS_VIRUS_SCAN_ERROR_LETTER_PARTS = "process-virus-scan-error-letter-parts"
    # Ad-hoc PDF attachments submitted alongside a templated-letter send (distinct from the
    # template's own fixed letter_attachment, and from the SCAN_LETTER_PARTS flow above,
    # which is precompiled-letter-specific) - names must match notifications-antivirus's
    # TaskNames entries of the same name exactly, since celery routes on these literal
    # strings across services.
    SCAN_LETTER_ATTACHMENTS = "scan-letter-attachments"
    PROCESS_VIRUS_SCAN_SUCCESS_LETTER_ATTACHMENTS = "process-virus-scan-success-letter-attachments"
    PROCESS_VIRUS_SCAN_FAILED_LETTER_ATTACHMENTS = "process-virus-scan-failed-letter-attachments"
    PROCESS_VIRUS_SCAN_ERROR_LETTER_ATTACHMENTS = "process-virus-scan-error-letter-attachments"


# Beat tasks that only make sense when letters are delivered through notifynl-dvla-service. Print provider letters
# have their own alerts (check-letters-stuck-sending, check-provider-letters-in-technical-failure) instead of the
# DVLA-runbook ones.
DVLA_LETTER_BEAT_TASKS = (
    "check-time-to-collate-letters",
    "change-dvla-api-key",
    "change-dvla-password",
    "raise-alert-if-letter-notifications-still-sending",
    "check-if-letters-in-technical-failure",
)


def build_letter_beat_schedule(beat_schedule, delivery_via_providers, collation_frequency):
    """
    Letters go either through notifynl-dvla-service (DVLA collation) or straight to each organisation's print
    provider (app/celery/letter_provider_tasks.py), never both, depending on LETTER_DELIVERY_VIA_PROVIDERS.
    """
    schedule = {key: value for key, value in beat_schedule.items() if key not in DVLA_LETTER_BEAT_TASKS}
    if delivery_via_providers:
        schedule[TaskNamesNL.DISPATCH_STRANDED_LETTERS] = {
            "task": TaskNamesNL.DISPATCH_STRANDED_LETTERS,
            "schedule": crontab(minute="*/5"),
            "options": {"queue": QueueNamesNL.PERIODIC},
        }
        schedule[TaskNamesNL.CHECK_LETTERS_STUCK_SENDING] = {
            "task": TaskNamesNL.CHECK_LETTERS_STUCK_SENDING,
            "schedule": crontab(hour=9, minute=15),
            "options": {"queue": QueueNamesNL.PERIODIC},
        }
        schedule[TaskNamesNL.CHECK_PROVIDER_LETTERS_IN_TECHNICAL_FAILURE] = {
            "task": TaskNamesNL.CHECK_PROVIDER_LETTERS_IN_TECHNICAL_FAILURE,
            "schedule": crontab(hour=7, minute=0),
            "options": {"queue": QueueNamesNL.PERIODIC},
        }
    else:
        schedule |= {key: value for key, value in beat_schedule.items() if key in DVLA_LETTER_BEAT_TASKS}
        schedule["check-time-to-collate-letters"] = {
            "task": "check-time-to-collate-letters",
            "schedule": crontab(minute=collation_frequency),
            "options": {"queue": QueueNamesNL.PERIODIC},
        }
    return schedule


# Logius's pre-production GLOBE ebMS endpoints (preprod-globe-ebms-internet, ...). A `*` matches within one DNS label.
PREPROD_GLOBE_EBMS_HOSTS = "preprod-globe-ebms-*.procesinfrastructuur.nl"


def _comma_separated(value: str | None, default: tuple[str, ...]) -> tuple[str, ...]:
    """A comma-separated env value as a tuple, or the default when the variable is unset or empty."""
    items = tuple(item.strip() for item in (value or "").split(",") if item.strip())
    return items or default


class ConfigNL(Config):
    """
    Overrides for NotifyNL usage
    """

    # Falls back to API_HOST_NAME so an image with this fallback deployed
    # ahead of a chart release that actually sets API_HOST_NAME_INTERNAL
    # doesn't regress -- see notifynl-full's configmaps.yaml.
    API_HOST_NAME_INTERNAL = os.getenv("API_HOST_NAME_INTERNAL", os.getenv("API_HOST_NAME"))

    TIMEZONE = os.getenv("TZ", "Europe/Amsterdam")

    NOTIFY_EMAIL_DOMAIN = os.environ.get("NOTIFY_EMAIL_DOMAIN", "notifynl.nl")
    FROM_NUMBER = os.environ.get("FROM_NUMBER", "NOTIFYNLD")
    NOTIFY_SUPPORT_EMAIL_ADDRESS = "info@worth.nl"

    # Spryng setup
    SPRYNG_URL = os.environ.get("SPRYNG_URL", "https://rest.spryngsms.com/v1/messages")
    SPRYNG_API_KEY = os.getenv("SPRYNG_API_KEY")
    # Spryng Callback URL for delivery receipts
    # At the moment, Spryng only supports callbacks to a URL configured on their
    # dashboard, so SPRYNG_RECEIPT_URL is deliberately not read from the environment.

    # Celery overrides
    BROKER_TRANSPORT_OPTIONS = {
        key: value for key, value in Config.CELERY["broker_transport_options"].items() if key != "predefined_queues"
    }

    # Deliver letters straight to each organisation's print provider (Pingen or its own REST endpoint) instead of
    # through notifynl-dvla-service. Off until an environment's letter providers are configured.
    LETTER_DELIVERY_VIA_PROVIDERS = os.getenv("LETTER_DELIVERY_VIA_PROVIDERS", "0") == "1"
    LETTER_COLLATION_FREQUENCY = os.getenv("LETTER_COLLATION_FREQUENCY", "*/5")

    BEAT_SCHEDULE = build_letter_beat_schedule(
        Config.CELERY["beat_schedule"], LETTER_DELIVERY_VIA_PROVIDERS, LETTER_COLLATION_FREQUENCY
    )

    # The ebms-adapter has no true push callback -- delivery status is retrieved by polling the ebms-adapter for
    # unprocessed messages. 5 minutes matches the existing tend-providers-back-to-middle cadence and balances adapter
    # load against citizen-facing delivery-status latency.
    MESSAGEBOX_POLL_FREQUENCY = os.getenv("MESSAGEBOX_POLL_FREQUENCY", "*/5")

    BEAT_SCHEDULE["messagebox-process-unprocessed"] = {
        "task": TaskNamesNL.MESSAGEBOX_PROCESS_UNPROCESSED,
        "schedule": crontab(minute=MESSAGEBOX_POLL_FREQUENCY),
        "options": {"queue": QueueNamesNL.PERIODIC},
    }

    BEAT_SCHEDULE["messagebox-check-still-pending"] = {
        "task": TaskNamesNL.MESSAGEBOX_CHECK_STILL_PENDING,
        "schedule": crontab(minute=0),  # hourly
        "options": {"queue": QueueNamesNL.PERIODIC},
    }

    # Messagebox notifications still in `sending` after this go to technical-failure (messagebox-no-result): the same
    # 3 days as SENDING_NOTIFICATIONS_TIMEOUT_PERIOD for email and SMS. Read from the class, not current_app.config,
    # since the tests run on the upstream Test config.
    MESSAGEBOX_SENDING_TIMEOUT_PERIOD = 259200  # 3 days

    # Picks up ebms-core's delivery failures (no async BerichtVerwerkResponse ever comes for those) and times out
    # `sending` after MESSAGEBOX_SENDING_TIMEOUT_PERIOD, at the same cadence as the unprocessed-envelope poll above.
    BEAT_SCHEDULE["messagebox-check-sending-status"] = {
        "task": TaskNamesNL.MESSAGEBOX_CHECK_SENDING_STATUS,
        "schedule": crontab(minute=MESSAGEBOX_POLL_FREQUENCY),
        "options": {"queue": QueueNamesNL.PERIODIC},
    }

    # Must stay on the hour: the alert reports the previous whole hour, so any other cadence reports a failure twice
    # or never.
    BEAT_SCHEDULE["messagebox-alert-technical-failures"] = {
        "task": TaskNamesNL.MESSAGEBOX_ALERT_TECHNICAL_FAILURES,
        "schedule": crontab(minute=0),
        "options": {"queue": QueueNamesNL.PERIODIC},
    }

    # Same schedule, NL task: re-sends a notification at most once an hour and never deletes it when the enqueue
    # fails (app/celery/scheduled_tasks_nl.py). A new dict, because BEAT_SCHEDULE shares its entries with Config's.
    BEAT_SCHEDULE["replay-created-notifications"] = {
        **BEAT_SCHEDULE["replay-created-notifications"],
        "task": TaskNamesNL.REPLAY_CREATED_NOTIFICATIONS,
    }

    CELERY_IMPORTS = Config.CELERY["imports"] + [
        "app.celery.messagebox_tasks",
        "app.celery.messagebox_scheduled_tasks",
        "app.celery.letter_provider_tasks",
        "app.celery.scheduled_tasks_nl",
    ]

    # Workers exit on a lost broker connection instead of reconnecting in-process, so Kubernetes restarts them.
    # Celery's in-process reconnect resets the event-loop hub, and with kombu >= 5.6.1 the new SQS channel then never
    # polls again while the process looks healthy (celery/kombu#2768, still open in kombu 5.7.0). Only the worker
    # consumer reads these two settings; startup keeps retrying.
    CELERY_FAIL_FAST_ON_BROKER_LOSS = {
        "broker_connection_retry": False,
        "broker_connection_retry_on_startup": True,
    }

    # Celery replaces a pool process whose resident memory has passed this many KiB once its current task is done, so
    # a slowly growing worker recycles before its container hits the memory limit and is OOMKilled mid-task. Only the
    # pool processes are replaced, not the main worker process. No limit unless the deployment sets it.
    CELERY_RECYCLE_ON_MEMORY = (
        {"worker_max_memory_per_child": int(os.environ["CELERYD_WORKER_MAX_MEMORY_PER_CHILD"])}
        if os.getenv("CELERYD_WORKER_MAX_MEMORY_PER_CHILD")
        else {}
    )

    CELERY = {
        **Config.CELERY,
        **CELERY_FAIL_FAST_ON_BROKER_LOSS,
        **CELERY_RECYCLE_ON_MEMORY,
        "broker_transport_options": BROKER_TRANSPORT_OPTIONS,
        "beat_schedule": BEAT_SCHEDULE,
        "imports": CELERY_IMPORTS,
    }

    # Letter providers: organisation admins configure their own REST endpoint, so only https URLs resolving to
    # public addresses are allowed (see app/letters_nl/url_validation.py). Local development only: allow http and
    # private hosts, for the local letter endpoint stub.
    LETTER_ENDPOINT_ALLOW_INSECURE = False

    # Pingen, the default letter provider (app/clients/letter/pingen.py). Staging unless configured otherwise: letters
    # sent to Pingen's staging environment are never printed.
    PINGEN_API_URL = os.getenv("PINGEN_API_URL", "https://api-staging.pingen.com")
    PINGEN_IDENTITY_URL = os.getenv("PINGEN_IDENTITY_URL", "https://identity-staging.pingen.com")
    PINGEN_CLIENT_ID = os.getenv("PINGEN_CLIENT_ID")
    PINGEN_CLIENT_SECRET = os.getenv("PINGEN_CLIENT_SECRET")
    PINGEN_ORGANISATION_ID = os.getenv("PINGEN_ORGANISATION_ID")
    PINGEN_WEBHOOK_SIGNING_KEY = os.getenv("PINGEN_WEBHOOK_SIGNING_KEY")
    PINGEN_DELIVERY_PRODUCT = os.getenv("PINGEN_DELIVERY_PRODUCT", "cheap")
    PINGEN_PRINT_MODE = os.getenv("PINGEN_PRINT_MODE", "simplex")
    PINGEN_PRINT_SPECTRUM = os.getenv("PINGEN_PRINT_SPECTRUM", "color")

    # Client-side SSL setup for service callbacks and letter REST endpoints (see app/utils_nl.py)
    # Per-hostname client certificates, named "<hostname with dots replaced by dashes>.pem"
    SSL_CERT_DIR = os.getenv("SSL_CERT_DIR", "/ssl")
    # Client certificate for hosts without their own, unless listed in the comma-separated excluded hostnames
    SSL_DEFAULT_CLIENT_CERT = os.getenv("SSL_DEFAULT_CLIENT_CERT")
    SSL_DEFAULT_CLIENT_CERT_EXCLUDED_HOSTNAMES = frozenset(
        hostname.strip().lower()
        for hostname in os.getenv("SSL_DEFAULT_CLIENT_CERT_EXCLUDED_HOSTNAMES", "").split(",")
        if hostname.strip()
    )
    # CA bundle for verifying those hosts' server certificates; notifynl-full sets CURL_CA_BUNDLE to its trust bundle
    SSL_CA_BUNDLE = os.getenv("CURL_CA_BUNDLE")

    # these should always add up to 100%
    SMS_PROVIDER_RESTING_POINTS = {"mmg": 0, "firetext": 0, "spryng": 100}

    ########################
    # Template overrides ###
    ########################
    # See:
    # - migrations_nl/versions/0001_add_notifynl_templates.py
    # - migrations_nl/versions/0002_additional_notifynl_templates.py
    ALREADY_REGISTERED_EMAIL_TEMPLATE_ID = "bb3c17a8-6009-4f67-a943-353982c15c98"
    BROADCAST_INVITATION_EMAIL_TEMPLATE_ID = "86761e21-b39c-43e1-a06b-a3340bc2bc7a"
    CHANGE_EMAIL_CONFIRMATION_TEMPLATE_ID = "9eefb5bf-f1fb-46ce-9079-691260b0af9b"
    EMAIL_2FA_TEMPLATE_ID = "320a5f19-600f-451e-9646-11206c69828d"
    INVITATION_EMAIL_TEMPLATE_ID = "b24bf0fa-dd64-4105-867c-4ed529e12df3"
    NEW_USER_EMAIL_VERIFICATION_TEMPLATE_ID = "afd325cd-c83e-4b0b-8426-7acb9c0aa62b"
    ORGANISATION_INVITATION_EMAIL_TEMPLATE_ID = "dfd254da-39d1-468f-bd0d-2c9e017c13a6"
    PASSWORD_RESET_TEMPLATE_ID = "4cc48b09-62d0-473f-8514-3023b306a0fb"
    REPLY_TO_EMAIL_ADDRESS_VERIFICATION_TEMPLATE_ID = "fcf9095b-d1e3-46d9-b44f-752887c09322"
    SERVICE_NOW_LIVE_TEMPLATE_ID = "ec92ba79-222b-46f1-944a-79b3c072234d"
    SMS_CODE_TEMPLATE_ID = "f8209d70-9aa2-4a8c-89f9-00514492fa27"

    # Dutch phones
    # TODO: once the unit tests are fixed, simulate these Dutch numbers instead of the UK ones:
    # +31612345678, +31623456789 and +31634567890

    ASSET_PATH = "https://static.notifynl.nl/"

    # NotifyNL-specific buckets
    # *Names overriden in environment-specific configs, but default to empty string to avoid accidents*
    S3_BUCKET_MESSAGEBOX_SCAN = ""
    S3_BUCKET_MESSAGEBOX_ATTACHMENTS = ""
    S3_BUCKET_MESSAGEBOX_INVALID = ""

    # EbMS adapter
    EBMS_ADAPTER_URL = os.getenv("EBMS_ADAPTER_URL", "http://localhost:8080")
    # MijnOverheid Berichtenbox 2.0 GLOBE-R-BV contract constants.
    # NotifyNL connects to Logius as an intermediary (one CPA, sending on
    # behalf of many client organisations -- see Logius's "Technische
    # Aansluithandleiding MijnOverheid Berichtenbox", section 1.2). The ebMS
    # envelope's fromPartyId/toPartyId are therefore the two fixed parties
    # named in that CPA (Worth Ventures and Logius), the same for every
    # message -- NOT derived from the notification's recipient or service.
    # The per-client-organisation OIN (e.g. Gemeente Den Haag) is carried in
    # the message body's BerichtLeverancierID instead (see service.oin usage
    # in app/clients/messagebox/ebms_adapter.py).
    EBMS_BERICHTENBOX_CPA_ID = os.getenv("EBMS_BERICHTENBOX_CPA_ID")
    EBMS_BERICHTENBOX_ACTION = os.getenv("EBMS_BERICHTENBOX_ACTION", "GLOBE-R-BV-Request")
    EBMS_BERICHTENBOX_FROM_PARTY_ID = os.getenv("EBMS_BERICHTENBOX_FROM_PARTY_ID")
    EBMS_BERICHTENBOX_TO_PARTY_ID = os.getenv("EBMS_BERICHTENBOX_TO_PARTY_ID")
    # Literal BerichtType name -- must match a message type pre-configured and
    # activated for this OIN in Logius's Berichtenbox Leveranciersportaal (a
    # separate admin portal from the CPA/ebMS transport setup); it is not
    # free text, and the generic ebms_adapter_client default ("bericht") is
    # not itself a registered type in any known environment.
    EBMS_BERICHTENBOX_MESSAGE_TYPE = os.getenv("EBMS_BERICHTENBOX_MESSAGE_TYPE", "bericht")
    # Messagebox CPAs managed in platform admin (app/messagebox/cpa_nl.py). EBMS_PUBLIC_ENDPOINT is this environment's
    # own ebMS endpoint: a CPA naming any other endpoint for us would send Logius's replies to another environment, so
    # selecting a CPA is refused while it's unset. The host allowlists name the Logius endpoints a CPA may deliver to,
    # per purpose: `live` (normal API keys) and `team` (team keys, Logius pre-production). Only ProdNL allows
    # Logius's production endpoint; everywhere else both purposes are pre-production only.
    EBMS_PUBLIC_ENDPOINT = os.getenv("EBMS_PUBLIC_ENDPOINT", "")
    EBMS_LIVE_ENDPOINT_HOSTS = _comma_separated(os.getenv("EBMS_LIVE_ENDPOINT_HOSTS"), (PREPROD_GLOBE_EBMS_HOSTS,))
    EBMS_PREPROD_ENDPOINT_HOSTS = _comma_separated(
        os.getenv("EBMS_PREPROD_ENDPOINT_HOSTS"), (PREPROD_GLOBE_EBMS_HOSTS,)
    )


class DevNL(ConfigNL):
    DEBUG = True
    SQLALCHEMY_ECHO = False

    LETTER_ENDPOINT_ALLOW_INSECURE = True

    # The devcontainer no longer runs notifynl-dvla-service, so local letters go straight to the print providers
    # (stubbed by Mockoon below) unless the env says otherwise.
    LETTER_DELIVERY_VIA_PROVIDERS = os.getenv("LETTER_DELIVERY_VIA_PROVIDERS", "1") == "1"

    # Third-party APIs point at the devcontainer's Mockoon stub (meta-repo .devcontainer/config/mockoon) rather than the
    # real SMS providers and Pingen's staging environment, unless the env says otherwise.
    MMG_URL = os.getenv("MMG_URL", "http://localhost:6300/mmg")
    FIRETEXT_URL = os.getenv("FIRETEXT_URL", "http://localhost:6300/firetext")
    SPRYNG_URL = os.getenv("SPRYNG_URL", "http://localhost:6300/spryng")
    PINGEN_API_URL = os.getenv("PINGEN_API_URL", "http://localhost:6300/pingen/api")
    PINGEN_IDENTITY_URL = os.getenv("PINGEN_IDENTITY_URL", "http://localhost:6300/pingen/identity")
    PINGEN_CLIENT_ID = os.getenv("PINGEN_CLIENT_ID", "stub")
    PINGEN_CLIENT_SECRET = os.getenv("PINGEN_CLIENT_SECRET", "stub")
    PINGEN_ORGANISATION_ID = os.getenv("PINGEN_ORGANISATION_ID", "00000000-0000-0000-0000-000000000000")

    # Local development reaches the Test environment's ebms-core through a port-forward (scripts/port-forward-ebms.sh),
    # so its CPAs name the Test endpoint as ours.
    EBMS_PUBLIC_ENDPOINT = os.getenv("EBMS_PUBLIC_ENDPOINT", "https://ebms.test.notifynl.nl/ebms")

    # Mockoon's MMG and Firetext delivery receipts (and research mode's own) authenticate as notify:testkey
    MMG_DELIVERY_STATUS_CALLBACK_ALLOWED_BASIC_AUTH_CREDENTIALS = json.loads(
        os.getenv("MMG_DELIVERY_STATUS_CALLBACK_ALLOWED_BASIC_AUTH_CREDENTIALS")
        or '{"notify": "$2b$04$JqCB477L3RTbIiENavb2EOPyv9dkWdL0XjSSCftcw7wynETJa/HgO"}'
    )
    FIRETEXT_DELIVERY_STATUS_CALLBACK_ALLOWED_BASIC_AUTH_CREDENTIALS = json.loads(
        os.getenv("FIRETEXT_DELIVERY_STATUS_CALLBACK_ALLOWED_BASIC_AUTH_CREDENTIALS")
        or '{"notify": "$2b$04$JqCB477L3RTbIiENavb2EOPyv9dkWdL0XjSSCftcw7wynETJa/HgO"}'
    )
    RESEARCH_MODE_SELF_CALLBACK_MMG_BASIC_AUTH_CREDENTIALS = json.loads(
        os.getenv("RESEARCH_MODE_SELF_CALLBACK_MMG_BASIC_AUTH_CREDENTIALS") or '["notify", "testkey"]'
    )
    RESEARCH_MODE_SELF_CALLBACK_FIRETEXT_BASIC_AUTH_CREDENTIALS = json.loads(
        os.getenv("RESEARCH_MODE_SELF_CALLBACK_FIRETEXT_BASIC_AUTH_CREDENTIALS") or '["notify", "testkey"]'
    )

    CELERY_WORKER_LOG_LEVEL = "INFO"

    # kombu's SQS transport builds its boto3 endpoint_url straight from broker_url +
    # is_secure, ignoring AWS_ENDPOINT_URL entirely, so the ministack endpoint has to be
    # set here explicitly rather than relying on the env var like other AWS clients do.
    CELERY = {
        **ConfigNL.CELERY,
        # ConfigNL's schedule was built for its own LETTER_DELIVERY_VIA_PROVIDERS, so rebuild it for ours
        "beat_schedule": build_letter_beat_schedule(
            ConfigNL.CELERY["beat_schedule"], LETTER_DELIVERY_VIA_PROVIDERS, ConfigNL.LETTER_COLLATION_FREQUENCY
        ),
        "broker_url": os.getenv("AWS_ENDPOINT_URL", "http://ministack:4566"),
        "broker_transport_options": {
            **ConfigNL.CELERY["broker_transport_options"],
            "is_secure": False,
            # ministack's default test account ID (000000000000), not
            # Config.AWS_ACCOUNT_ID's real-AWS-shaped default -- confirmed
            # against a live ministack container.
            "predefined_queues": QueueNamesNL.predefined_queues(
                Config.NOTIFICATION_QUEUE_PREFIX,
                Config.AWS_REGION,
                "000000000000",
                endpoint_url="http://ministack:4566",
            ),
        },
        # overrides ConfigNL.CELERY's inherited (upstream-only) task_queues, which is built
        # from base QueueNames.all_queues() and would otherwise never declare the NL-only
        # messagebox queue for local celery workers to consume from.
        "task_queues": [Queue(queue, Exchange("default"), routing_key=queue) for queue in QueueNamesNL.all_queues()],
    }

    SERVER_NAME = os.getenv("SERVER_NAME")

    REDIS_ENABLED = os.getenv("REDIS_ENABLED") == "1"

    NOTIFY_ENVIRONMENT = "development"

    S3_BUCKET_CSV_UPLOAD = f"{NL_PREFIX}-{NOTIFY_ENVIRONMENT}-csv-upload"
    S3_BUCKET_CONTACT_LIST = f"{NL_PREFIX}-{NOTIFY_ENVIRONMENT}-contact-list"
    S3_BUCKET_TEST_LETTERS = f"{NL_PREFIX}-{NOTIFY_ENVIRONMENT}-test-letters"
    S3_BUCKET_LETTERS_PDF = f"{NL_PREFIX}-{NOTIFY_ENVIRONMENT}-letters-pdf"
    S3_BUCKET_LETTERS_SCAN = f"{NL_PREFIX}-{NOTIFY_ENVIRONMENT}-letters-scan"
    S3_BUCKET_INVALID_PDF = f"{NL_PREFIX}-{NOTIFY_ENVIRONMENT}-letters-invalid-pdf"
    S3_BUCKET_TRANSIENT_UPLOADED_LETTERS = f"{NL_PREFIX}-{NOTIFY_ENVIRONMENT}-transient-uploaded-letters"
    S3_BUCKET_LETTER_SANITISE = f"{NL_PREFIX}-{NOTIFY_ENVIRONMENT}-letters-sanitise"
    S3_BUCKET_REPORT_REQUESTS_DOWNLOAD = f"{NL_PREFIX}-{NOTIFY_ENVIRONMENT}-report-requests-download"
    S3_BUCKET_TEMPLATE_EMAIL_FILES = f"{NL_PREFIX}-{NOTIFY_ENVIRONMENT}-template-email-files"
    S3_BUCKET_MESSAGEBOX_SCAN = f"{NL_PREFIX}-{NOTIFY_ENVIRONMENT}-messagebox-scan"
    S3_BUCKET_MESSAGEBOX_ATTACHMENTS = f"{NL_PREFIX}-{NOTIFY_ENVIRONMENT}-messagebox-attachments"
    S3_BUCKET_MESSAGEBOX_INVALID = f"{NL_PREFIX}-{NOTIFY_ENVIRONMENT}-messagebox-invalid"

    INTERNAL_CLIENT_API_KEYS = {
        Config.ADMIN_CLIENT_ID: ["dev-notify-secret-key"],
        Config.FUNCTIONAL_TESTS_CLIENT_ID: ["functional-tests-secret-key"],
    }

    SECRET_KEY = "dev-notify-secret-key"
    DANGEROUS_SALT = "dev-notify-salt"
    ENCRYPTION_SECRET_KEY = "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA="

    MMG_INBOUND_SMS_AUTH = ["testkey"]
    MMG_INBOUND_SMS_USERNAME = ["username"]

    NOTIFY_EMAIL_DOMAIN = "dev.notifynl.nl"

    SQLALCHEMY_DATABASE_URI = os.getenv("SQLALCHEMY_DATABASE_URI", "postgresql://localhost/notification_api")
    REDIS_URL = os.getenv("REDIS_URL", "redis://localhost:6379/0")

    ANTIVIRUS_ENABLED = os.getenv("ANTIVIRUS_ENABLED") == "1"

    API_HOST_NAME = os.getenv("API_HOST_NAME", "http://localhost:6011")
    API_HOST_NAME_INTERNAL = os.getenv("API_HOST_NAME_INTERNAL", "http://localhost:6011")
    API_RATE_LIMIT_ENABLED = True
    DVLA_EMAIL_ADDRESSES = ["success@simulator.amazonses.com"]

    REGISTER_FUNCTIONAL_TESTING_BLUEPRINT = True

    FROM_NUMBER = "development"
    ASSET_PATH = "https://static.test.notifynl.nl/"


class TestNL(ConfigNL):
    NOTIFY_EMAIL_DOMAIN = "test.notifynl.nl"
    FROM_NUMBER = "NOTIFYNLT"
    NOTIFY_ENVIRONMENT = "test"

    S3_BUCKET_CSV_UPLOAD = f"{NL_PREFIX}-{NOTIFY_ENVIRONMENT}-csv-upload"
    S3_BUCKET_CONTACT_LIST = f"{NL_PREFIX}-{NOTIFY_ENVIRONMENT}-contact-list"
    S3_BUCKET_TEST_LETTERS = f"{NL_PREFIX}-{NOTIFY_ENVIRONMENT}-test-letters"
    S3_BUCKET_LETTERS_PDF = f"{NL_PREFIX}-{NOTIFY_ENVIRONMENT}-letters-pdf"
    S3_BUCKET_LETTERS_SCAN = f"{NL_PREFIX}-{NOTIFY_ENVIRONMENT}-letters-scan"
    S3_BUCKET_INVALID_PDF = f"{NL_PREFIX}-{NOTIFY_ENVIRONMENT}-letters-invalid-pdf"
    S3_BUCKET_TRANSIENT_UPLOADED_LETTERS = f"{NL_PREFIX}-{NOTIFY_ENVIRONMENT}-transient-uploaded-letters"
    S3_BUCKET_LETTER_SANITISE = f"{NL_PREFIX}-{NOTIFY_ENVIRONMENT}-letters-sanitise"
    S3_BUCKET_REPORT_REQUESTS_DOWNLOAD = f"{NL_PREFIX}-{NOTIFY_ENVIRONMENT}-report-requests-download"
    S3_BUCKET_TEMPLATE_EMAIL_FILES = f"{NL_PREFIX}-{NOTIFY_ENVIRONMENT}-template-email-files"
    S3_BUCKET_MESSAGEBOX_SCAN = f"{NL_PREFIX}-{NOTIFY_ENVIRONMENT}-messagebox-scan"
    S3_BUCKET_MESSAGEBOX_ATTACHMENTS = f"{NL_PREFIX}-{NOTIFY_ENVIRONMENT}-messagebox-attachments"
    S3_BUCKET_MESSAGEBOX_INVALID = f"{NL_PREFIX}-{NOTIFY_ENVIRONMENT}-messagebox-invalid"
    ASSET_PATH = "https://static.test.notifynl.nl/"
    API_RATE_LIMIT_ENABLED = True


class AccNL(ConfigNL):
    NOTIFY_EMAIL_DOMAIN = "acc.notifynl.nl"
    FROM_NUMBER = "NOTIFYNLA"
    NOTIFY_ENVIRONMENT = "acceptance"

    S3_BUCKET_CSV_UPLOAD = f"{NL_PREFIX}-{NOTIFY_ENVIRONMENT}-csv-upload"
    S3_BUCKET_CONTACT_LIST = f"{NL_PREFIX}-{NOTIFY_ENVIRONMENT}-contact-list"
    S3_BUCKET_TEST_LETTERS = f"{NL_PREFIX}-{NOTIFY_ENVIRONMENT}-test-letters"
    S3_BUCKET_LETTERS_PDF = f"{NL_PREFIX}-{NOTIFY_ENVIRONMENT}-letters-pdf"
    S3_BUCKET_LETTERS_SCAN = f"{NL_PREFIX}-{NOTIFY_ENVIRONMENT}-letters-scan"
    S3_BUCKET_INVALID_PDF = f"{NL_PREFIX}-{NOTIFY_ENVIRONMENT}-letters-invalid-pdf"
    S3_BUCKET_TRANSIENT_UPLOADED_LETTERS = f"{NL_PREFIX}-{NOTIFY_ENVIRONMENT}-transient-uploaded-letters"
    S3_BUCKET_LETTER_SANITISE = f"{NL_PREFIX}-{NOTIFY_ENVIRONMENT}-letters-sanitise"
    S3_BUCKET_REPORT_REQUESTS_DOWNLOAD = f"{NL_PREFIX}-{NOTIFY_ENVIRONMENT}-report-requests-download"
    S3_BUCKET_TEMPLATE_EMAIL_FILES = f"{NL_PREFIX}-{NOTIFY_ENVIRONMENT}-template-email-files"
    S3_BUCKET_MESSAGEBOX_SCAN = f"{NL_PREFIX}-{NOTIFY_ENVIRONMENT}-messagebox-scan"
    S3_BUCKET_MESSAGEBOX_ATTACHMENTS = f"{NL_PREFIX}-{NOTIFY_ENVIRONMENT}-messagebox-attachments"
    S3_BUCKET_MESSAGEBOX_INVALID = f"{NL_PREFIX}-{NOTIFY_ENVIRONMENT}-messagebox-invalid"

    REGISTER_FUNCTIONAL_TESTING_BLUEPRINT = False
    API_RATE_LIMIT_ENABLED = True


class ProdNL(ConfigNL):
    DEBUG = False

    PINGEN_API_URL = os.getenv("PINGEN_API_URL", "https://api.pingen.com")
    PINGEN_IDENTITY_URL = os.getenv("PINGEN_IDENTITY_URL", "https://identity.pingen.com")

    EBMS_LIVE_ENDPOINT_HOSTS = _comma_separated(
        os.getenv("EBMS_LIVE_ENDPOINT_HOSTS"), ("globe-ebms-internet.procesinfrastructuur.nl",)
    )

    NOTIFY_EMAIL_DOMAIN = "notifynl.nl"
    FROM_NUMBER = "NOTIFYNL"
    NOTIFY_ENVIRONMENT = "production"

    S3_BUCKET_CSV_UPLOAD = f"{NL_PREFIX}-{NOTIFY_ENVIRONMENT}-csv-upload"
    S3_BUCKET_CONTACT_LIST = f"{NL_PREFIX}-{NOTIFY_ENVIRONMENT}-contact-list"
    S3_BUCKET_TEST_LETTERS = f"{NL_PREFIX}-{NOTIFY_ENVIRONMENT}-test-letters"
    S3_BUCKET_LETTERS_PDF = f"{NL_PREFIX}-{NOTIFY_ENVIRONMENT}-letters-pdf"
    S3_BUCKET_LETTERS_SCAN = f"{NL_PREFIX}-{NOTIFY_ENVIRONMENT}-letters-scan"
    S3_BUCKET_INVALID_PDF = f"{NL_PREFIX}-{NOTIFY_ENVIRONMENT}-letters-invalid-pdf"
    S3_BUCKET_TRANSIENT_UPLOADED_LETTERS = f"{NL_PREFIX}-{NOTIFY_ENVIRONMENT}-transient-uploaded-letters"
    S3_BUCKET_LETTER_SANITISE = f"{NL_PREFIX}-{NOTIFY_ENVIRONMENT}-letters-sanitise"
    S3_BUCKET_REPORT_REQUESTS_DOWNLOAD = f"{NL_PREFIX}-{NOTIFY_ENVIRONMENT}-report-requests-download"
    S3_BUCKET_TEMPLATE_EMAIL_FILES = f"{NL_PREFIX}-{NOTIFY_ENVIRONMENT}-template-email-files"
    S3_BUCKET_MESSAGEBOX_SCAN = f"{NL_PREFIX}-{NOTIFY_ENVIRONMENT}-messagebox-scan"
    S3_BUCKET_MESSAGEBOX_ATTACHMENTS = f"{NL_PREFIX}-{NOTIFY_ENVIRONMENT}-messagebox-attachments"
    S3_BUCKET_MESSAGEBOX_INVALID = f"{NL_PREFIX}-{NOTIFY_ENVIRONMENT}-messagebox-invalid"

    REGISTER_FUNCTIONAL_TESTING_BLUEPRINT = False
    API_RATE_LIMIT_ENABLED = True


configs = {"development": DevNL, "test": Test, "testnl": TestNL, "acceptance": AccNL, "production": ProdNL}
