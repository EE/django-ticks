from unittest.mock import patch

from django.core.management import call_command


def test_tick_runs_once_by_default():
    with patch('django_ticks.management.commands.tick.run') as run:
        call_command('tick')
    run.assert_called_once_with(blocking=False)


def test_tick_forever_blocks():
    with patch('django_ticks.management.commands.tick.run') as run:
        call_command('tick', '--forever')
    run.assert_called_once_with(blocking=True)
