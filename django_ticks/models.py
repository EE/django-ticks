import inspect
import logging
import threading
import uuid
from dataclasses import dataclass
from typing import Callable

from django.db import models, transaction
from django.utils import timezone


logger = logging.getLogger(__name__)


class Job(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    key = models.CharField(max_length=100, unique=True)
    last_run = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['key']


@dataclass(frozen=True)
class LocalJob:
    """
    A job as defined in current process
    """
    key: str
    handler: Callable
    schedule: Callable  # last_run -> next_run


_local_jobs = []


def register_job(handler, interval, key=None):
    job = get_job_from_function(handler, interval, key)
    _local_jobs.append(job)


def get_job_from_function(handler, interval, key=None):
    if key is None:
        key = inspect.getmodule(handler).__name__ + '.' + handler.__name__
    schedule = interval if callable(interval) else every(interval)
    return LocalJob(key=key, handler=handler, schedule=schedule)


def every(interval):
    return lambda last_run: last_run + interval


def get_next_run(local_job, last_run):
    next_run = local_job.schedule(last_run)
    if next_run <= last_run:
        # such a job would always be due and the loop would never move past it
        raise ValueError(
            f"Job {local_job.key}: next run ({next_run}) must be later than last run ({last_run})"
        )
    return next_run


def run(local_jobs=None, blocking=True, stop_event=None):
    # stop_event lets a host process that embeds the loop in a thread
    # stop it cleanly from another thread.
    if stop_event is None:
        stop_event = threading.Event()
    if local_jobs is None:
        global _local_jobs  # noqa: F824
        local_jobs = _local_jobs.copy()
        del _local_jobs  # prevent adding more jobs after we started

    logger.info("Starting scheduler. Jobs: %s", [job.key for job in local_jobs])

    # Check every job once; run_job knows which of them are due.
    now = timezone.now()
    queue = [(now, local_job) for local_job in local_jobs]

    while not stop_event.is_set():
        now = timezone.now()
        if not queue:
            logger.info("No jobs in queue, exiting")
            break

        next_run, local_job = queue[0]
        if next_run > now:
            if not blocking:
                logger.info("Next job is in the future, exiting")
                break
            time_to_sleep = (next_run - now).total_seconds()
            logger.info("Sleeping for %s seconds until next job %s", time_to_sleep, local_job.key)
            if stop_event.wait(time_to_sleep):
                logger.info("Stop requested, exiting")
                break

        queue.pop(0)
        next_run = get_next_run(local_job, run_job(local_job))
        logger.info("Next run of %s: %s", local_job.key, next_run.isoformat())
        queue.append((next_run, local_job))
        queue.sort(key=lambda x: x[0])


@transaction.atomic
def run_job(local_job):
    """
    Run the job if it is due. Return its last run, whether it happened now or before.
    """
    db_job, _ = Job.objects.select_for_update(no_key=True).get_or_create(key=local_job.key)

    now = timezone.now()
    if db_job.last_run and get_next_run(local_job, db_job.last_run) > now:
        return db_job.last_run

    logger.info("Running job %s", local_job.key)
    try:
        with transaction.atomic():  # savepoint protects from transaction errors in handler
            local_job.handler(now=now)
    except Exception:
        logger.exception("Error running job %s", local_job.key)
    db_job.last_run = now
    db_job.save(update_fields=['last_run'])
    return now
