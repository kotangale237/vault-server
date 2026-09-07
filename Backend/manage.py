#!/usr/bin/env python
"""Django's command-line utility for administrative tasks."""
import os
import sys
from pathlib import Path


def _check_venv_active():
    """Refuse to run outside this project's venv.

    This machine also runs Fusion's Django install directly in the global
    Python (no venv there), so a bare `python manage.py ...` here would
    silently succeed against the *wrong* Django version instead of failing
    -- it happened once already. Fail loudly instead.
    """
    expected_venv = (Path(__file__).resolve().parent / 'venv').resolve()
    active_venv = os.environ.get('VIRTUAL_ENV')
    if active_venv is None or Path(active_venv).resolve() != expected_venv:
        sys.exit(
            "Refusing to run: this project's venv is not active.\n"
            f"Expected VIRTUAL_ENV={expected_venv}, got {active_venv!r}.\n"
            "Activate it first:\n"
            "  PowerShell:    venv\\Scripts\\Activate.ps1\n"
            "  Command Prompt: venv\\Scripts\\activate.bat\n"
        )


def main():
    """Run administrative tasks."""
    _check_venv_active()
    os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'vault_server.settings.development')
    try:
        from django.core.management import execute_from_command_line
    except ImportError as exc:
        raise ImportError(
            "Couldn't import Django. Are you sure it's installed and "
            "available on your PYTHONPATH environment variable? Did you "
            "forget to activate a virtual environment?"
        ) from exc
    execute_from_command_line(sys.argv)


if __name__ == '__main__':
    main()
