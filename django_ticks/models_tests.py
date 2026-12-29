from concurrent.futures import ThreadPoolExecutor, TimeoutError
from datetime import datetime, timedelta
from datetime import timezone as dt_timezone
from threading import Event
from unittest.mock import Mock, patch

import pytest
from django.db import connection

from .models import (
    Job, _local_jobs, get_job_from_function, get_next_run, register_job, run,
    run_job,
)


HOUR = timedelta(hours=1)


def utc(hour, minute=0, second=0):
    return datetime(2025, 1, 1, hour, minute, second, tzinfo=dt_timezone.utc)


def at_50(last_run):
    next_run = last_run.replace(minute=50, second=0, microsecond=0)
    if next_run <= last_run:
        next_run += HOUR
    return next_run


def sample_handler(now):
    pass


def test_register_job():
    _local_jobs.clear()

    register_job(sample_handler, HOUR)

    [local_job] = _local_jobs
    assert local_job.handler == sample_handler
    assert local_job.key == "django_ticks.models_tests.sample_handler"


@pytest.mark.django_db
@pytest.mark.parametrize("interval, last_run, now, is_due", [
    (HOUR, None, utc(12), True),
    (HOUR, utc(13, 0, 20), utc(14, 0, 5), False),
    (HOUR, utc(13, 0, 20), utc(14, 0, 20), True),
    (at_50, None, utc(12), True),
    (at_50, utc(13, 50, 20), utc(14, 49, 59), False),
    (at_50, utc(13, 50, 20), utc(14, 50, 5), True),
])
def test_job_runs_when_due(interval, last_run, now, is_due):
    Job.objects.create(key="job", last_run=last_run)
    handler = Mock()

    with patch("django_ticks.models.timezone.now", return_value=now):
        run([get_job_from_function(handler, interval, "job")], blocking=False)

    assert handler.call_count == is_due
    assert Job.objects.get().last_run == (now if is_due else last_run)


@pytest.mark.django_db
def test_job_that_is_not_due_does_not_hold_back_others():
    Job.objects.create(key="not_due", last_run=utc(12))
    not_due, due = Mock(), Mock()

    with patch("django_ticks.models.timezone.now", return_value=utc(12, 30)):
        run([
            get_job_from_function(not_due, HOUR, "not_due"),
            get_job_from_function(due, HOUR, "due"),
        ], blocking=False)

    not_due.assert_not_called()
    due.assert_called_once_with(now=utc(12, 30))


@pytest.mark.parametrize("interval", [timedelta(0), lambda last_run: last_run])
def test_next_run_must_be_later_than_last_run(interval):
    with pytest.raises(ValueError, match="must be later"):
        get_next_run(get_job_from_function(Mock(), interval, "job"), utc(13))


@pytest.mark.django_db
def test_failed_handler_is_rolled_back_but_counts_as_run():
    def handler(now):
        Job.objects.create(key="written by handler")
        raise Exception("Boom!")

    run_job(get_job_from_function(handler, HOUR, "job"))

    job = Job.objects.get()
    assert job.key == "job"
    assert job.last_run is not None


@pytest.mark.django_db
def test_interrupted_handler_is_rolled_back_with_last_run():
    Job.objects.create(key="job", last_run=utc(12))

    def handler(now):
        Job.objects.create(key="written by handler")
        raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        run_job(get_job_from_function(handler, HOUR, "job"))

    assert Job.objects.get().last_run == utc(12)


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("row_exists", [True, False])
def test_concurrent_ticks_run_job_once(row_exists):
    if row_exists:
        Job.objects.create(key="job")
    started, release = Event(), Event()
    handler = Mock(side_effect=lambda now: started.set() or release.wait(5))
    local_job = get_job_from_function(handler, HOUR, "job")

    def tick():
        try:
            run([local_job], blocking=False)
        finally:
            connection.close()

    with ThreadPoolExecutor() as pool:
        first = pool.submit(tick)
        assert started.wait(5)
        second = pool.submit(tick)
        with pytest.raises(TimeoutError):  # waits for the first tick to commit
            second.result(timeout=0.3)
        release.set()
        first.result(timeout=5)
        second.result(timeout=5)

    handler.assert_called_once()


@pytest.mark.django_db
def test_blocking_run_sleeps_until_next_run_or_stop():
    Job.objects.create(key="job", last_run=utc(13, 50, 20))
    handler = Mock()
    stop_event = Mock(**{"is_set.return_value": False, "wait.return_value": True})

    with patch("django_ticks.models.timezone.now", return_value=utc(14)):
        run([get_job_from_function(handler, at_50, "job")], stop_event=stop_event)

    stop_event.wait.assert_called_once_with(50 * 60)
    handler.assert_not_called()


def test_stopped_run_does_not_start_jobs():
    handler = Mock()
    stop_event = Event()
    stop_event.set()

    run([get_job_from_function(handler, HOUR, "job")], stop_event=stop_event)

    handler.assert_not_called()
