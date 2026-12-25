"""Discord notifications."""
import json
import time
import urllib.request

from . import config
from .extensions import socketio


def send(message):
    """Post to Discord. Returns False only if a configured webhook could not be reached."""
    if not config.DISCORD_WEBHOOK_URL:
        return True
    body = json.dumps({"content": message[:2000], "allowed_mentions": {"parse": []}}).encode()
    request = urllib.request.Request(
        config.DISCORD_WEBHOOK_URL, data=body, method="POST",
        headers={"Content-Type": "application/json", "User-Agent": "Sentinel/3.0"},
    )
    try:
        with urllib.request.urlopen(request, timeout=10):
            return True
    except Exception as error:
        print(f"Discord alert failed: {type(error).__name__}: {error}", flush=True)
        return False


def _send_with_retries(message):
    for delay in (2, 10, 30, 60, None):
        if send(message):
            return
        if delay is None:
            print("Discord alert dropped after 5 attempts.", flush=True)
            return
        time.sleep(delay)


def send_later(message):
    """Send without making the caller wait, retrying for a couple of minutes."""
    socketio.start_background_task(_send_with_retries, message)
