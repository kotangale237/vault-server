"""
WSGI config for vault_server project.

It exposes the WSGI callable as a module-level variable named ``application``.

For more information on this file, see
https://docs.djangoproject.com/en/4.2/howto/deployment/wsgi/
"""

import os

from django.core.wsgi import get_wsgi_application

# Defaults to development for safety; the production deployment must set
# DJANGO_SETTINGS_MODULE=vault_server.settings.production in its own
# environment (e.g. the systemd unit / process manager config) explicitly.
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'vault_server.settings.development')

application = get_wsgi_application()
