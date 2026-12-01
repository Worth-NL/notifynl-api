"""Heartbeat file that proves a Celery worker is still polling SQS, for its Kubernetes probes.

`celery inspect ping` can't work over SQS (no fanout, so no remote control), and a timer-driven heartbeat would have
stayed fresh through the stall this guards against (celery/kombu#2768): after a reconnect the SQS channel stopped
polling while the process, its event loop and its timers all looked healthy.

The heartbeat file is therefore touched from the SQS transport's own receive path. kombu calls
`Channel._on_messages_ready` after every completed ReceiveMessage long poll, empty or not, in the worker's main
process. The file is touched only once every queue the worker consumes has completed a poll since the previous touch,
so one queue whose poll loop died also lets the file age. The probes (notifynl-full `celeryHeartbeat`) restart the
container once the file is older than the configured limit.

Known limits:
- When every pool slot is busy, kombu stops polling until a slot frees up, so the file also ages while all slots run
  one long task. The probe's age limit has to stay above the longest expected task.
- kombu hands 5xx, 408 and curl errors from SQS to this hook as empty polls, so the file stays fresh while SQS itself
  is unreachable. A restart would not help then; queue-age alerting covers it.

The step is a no-op unless CELERY_WORKER_HEARTBEAT_FILE is set, which only the chart does for the workers it probes.
"""

import logging
import os
import time
from pathlib import Path

from celery import bootsteps

HEARTBEAT_FILE_ENV_VAR = "CELERY_WORKER_HEARTBEAT_FILE"
MIN_SECONDS_BETWEEN_TOUCHES = 5.0


class SQSPollHeartbeat(bootsteps.StartStopStep):
    """Consumer bootstep: touch the heartbeat file whenever every consumed SQS queue has completed a poll."""

    # Tasks creates the task consumer (and its channel); the event-loop step that starts consuming always runs last
    requires = {"celery.worker.consumer.tasks:Tasks"}

    def __init__(self, parent, **kwargs):
        super().__init__(parent, **kwargs)
        heartbeat_file = os.environ.get(HEARTBEAT_FILE_ENV_VAR)
        self.heartbeat_file = Path(heartbeat_file) if heartbeat_file else None
        self.enabled = self.heartbeat_file is not None
        self.polled_queues: set[str] = set()
        self.last_touch = float("-inf")
        self.logger = logging.getLogger(__name__)
        if self.enabled:
            # entrypoint.sh already drops the previous container's file before the startupProbe can see it; this runs
            # after the imports, too late for that, and only covers workers started without entrypoint.sh
            self.heartbeat_file.unlink(missing_ok=True)

    def start(self, parent):
        # runs on the first start and again on every consumer restart, which creates a new channel
        flask_app = getattr(parent.app, "flask_app", None)
        if flask_app is not None:
            # the root logger has no handler in the worker; the app logger is the one shipped as JSON
            self.logger = flask_app.logger.getChild("worker_health")

        channel = parent.task_consumer.channel
        on_messages_ready = getattr(channel, "_on_messages_ready", None)
        if on_messages_ready is None or not hasattr(channel, "_active_queues"):
            # never write the file from a transport (or kombu version) whose receive path isn't hooked: fail the probe
            raise RuntimeError(
                f"{type(channel).__module__}.{type(channel).__name__} has no SQS receive hook; "
                "the worker heartbeat needs kombu's SQS transport"
            )

        if parent.hub is not None and getattr(channel, "hub", None) is not parent.hub:
            self.logger.critical(
                "SQS channel is not bound to the worker's event loop and will not poll (celery/kombu#2768)"
            )

        self.polled_queues = set()

        def on_messages_ready_with_heartbeat(*args, **kwargs):
            # kombu passes (queue_url, queue_name, response) and uses the return value to schedule the next poll
            result = on_messages_ready(*args, **kwargs)
            try:
                self.record_poll(channel, args[1])
            except Exception:
                # never let a failed touch reach the event loop: SQS treats any OSError as a lost connection
                self.logger.exception("Could not update the worker heartbeat file %s", self.heartbeat_file)
            return result

        channel._on_messages_ready = on_messages_ready_with_heartbeat

    def record_poll(self, channel, queue_name: str) -> None:
        self.polled_queues.add(queue_name)
        if not set(channel._active_queues) <= self.polled_queues:
            return

        now = time.monotonic()
        if now - self.last_touch < MIN_SECONDS_BETWEEN_TOUCHES:
            return

        self.heartbeat_file.touch()
        self.last_touch = now
        self.polled_queues.clear()
