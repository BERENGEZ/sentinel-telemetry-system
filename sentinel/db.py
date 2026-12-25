import time
from contextlib import contextmanager

import psycopg2
import psycopg2.extras
from werkzeug.security import generate_password_hash

from . import config


def connect(attempts=5):
    for attempt in range(attempts):
        try:
            return psycopg2.connect(
                host=config.DB_HOST, dbname=config.DB_NAME, user=config.DB_USER,
                password=config.DB_PASSWORD, connect_timeout=5,
            )
        except psycopg2.OperationalError:
            if attempt == attempts - 1:
                raise
            time.sleep(2)


@contextmanager
def cursor():
    """One transaction: commits when the block ends, rolls back if it raises."""
    conn = connect()
    try:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            yield cur
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    finally:
        conn.close()


SCHEMA = """
CREATE TABLE IF NOT EXISTS system_settings (
    key VARCHAR(50) PRIMARY KEY, value VARCHAR(50) NOT NULL);
CREATE TABLE IF NOT EXISTS circles (
    id SERIAL PRIMARY KEY, name VARCHAR(120) NOT NULL, invite_code VARCHAR(20) UNIQUE NOT NULL,
    created_by INTEGER, created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS users (
    id SERIAL PRIMARY KEY, email VARCHAR(255) UNIQUE NOT NULL, password_hash VARCHAR(255) NOT NULL,
    account_tier VARCHAR(50) DEFAULT 'free', prefix VARCHAR(20), full_name VARCHAR(255),
    phone_number VARCHAR(50), place_of_stay VARCHAR(255),
    circle_id INTEGER REFERENCES circles(id) ON DELETE SET NULL,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS devices (
    device_id VARCHAR(50) PRIMARY KEY, user_id INTEGER REFERENCES users(id) ON DELETE CASCADE,
    device_name VARCHAR(255) NOT NULL, api_key VARCHAR(255) UNIQUE NOT NULL,
    status VARCHAR(50) DEFAULT 'active', lost_mode BOOLEAN DEFAULT FALSE,
    offline_alerted BOOLEAN DEFAULT FALSE, created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP);
ALTER TABLE devices ADD COLUMN IF NOT EXISTS offline_alerted BOOLEAN DEFAULT FALSE;
CREATE TABLE IF NOT EXISTS telemetry (
    id SERIAL PRIMARY KEY, device_id VARCHAR(50) REFERENCES devices(device_id) ON DELETE CASCADE,
    ip_address VARCHAR(50), latitude NUMERIC(10, 7), longitude NUMERIC(10, 7),
    battery_level INTEGER, timestamp TIMESTAMP DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS sos_events (
    id SERIAL PRIMARY KEY, device_id VARCHAR(50), user_id INTEGER REFERENCES users(id) ON DELETE CASCADE,
    circle_id INTEGER REFERENCES circles(id) ON DELETE SET NULL,
    latitude NUMERIC(10, 7), longitude NUMERIC(10, 7), status VARCHAR(50) DEFAULT 'active',
    acknowledged_by VARCHAR(255), acknowledged_at TIMESTAMP,
    resolved_by VARCHAR(255), resolved_at TIMESTAMP, timestamp TIMESTAMP DEFAULT CURRENT_TIMESTAMP);
CREATE INDEX IF NOT EXISTS telemetry_device_time_idx ON telemetry (device_id, timestamp DESC);
CREATE INDEX IF NOT EXISTS sos_events_user_time_idx ON sos_events (user_id, timestamp DESC);
"""


def init_schema():
    with cursor() as cur:
        cur.execute(SCHEMA)
        cur.execute(
            "INSERT INTO system_settings (key, value) VALUES ('maintenance_mode', %s) ON CONFLICT (key) DO NOTHING",
            ("true" if config.MAINTENANCE_DEFAULT else "false",),
        )
        if config.ADMIN_EMAIL and config.ADMIN_PASS:
            cur.execute("SELECT 1 FROM users WHERE email = %s", (config.ADMIN_EMAIL,))
            if not cur.fetchone():
                cur.execute(
                    """INSERT INTO users (email, password_hash, account_tier, full_name, phone_number, place_of_stay)
                       VALUES (%s, %s, 'premium', %s, %s, %s)""",
                    (config.ADMIN_EMAIL, generate_password_hash(config.ADMIN_PASS),
                     config.ADMIN_NAME, config.ADMIN_PHONE, config.ADMIN_PLACE),
                )
