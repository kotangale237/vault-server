import os

from dotenv import load_dotenv

from .common import *  # noqa: F401,F403
from .common import BASE_DIR

load_dotenv(BASE_DIR / '.env')

DEBUG = False

# No fallback here on purpose: fail loudly at startup rather than silently
# running production with a known/insecure key.
SECRET_KEY = os.environ['SECRET_KEY']

ALLOWED_HOSTS = [h.strip() for h in os.environ['ALLOWED_HOSTS'].split(',') if h.strip()]

DATABASES = {
    'default': {
        'ENGINE': 'django.db.backends.postgresql',
        'NAME': os.environ['DB_NAME'],
        'USER': os.environ['DB_USER'],
        'PASSWORD': os.environ['DB_PASSWORD'],
        'HOST': os.environ['DB_HOST'],
        'PORT': os.environ.get('DB_PORT', '5432'),
    },
    'baseline': {
        'ENGINE': 'django.db.backends.postgresql',
        'NAME': os.environ['BASELINE_DB_NAME'],
        'USER': os.environ['DB_USER'],
        'PASSWORD': os.environ['DB_PASSWORD'],
        'HOST': os.environ['DB_HOST'],
        'PORT': os.environ.get('DB_PORT', '5432'),
    },
}

CORS_ALLOWED_ORIGINS = [o.strip() for o in os.environ.get('CORS_ALLOWED_ORIGINS', '').split(',') if o.strip()]

SECURE_CONTENT_TYPE_NOSNIFF = True
SESSION_COOKIE_SECURE = os.environ.get('COOKIE_SECURE', 'True') == 'True'
CSRF_COOKIE_SECURE = os.environ.get('COOKIE_SECURE', 'True') == 'True'
X_FRAME_OPTIONS = 'DENY'
