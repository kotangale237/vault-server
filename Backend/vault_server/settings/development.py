import os

from dotenv import load_dotenv

from .common import *  # noqa: F401,F403
from .common import BASE_DIR

load_dotenv(BASE_DIR / '.env')

DEBUG = True

# SECURITY WARNING: dev-only fallback. Local dev without a .env still runs;
# never rely on this fallback outside a developer's own machine.
SECRET_KEY = os.environ.get('SECRET_KEY', 'dev-only-insecure-secret-key-do-not-deploy')

ALLOWED_HOSTS = ['*']

# Signs the baseline integrity ledger. Dev-only fallback, like SECRET_KEY above.
INTEGRITY_KEY = os.environ.get('INTEGRITY_KEY', 'dev-only-insecure-integrity-key-do-not-deploy')

DATABASES = {
    # Vault's own app metadata: TrackedTable config, SyncBatch, DiffRecord, AuditLogEntry.
    'default': {
        'ENGINE': 'django.db.backends.postgresql',
        'NAME': os.environ.get('DB_NAME', 'vault_db'),
        'USER': os.environ.get('DB_USER', 'vault_admin'),
        'PASSWORD': os.environ.get('DB_PASSWORD', ''),
        'HOST': os.environ.get('DB_HOST', 'localhost'),
        'PORT': os.environ.get('DB_PORT', '5432'),
    },
    # Trusted reference copy of Fusion's tracked tables. Not Django-managed
    # (no models/migrations) -- its schema comes from restoring Fusion dumps.
    # Accessed via raw SQL through this connection during diff/apply.
    'baseline': {
        'ENGINE': 'django.db.backends.postgresql',
        'NAME': os.environ.get('BASELINE_DB_NAME', 'vault_baseline'),
        'USER': os.environ.get('DB_USER', 'vault_admin'),
        'PASSWORD': os.environ.get('DB_PASSWORD', ''),
        'HOST': os.environ.get('DB_HOST', 'localhost'),
        'PORT': os.environ.get('DB_PORT', '5432'),
    },
}

# The Vault server is only ever reached from a directly LAN-connected machine
# in production, but the frontend still runs as a separate origin (Vite dev
# server) locally during development.
CORS_ALLOWED_ORIGINS = [
    'http://localhost:5173',
    'http://127.0.0.1:5173',
]
