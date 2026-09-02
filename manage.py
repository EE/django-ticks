#!/usr/bin/env python
"""Django's command-line utility for the example project."""
import os
import sys

from django.core.management import execute_from_command_line


def main():
    os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'example_project.settings')
    execute_from_command_line(sys.argv)


if __name__ == '__main__':
    main()
