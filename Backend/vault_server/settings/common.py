"""
Settings shared by every environment. Never put SECRET_KEY, DATABASES, or
ALLOWED_HOSTS here -- those are per-environment (see development.py /
production.py).
"""

from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent.parent

INSTALLED_APPS = [
    'django.contrib.admin',
    'django.contrib.auth',
    'django.contrib.contenttypes',
    'django.contrib.sessions',
    'django.contrib.messages',
    'django.contrib.staticfiles',
    'rest_framework',
    'rest_framework.authtoken',
    'corsheaders',
    'vault_review',
]

MIDDLEWARE = [
    'corsheaders.middleware.CorsMiddleware',
    'django.middleware.security.SecurityMiddleware',
    'django.contrib.sessions.middleware.SessionMiddleware',
    'django.middleware.common.CommonMiddleware',
    'django.middleware.csrf.CsrfViewMiddleware',
    'django.contrib.auth.middleware.AuthenticationMiddleware',
    'django.contrib.messages.middleware.MessageMiddleware',
    'django.middleware.clickjacking.XFrameOptionsMiddleware',
]

ROOT_URLCONF = 'vault_server.urls'

TEMPLATES = [
    {
        'BACKEND': 'django.template.backends.django.DjangoTemplates',
        'DIRS': [],
        'APP_DIRS': True,
        'OPTIONS': {
            'context_processors': [
                'django.template.context_processors.debug',
                'django.template.context_processors.request',
                'django.contrib.auth.context_processors.auth',
                'django.contrib.messages.context_processors.messages',
            ],
        },
    },
]

WSGI_APPLICATION = 'vault_server.wsgi.application'

AUTH_PASSWORD_VALIDATORS = [
    {'NAME': 'django.contrib.auth.password_validation.UserAttributeSimilarityValidator'},
    {'NAME': 'django.contrib.auth.password_validation.MinimumLengthValidator'},
    {'NAME': 'django.contrib.auth.password_validation.CommonPasswordValidator'},
    {'NAME': 'django.contrib.auth.password_validation.NumericPasswordValidator'},
]

LANGUAGE_CODE = 'en-us'
TIME_ZONE = 'UTC'
USE_I18N = True
USE_TZ = True

STATIC_URL = 'static/'

MEDIA_URL = '/media/'
MEDIA_ROOT = BASE_DIR / 'media'

# Fusion dump uploads run into the hundreds of MB; Django streams anything
# past FILE_UPLOAD_MAX_MEMORY_SIZE straight to a temp file regardless, but
# raise DATA_UPLOAD_MAX_MEMORY_SIZE (which would otherwise reject the request
# outright) to allow it.
DATA_UPLOAD_MAX_MEMORY_SIZE = None

DEFAULT_AUTO_FIELD = 'django.db.models.BigAutoField'

REST_FRAMEWORK = {
    'DEFAULT_AUTHENTICATION_CLASSES': [
        'vault_review.authentication.IdleExpiringTokenAuthentication',
    ],
    'DEFAULT_PERMISSION_CLASSES': [
        'rest_framework.permissions.IsAuthenticated',
        # Fails closed: a view that declares no roles is admin-write / any-role-read.
        'vault_review.permissions.RolePermission',
    ],
}

# Needed so the frontend can read FileResponse's Content-Disposition header
# and preserve server-generated export filenames.
CORS_EXPOSE_HEADERS = ['Content-Disposition']

# Without this, exceptions logged via logging.getLogger(__name__).exception(...)
# in vault_review (e.g. a failed staging-database cleanup) have no handler and
# vanish silently instead of reaching the console -- Django's own default
# logging config only wires up its own loggers (django, django.server, ...).
LOGGING = {
    'version': 1,
    'disable_existing_loggers': False,
    'handlers': {
        'console': {'class': 'logging.StreamHandler'},
    },
    'loggers': {
        'vault_review': {
            'handlers': ['console'],
            'level': 'INFO',
            'propagate': False,
        },
    },
}

# Pre-flight checks on uploads (see vault_review/upload_gate.py). An upload that
# trips one is held for an admin to confirm or discard before it reaches review.
UPLOAD_GATE = {
    'MAX_MISSING_FRACTION': 0.2,   # warn if more than this share of a table's rows newly went missing
    'MAX_CHANGED_FRACTION': 0.5,   # ... or newly changed / appeared
    'MIN_ROWS_FOR_RATIOS': 20,     # smaller tables are too small for percentages to mean anything
    'STUCK_BATCH_MINUTES': 30,     # an upload still "in progress" after this long counts as interrupted
    'FREE_SPACE_FACTOR': 3,        # free disk needed, as a multiple of the file's size
}

# A sign-in that has not been used for this many hours is ended; the next request asks the person to
# sign in again. Active use keeps it alive. See vault_review/authentication.py.
AUTH_IDLE_TIMEOUT_HOURS = 8
