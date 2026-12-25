"""Entry point: gunicorn loads `app:app`."""
import eventlet

eventlet.monkey_patch()

from sentinel import create_app  # noqa: E402  (must come after monkey_patch)
from sentinel.extensions import socketio  # noqa: E402

app = create_app()

if __name__ == "__main__":
    socketio.run(app, host="0.0.0.0", port=5000)
