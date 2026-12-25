"""Background jobs. A failure is logged and the job tries again on its next run."""
from . import alerts, config, db
from .extensions import socketio


def check_offline_devices():
    with db.cursor() as cur:
        cur.execute(
            """SELECT d.device_id, d.device_name, u.email FROM devices d
               JOIN users u ON u.id = d.user_id
               JOIN LATERAL (SELECT timestamp FROM telemetry WHERE device_id = d.device_id
                             ORDER BY timestamp DESC LIMIT 1) t ON true
               WHERE NOT COALESCE(d.offline_alerted, FALSE)
                 AND t.timestamp < CURRENT_TIMESTAMP - make_interval(mins => %s)""",
            (config.OFFLINE_AFTER_MINUTES,))
        offline = cur.fetchall()
    for device in offline:
        # Only mark it once the alert went out, so a failed send is retried next minute.
        if alerts.send(f"⚠️ **Device offline:** `{device['device_name']}` (owner: {device['email']}) "
                       f"has not reported for over {config.OFFLINE_AFTER_MINUTES} minutes."):
            with db.cursor() as cur:
                cur.execute("UPDATE devices SET offline_alerted = TRUE WHERE device_id = %s", (device["device_id"],))


def delete_old_telemetry():
    with db.cursor() as cur:
        cur.execute("DELETE FROM telemetry WHERE timestamp < CURRENT_TIMESTAMP - make_interval(days => %s)",
                    (config.TELEMETRY_RETENTION_DAYS,))


def _repeat(job, seconds):
    while True:
        socketio.sleep(seconds)
        try:
            job()
        except Exception as error:
            print(f"{job.__name__} failed: {type(error).__name__}: {error}", flush=True)


def start():
    socketio.start_background_task(_repeat, check_offline_devices, 60)
    socketio.start_background_task(_repeat, delete_old_telemetry, 6 * 3600)
