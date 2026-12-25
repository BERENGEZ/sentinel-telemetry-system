"""Live updates over Socket.IO. Rooms: user_<id>, circle_<id> and admins."""
from collections import defaultdict

from flask import request
from flask_socketio import join_room

from .extensions import socketio
from .security import session_user

_connections = defaultdict(set)  # user id -> open connections (one per tab)


def register():
    @socketio.on("connect")
    def on_connect(auth=None):
        user = session_user()
        if not user:
            return False
        _connections[user["id"]].add(request.sid)
        join_room(f"user_{user['id']}")
        if user["circle_id"]:
            join_room(f"circle_{user['circle_id']}")
        if user["is_admin"]:
            join_room("admins")

    @socketio.on("disconnect")
    def on_disconnect(reason=None):
        for user_id, sids in list(_connections.items()):
            sids.discard(request.sid)
            if not sids:
                del _connections[user_id]


def notify(event, payload, user_id, circle_id=None):
    """Tell the owner, their circle and admins. Each browser tab gets it once."""
    rooms = [f"user_{user_id}", "admins"]
    if circle_id:
        rooms.append(f"circle_{circle_id}")
    socketio.emit(event, payload, to=rooms)


def change_circle(user_id, old_circle_id, new_circle_id):
    """Move every open tab at once, so leaving a circle stops its alerts immediately."""
    for sid in list(_connections.get(user_id, ())):
        if old_circle_id:
            socketio.server.leave_room(sid, f"circle_{old_circle_id}", namespace="/")
        if new_circle_id:
            socketio.server.enter_room(sid, f"circle_{new_circle_id}", namespace="/")


def disconnect_user(user_id):
    for sid in list(_connections.get(user_id, ())):
        socketio.server.disconnect(sid, namespace="/")
