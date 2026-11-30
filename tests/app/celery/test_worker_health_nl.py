import logging
from types import SimpleNamespace

import pytest
from kombu import Connection
from vine import promise

from app.celery import worker_health_nl
from app.celery.worker_health_nl import HEARTBEAT_FILE_ENV_VAR, SQSPollHeartbeat


class FakeSQSChannel:
    """The parts of kombu's SQS channel the heartbeat relies on."""

    def __init__(self, *active_queues, hub=None):
        self._active_queues = list(active_queues)
        self.hub = hub
        self.completed_polls = []

    def _on_messages_ready(self, queue_url, queue_name, response):
        self.completed_polls.append(queue_name)
        return "schedule-next-poll"

    def complete_poll(self, queue_name):
        return self._on_messages_ready(f"https://sqs.test/{queue_name}", queue_name, {})


def make_consumer(channel, hub=None):
    return SimpleNamespace(
        app=SimpleNamespace(flask_app=None),
        task_consumer=SimpleNamespace(channel=channel),
        hub=hub,
        steps=[],
    )


@pytest.fixture
def heartbeat_file(tmp_path, monkeypatch):
    path = tmp_path / "celery-worker-heartbeat"
    monkeypatch.setenv(HEARTBEAT_FILE_ENV_VAR, str(path))
    return path


@pytest.fixture
def clock(monkeypatch):
    now = SimpleNamespace(value=1000.0)
    monkeypatch.setattr(worker_health_nl.time, "monotonic", lambda: now.value)
    return now


def start_heartbeat(channel, hub=None):
    consumer = make_consumer(channel, hub=hub)
    step = SQSPollHeartbeat(consumer)
    step.start(consumer)
    return step


def test_heartbeat_is_off_without_the_env_var(monkeypatch):
    monkeypatch.delenv(HEARTBEAT_FILE_ENV_VAR, raising=False)
    consumer = make_consumer(FakeSQSChannel("send-email-tasks"))

    step = SQSPollHeartbeat(consumer)

    assert step.enabled is False
    assert step.include(consumer) is False
    assert consumer.steps == []


def test_heartbeat_is_on_when_the_env_var_is_set(heartbeat_file):
    consumer = make_consumer(FakeSQSChannel("send-email-tasks"))

    step = SQSPollHeartbeat(consumer)

    assert step.include(consumer) is True
    assert consumer.steps == [step]


def test_a_file_left_by_the_previous_container_is_removed_at_start(heartbeat_file):
    heartbeat_file.touch()

    SQSPollHeartbeat(make_consumer(FakeSQSChannel("send-email-tasks")))

    assert not heartbeat_file.exists()


def test_file_is_touched_once_every_consumed_queue_has_completed_a_poll(heartbeat_file, clock):
    channel = FakeSQSChannel("send-sms-tasks", "send-email-tasks")
    start_heartbeat(channel)

    assert channel.complete_poll("send-sms-tasks") == "schedule-next-poll"
    assert not heartbeat_file.exists()

    assert channel.complete_poll("send-email-tasks") == "schedule-next-poll"
    assert heartbeat_file.exists()
    assert channel.completed_polls == ["send-sms-tasks", "send-email-tasks"]


def test_a_queue_that_stops_polling_lets_the_file_age(heartbeat_file, clock):
    channel = FakeSQSChannel("send-sms-tasks", "send-email-tasks")
    start_heartbeat(channel)
    channel.complete_poll("send-sms-tasks")
    channel.complete_poll("send-email-tasks")
    heartbeat_file.unlink()

    for _ in range(5):
        clock.value += 30
        channel.complete_poll("send-sms-tasks")

    assert not heartbeat_file.exists()


def test_touches_are_throttled(heartbeat_file, clock):
    channel = FakeSQSChannel("send-email-tasks")
    start_heartbeat(channel)
    channel.complete_poll("send-email-tasks")
    heartbeat_file.unlink()

    clock.value += worker_health_nl.MIN_SECONDS_BETWEEN_TOUCHES - 1
    channel.complete_poll("send-email-tasks")
    assert not heartbeat_file.exists()

    clock.value += 1
    channel.complete_poll("send-email-tasks")
    assert heartbeat_file.exists()


def test_a_failing_touch_never_reaches_the_event_loop(tmp_path, monkeypatch, caplog):
    monkeypatch.setenv(HEARTBEAT_FILE_ENV_VAR, str(tmp_path / "missing-directory" / "celery-worker-heartbeat"))
    channel = FakeSQSChannel("send-email-tasks")
    start_heartbeat(channel)

    with caplog.at_level(logging.ERROR):
        assert channel.complete_poll("send-email-tasks") == "schedule-next-poll"

    assert "Could not update the worker heartbeat file" in caplog.text


def test_a_consumer_restart_hooks_the_new_channel(heartbeat_file, clock):
    first_channel = FakeSQSChannel("send-email-tasks")
    consumer = make_consumer(first_channel)
    step = SQSPollHeartbeat(consumer)
    step.start(consumer)

    second_channel = FakeSQSChannel("send-email-tasks")
    consumer.task_consumer = SimpleNamespace(channel=second_channel)
    step.start(consumer)
    second_channel.complete_poll("send-email-tasks")

    assert heartbeat_file.exists()


def test_start_refuses_a_transport_without_the_sqs_receive_hook(heartbeat_file):
    consumer = make_consumer(SimpleNamespace(_active_queues=["send-email-tasks"]))
    step = SQSPollHeartbeat(consumer)

    with pytest.raises(RuntimeError, match="no SQS receive hook"):
        step.start(consumer)

    assert not heartbeat_file.exists()


def test_flags_a_channel_that_is_not_bound_to_the_workers_event_loop(heartbeat_file, caplog):
    # the state celery/kombu#2768 leaves a reconnected SQS channel in: it never schedules a poll
    with caplog.at_level(logging.CRITICAL):
        start_heartbeat(FakeSQSChannel("send-email-tasks", hub=None), hub=object())

    assert "kombu#2768" in caplog.text


def test_logs_through_the_flask_app_logger(heartbeat_file, notify_api):
    channel = FakeSQSChannel("send-email-tasks")
    consumer = make_consumer(channel)
    consumer.app.flask_app = notify_api
    step = SQSPollHeartbeat(consumer)

    step.start(consumer)

    assert step.logger.name == f"{notify_api.logger.name}.worker_health"


def test_kombus_sqs_receive_path_feeds_the_heartbeat(heartbeat_file, clock):
    # guards the private kombu hook: a kombu upgrade that renames or reorders it must fail here
    queue_name = "worker-health-nl-test-queue"
    queue_url = f"https://sqs.eu-west-1.amazonaws.com/123456789012/{queue_name}"

    class FakeAsyncSQSConnection:
        def receive_message(self, queue_name, queue_url, number_messages, wait_time_seconds, callback, **kwargs):
            callback({})  # an empty long poll
            return callback

    with Connection(
        "sqs://",
        transport_options={"region": "eu-west-1", "predefined_queues": {queue_name: {"url": queue_url}}},
    ) as connection:
        channel = connection.default_channel
        channel._active_queues.append(queue_name)
        channel.asynsqs = lambda queue=None: FakeAsyncSQSConnection()
        start_heartbeat(channel)

        next_poll = promise()
        channel._get_async(queue_name, count=1, callback=next_poll)

    assert heartbeat_file.exists()
    assert next_poll.ready
