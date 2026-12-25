"""All settings come from environment variables (see .env.example)."""
import os


def _get(name, default=""):
    return os.environ.get(name, default).strip()


FLASK_SECRET_KEY = _get("FLASK_SECRET_KEY")
DB_HOST = _get("DB_HOST", "db")
DB_NAME = _get("POSTGRES_DB", "sentinel_data")
DB_USER = _get("POSTGRES_USER", "sentinel_admin")
DB_PASSWORD = os.environ.get("POSTGRES_PASSWORD", "")

DISCORD_WEBHOOK_URL = _get("DISCORD_WEBHOOK_URL")

ADMIN_EMAIL = _get("ADMIN_EMAIL").lower()
ADMIN_PASS = os.environ.get("ADMIN_PASS", "")
ADMIN_NAME = _get("ADMIN_NAME", "Administrator")
ADMIN_PHONE = _get("ADMIN_PHONE")
ADMIN_PLACE = _get("ADMIN_PLACE")

MAINTENANCE_DEFAULT = _get("MAINTENANCE_MODE", "false").lower() == "true"

PUBLIC_URL = _get("PUBLIC_URL", "https://sentinel.barakaberenge.com").rstrip("/")
ALLOWED_ORIGINS = [PUBLIC_URL]

OFFLINE_AFTER_MINUTES = 15
TELEMETRY_RETENTION_DAYS = 30
MIN_PASSWORD_LENGTH = 8


def validate():
    for name, value in (("FLASK_SECRET_KEY", FLASK_SECRET_KEY), ("POSTGRES_PASSWORD", DB_PASSWORD)):
        if not value:
            raise RuntimeError(f"{name} environment variable is missing.")
