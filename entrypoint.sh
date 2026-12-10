#!/bin/bash

export PROMETHEUS_MULTIPROC_DIR="/tmp"

# === NotifyNL
# /tmp outlives a container restart: drop the previous container's worker heartbeat before Python starts, so it
# can't pass the new container's startupProbe (app/celery/worker_health_nl.py, notifynl-full celeryHeartbeat)
if [ -n "$CELERY_WORKER_HEARTBEAT_FILE" ]; then
  rm -f "$CELERY_WORKER_HEARTBEAT_FILE"
fi
# ============

CONCURRENCY=${CONCURRENCY:-4}

# Define a common command prefix
WORKER_CMD="celery --quiet -A run_celery.notify_celery worker --logfile=/dev/null --concurrency=$CONCURRENCY"
COMMON_CMD="$WORKER_CMD -Q"

case "$1" in
  worker)
    exec $WORKER_CMD
    ;;
  api)
    exec gunicorn -c /home/vcap/app/gunicorn_config.py application
    ;;
  api-local)
    exec flask run --host 0.0.0.0 --port $PORT
    ;;
  migration)
    exec flask db upgrade "${2:-head}"
    ;;
  migration-nl)
    exec flask db upgrade --directory migrations_nl "${2:-head}"
    ;;
  migration-downgrade)
    exec flask db downgrade "${2:?migration-downgrade requires a target revision as \$2}"
    ;;
  migration-nl-downgrade)
    exec flask db downgrade --directory migrations_nl "${2:?migration-nl-downgrade requires a target revision as \$2}"
    ;;
  functional-test-fixtures)
    exec flask command functional-test-fixtures
    ;;
  api-worker-retry-tasks)
    exec $COMMON_CMD retry-tasks
    ;;
  api-worker-letters)
    exec $COMMON_CMD create-letters-pdf-tasks,letter-tasks
    ;;
  api-worker-jobs)
    exec $COMMON_CMD job-tasks
    ;;
  api-worker-jobs-save)
    exec $COMMON_CMD database-tasks
    ;;
  api-worker-jobs-save-documents)
    exec $COMMON_CMD database-tasks-documents
    ;;
  api-worker-research)
    exec $COMMON_CMD research-mode-tasks
    ;;
  api-worker-sender)
    exec $COMMON_CMD send-sms-tasks,send-email-tasks
    ;;
  api-worker-sender-letters)
    exec $COMMON_CMD send-letter-tasks
    ;;
  api-worker-periodic)
    exec $COMMON_CMD periodic-tasks
    ;;
  api-worker-reporting)
    exec $COMMON_CMD reporting-tasks
    ;;
  api-worker-internal)
    # Only consume the notify-internal-tasks queue on this app so that Notify messages are processed as a priority
    exec $COMMON_CMD notify-internal-tasks
    ;;
  api-worker-receipts)
    exec $COMMON_CMD ses-callbacks,sms-callbacks,letter-callbacks,messagebox-callbacks
    ;;
  api-worker-service-callbacks)
    exec $COMMON_CMD service-callbacks
    ;;
  api-worker-service-callbacks-retry)
    exec $COMMON_CMD service-callbacks-retry
    ;;
  api-worker-report-requests-notifications)
    exec $COMMON_CMD report-requests-notifications-tasks
    ;;
  # === NotifyNL
  api-worker-messagebox)
    exec $COMMON_CMD messagebox-tasks
    ;;
  sync-org-boundaries-geojson)
    exec flask command sync-org-boundaries-geojson
    ;;
  # ============
  celery-beat)
    exec celery --quiet -A run_celery.notify_celery beat
    ;;
  db-streamer)
    exec python /home/vcap/app/db_streamer.py
    ;;
  *)
    echo -e "'\033[31m'FATAL: missing argument'\033[0m'" && exit 1
    exit 1
    ;;
esac
