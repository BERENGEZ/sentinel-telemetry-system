import eventlet
eventlet.monkey_patch()

from flask import Flask, request, jsonify, render_template, redirect, url_for, session, render_template_string
from flask_socketio import SocketIO, emit, join_room
from flask_wtf.csrf import CSRFProtect
import psycopg2
import psycopg2.extras
import uuid
import os
import time
import urllib.request
import secrets
from datetime import datetime, timezone
from werkzeug.security import generate_password_hash, check_password_hash

app = Flask(__name__)

# --- STARTUP SECRETS VALIDATION ---
flask_secret = os.environ.get("FLASK_SECRET_KEY")
db_pass = os.environ.get("POSTGRES_PASSWORD")

if not flask_secret: raise ValueError("FATAL: FLASK_SECRET_KEY environment variable is missing.")
if not db_pass: raise ValueError("FATAL: POSTGRES_PASSWORD environment variable is missing.")

app.secret_key = flask_secret
csrf = CSRFProtect(app)

app.config.update(
    SESSION_COOKIE_SECURE=True,
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE='Lax'
)

# --- DATABASE CONFIGURATION ---
DB_HOST = os.environ.get("DB_HOST", "db")
DB_NAME = os.environ.get("POSTGRES_DB", "sentinel_data")
DB_USER = os.environ.get("POSTGRES_USER", "sentinel_admin")
DB_PASS = db_pass

# --- ADMIN & ENVIRONMENT CONFIGURATION ---
DISCORD_WEBHOOK_URL = os.environ.get("DISCORD_WEBHOOK_URL", "")
ADMIN_EMAIL = os.environ.get("ADMIN_EMAIL", "").strip().lower()
ADMIN_PASS = os.environ.get("ADMIN_PASS", "")
ADMIN_NAME = os.environ.get("ADMIN_NAME", "Baraka Berenge").strip()
ADMIN_PHONE = os.environ.get("ADMIN_PHONE", "").strip()
ADMIN_PLACE = os.environ.get("ADMIN_PLACE", "").strip()

raw_maint = os.environ.get("MAINTENANCE_MODE") or os.environ.get("Maintenance_Mode") or "False"
ENV_MAINTENANCE = raw_maint.strip().lower() == "true"
WATCHDOG_TIMEOUT_MINUTES = 15

# --- CORS RESTRICTION ---
socketio = SocketIO(app, cors_allowed_origins=["https://sentinel.barakaberenge.com"], async_mode="eventlet")
MAINTENANCE_CACHE = {"state": ENV_MAINTENANCE, "last_checked": 0}
USER_SIDS = {}

# --- HELPER FUNCTIONS ---
def send_alert(message):
    if not DISCORD_WEBHOOK_URL: return
    try:
        import json
        data = json.dumps({"content": message}).encode('utf-8')
        headers = {'Content-Type': 'application/json', 'User-Agent': 'Sentinel-Core/2.5'}
        req = urllib.request.Request(DISCORD_WEBHOOK_URL, data=data, headers=headers, method='POST')
        urllib.request.urlopen(req, timeout=5)
    except Exception as e:
        print(f"Failed to send webhook: {e}")

def get_db_connection():
    attempts = 5
    while attempts > 0:
        try:
            return psycopg2.connect(host=DB_HOST, database=DB_NAME, user=DB_USER, password=DB_PASS)
        except psycopg2.OperationalError:
            attempts -= 1
            time.sleep(2)
    raise Exception("Fatal: Could not connect to the database.")

def emit_to_circle(event_name, payload, circle_id=None, user_id=None):
    sent_rooms = set()
    if circle_id:
        room_name = f"circle_{circle_id}"
        socketio.emit(event_name, payload, to=room_name)
        sent_rooms.add(room_name)
    if user_id:
        user_room = f"user_{user_id}"
        if user_room not in sent_rooms:
            socketio.emit(event_name, payload, to=user_room)
            sent_rooms.add(user_room)
    socketio.emit(event_name, payload, to="admin_room")

# FIX: Coordinate Validation Helper
def parse_coordinate(val, min_val, max_val):
    if val is None or val == '': return None
    try:
        v = float(val)
        if min_val <= v <= max_val: return v
        return "ERR"
    except (ValueError, TypeError):
        return "ERR"

# FIX: Secure Invite Code Generator
def generate_invite():
    alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
    return 'CARE-' + ''.join(secrets.choice(alphabet) for _ in range(10))

# --- BACKGROUND TASKS ---
def watchdog_task():
    while True:
        socketio.sleep(60) # Scan every minute
        conn = get_db_connection()
        cur = conn.cursor()
        try:
            cur.execute("""
                SELECT d.device_id, d.device_name, u.email 
                FROM devices d
                JOIN users u ON d.user_id = u.id
                LEFT JOIN LATERAL (SELECT timestamp FROM telemetry WHERE device_id = d.device_id ORDER BY timestamp DESC LIMIT 1) t ON true
                WHERE d.offline_alerted = FALSE 
                AND t.timestamp IS NOT NULL
                AND t.timestamp < NOW() - INTERVAL '15 minutes'
            """)
            offline_devices = cur.fetchall()
            for dev in offline_devices:
                send_alert(f"⚠️ **WATCHDOG ALERT:** Device `{dev[1]}` (Owner: {dev[2]}) has gone offline (>15 mins).")
                cur.execute("UPDATE devices SET offline_alerted = TRUE WHERE device_id = %s", (dev[0],))
            conn.commit()
        except Exception as e:
            print("Watchdog error:", e)
        finally:
            cur.close()
            conn.close()

def retention_task():
    while True:
        socketio.sleep(86400) # Run once a day
        conn = get_db_connection()
        cur = conn.cursor()
        try:
            cur.execute("DELETE FROM telemetry WHERE timestamp < NOW() - INTERVAL '30 days'")
            conn.commit()
        except Exception as e:
            print("Retention error:", e)
        finally:
            cur.close()
            conn.close()

socketio.start_background_task(watchdog_task)
socketio.start_background_task(retention_task)

# --- SOCKET SETUP ---
@socketio.on('connect')
def handle_socket_connect():
    user_id = session.get('user_id')
    if not user_id: return
    
    USER_SIDS[user_id] = request.sid
    join_room(f"user_{user_id}")
    
    if session.get('email', '').lower() == ADMIN_EMAIL and ADMIN_EMAIL != "":
        join_room("admin_room")

    conn = get_db_connection()
    cur = conn.cursor()
    try:
        cur.execute("SELECT circle_id FROM users WHERE id = %s", (user_id,))
        row = cur.fetchone()
        if row and row[0]:
            join_room(f"circle_{row[0]}")
    finally:
        cur.close()
        conn.close()

@socketio.on('disconnect')
def handle_disconnect():
    user_id = session.get('user_id')
    if user_id in USER_SIDS:
        del USER_SIDS[user_id]

def is_maintenance_active():
    now = time.time()
    if now - MAINTENANCE_CACHE["last_checked"] > 30:
        conn = get_db_connection()
        cur = conn.cursor()
        try:
            cur.execute("SELECT value FROM system_settings WHERE key = 'maintenance_mode'")
            row = cur.fetchone()
            MAINTENANCE_CACHE["state"] = (row[0] == 'true') if row else ENV_MAINTENANCE
            MAINTENANCE_CACHE["last_checked"] = now
        except Exception:
            pass
        finally:
            cur.close()
            conn.close()
    return MAINTENANCE_CACHE["state"]

@app.before_request
def check_maintenance():
    if request.path.startswith('/api/') or request.path in ['/sos', '/logout']: return None
    is_admin = (session.get('email', '').lower() == ADMIN_EMAIL and ADMIN_EMAIL != "")
    if is_admin: return None
    if is_maintenance_active():
        if request.path == '/login' and (request.args.get('admin') == '1' or request.method == 'POST'): return None
        return render_template('system_maintenance.html'), 503

@app.after_request
def add_no_cache_headers(response):
    response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
    response.headers["Pragma"] = "no-cache"
    response.headers["Expires"] = "0"
    return response

def init_db():
    conn = get_db_connection()
    cur = conn.cursor()
    try:
        cur.execute('''CREATE TABLE IF NOT EXISTS system_settings (key VARCHAR(50) PRIMARY KEY, value VARCHAR(50) NOT NULL);''')
        cur.execute('''INSERT INTO system_settings (key, value) VALUES ('maintenance_mode', %s) ON CONFLICT (key) DO NOTHING;''', ('true' if ENV_MAINTENANCE else 'false',))
        cur.execute('''CREATE TABLE IF NOT EXISTS circles (id SERIAL PRIMARY KEY, name VARCHAR(120) NOT NULL, invite_code VARCHAR(20) UNIQUE NOT NULL, created_by INTEGER, created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP);''')
        cur.execute('''CREATE TABLE IF NOT EXISTS users (id SERIAL PRIMARY KEY, email VARCHAR(255) UNIQUE NOT NULL, password_hash VARCHAR(255) NOT NULL, account_tier VARCHAR(50) DEFAULT 'free', prefix VARCHAR(20), full_name VARCHAR(255), phone_number VARCHAR(50), place_of_stay VARCHAR(255), circle_id INTEGER REFERENCES circles(id) ON DELETE SET NULL, created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP);''')
        
        # Added offline_alerted column for Watchdog
        cur.execute('''CREATE TABLE IF NOT EXISTS devices (device_id VARCHAR(50) PRIMARY KEY, user_id INTEGER REFERENCES users(id) ON DELETE CASCADE, device_name VARCHAR(255) NOT NULL, api_key VARCHAR(255) UNIQUE NOT NULL, status VARCHAR(50) DEFAULT 'active', lost_mode BOOLEAN DEFAULT FALSE, offline_alerted BOOLEAN DEFAULT FALSE, created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP);''')
        cur.execute('''ALTER TABLE devices ADD COLUMN IF NOT EXISTS offline_alerted BOOLEAN DEFAULT FALSE;''')
        
        cur.execute('''CREATE TABLE IF NOT EXISTS telemetry (id SERIAL PRIMARY KEY, device_id VARCHAR(50) REFERENCES devices(device_id) ON DELETE CASCADE, ip_address VARCHAR(50), latitude NUMERIC(10, 7), longitude NUMERIC(10, 7), battery_level INTEGER, timestamp TIMESTAMP DEFAULT CURRENT_TIMESTAMP);''')
        cur.execute('''CREATE TABLE IF NOT EXISTS sos_events (id SERIAL PRIMARY KEY, device_id VARCHAR(50), user_id INTEGER REFERENCES users(id) ON DELETE CASCADE, circle_id INTEGER REFERENCES circles(id) ON DELETE SET NULL, latitude NUMERIC(10, 7), longitude NUMERIC(10, 7), status VARCHAR(50) DEFAULT 'active', acknowledged_by VARCHAR(255), acknowledged_at TIMESTAMP, resolved_by VARCHAR(255), resolved_at TIMESTAMP, timestamp TIMESTAMP DEFAULT CURRENT_TIMESTAMP);''')
        
        cur.execute("DELETE FROM devices WHERE device_name = 'SOS System' OR device_name LIKE '%SOS Beacon%' OR device_name LIKE '%Web Terminal%';")

        if ADMIN_EMAIL and ADMIN_PASS:
            cur.execute("SELECT id FROM users WHERE email = %s", (ADMIN_EMAIL,))
            if not cur.fetchone():
                hashed_pw = generate_password_hash(ADMIN_PASS)
                cur.execute("""
                    INSERT INTO users (email, password_hash, account_tier, full_name, prefix, phone_number, place_of_stay)
                    VALUES (%s, %s, 'premium', %s, 'Eng.', %s, %s)
                """, (ADMIN_EMAIL, hashed_pw, ADMIN_NAME, ADMIN_PHONE, ADMIN_PLACE))
        conn.commit()
    finally:
        cur.close()
        conn.close()

init_db()

# --- WEB UI ROUTES ---

@app.route('/')
def index():
    if 'user_id' in session: return redirect(url_for('dashboard'))
    return render_template('landing.html')

@app.route('/dashboard')
def dashboard():
    if 'user_id' not in session: return redirect(url_for('login'))

    email = session.get('email', '').lower()
    isadmin = (email == ADMIN_EMAIL and ADMIN_EMAIL != "")

    conn = get_db_connection()
    cur = conn.cursor(cursor_factory=psycopg2.extras.DictCursor)
    try:
        cur.execute("SELECT u.circle_id, c.name as circle_name, c.invite_code FROM users u LEFT JOIN circles c ON u.circle_id = c.id WHERE u.id = %s", (session['user_id'],))
        user_circle_row = cur.fetchone()
        user_circle_id = user_circle_row['circle_id'] if user_circle_row else None

        circle_info = None
        circle_members = []
        if user_circle_id:
            circle_info = {'id': user_circle_id, 'name': user_circle_row['circle_name'], 'invite_code': user_circle_row['invite_code']}
            cur.execute("SELECT id, prefix, full_name, email, phone_number FROM users WHERE circle_id = %s ORDER BY full_name ASC", (user_circle_id,))
            circle_members = [dict(m) for m in cur.fetchall()]

        if isadmin:
            cur.execute('''SELECT d.device_id, d.device_name, d.lost_mode, u.email as owner_email, u.full_name as owner_name, u.circle_id, t.latitude, t.longitude, t.battery_level, t.timestamp FROM devices d JOIN users u ON d.user_id = u.id LEFT JOIN LATERAL (SELECT latitude, longitude, battery_level, timestamp FROM telemetry WHERE device_id = d.device_id ORDER BY timestamp DESC LIMIT 1) t ON true ORDER BY d.lost_mode DESC, d.created_at DESC''')
        elif user_circle_id:
            cur.execute('''SELECT d.device_id, d.device_name, d.lost_mode, u.email as owner_email, u.full_name as owner_name, u.circle_id, t.latitude, t.longitude, t.battery_level, t.timestamp FROM devices d JOIN users u ON d.user_id = u.id LEFT JOIN LATERAL (SELECT latitude, longitude, battery_level, timestamp FROM telemetry WHERE device_id = d.device_id ORDER BY timestamp DESC LIMIT 1) t ON true WHERE d.user_id = %s OR u.circle_id = %s ORDER BY d.lost_mode DESC, d.created_at DESC''', (session['user_id'], user_circle_id))
        else:
            cur.execute('''SELECT d.device_id, d.device_name, d.lost_mode, u.email as owner_email, u.full_name as owner_name, u.circle_id, t.latitude, t.longitude, t.battery_level, t.timestamp FROM devices d JOIN users u ON d.user_id = u.id LEFT JOIN LATERAL (SELECT latitude, longitude, battery_level, timestamp FROM telemetry WHERE device_id = d.device_id ORDER BY timestamp DESC LIMIT 1) t ON true WHERE d.user_id = %s ORDER BY d.lost_mode DESC, d.created_at DESC''', (session['user_id'],))

        devices_list = [dict(row) for row in cur.fetchall()]
        now_utc = datetime.utcnow()

        for dev in devices_list:
            raw_ts = dev['timestamp']
            welfare_check = False
            if raw_ts and (now_utc - raw_ts).total_seconds() / 60.0 > WATCHDOG_TIMEOUT_MINUTES: welfare_check = True
            if dev['battery_level'] is not None and int(dev['battery_level']) <= 10: welfare_check = True
            
            dev['welfare_check'] = welfare_check
            dev['is_circle_peer'] = (not isadmin and dev['owner_email'].lower() != email)
            
            cur.execute("SELECT latitude, longitude, battery_level, timestamp FROM telemetry WHERE device_id = %s ORDER BY timestamp DESC LIMIT 50", (dev['device_id'],))
            dev['history'] = [{'latitude': float(h['latitude']) if h['latitude'] is not None else None, 'longitude': float(h['longitude']) if h['longitude'] is not None else None, 'battery_level': h['battery_level'], 'timestamp': h['timestamp'].strftime('%Y-%m-%d %H:%M:%S') if h['timestamp'] else 'Never'} for h in cur.fetchall()]
            dev['timestamp'] = raw_ts.strftime('%Y-%m-%d %H:%M:%S') if raw_ts else 'Never'
            dev['latitude'] = float(dev['latitude']) if dev['latitude'] is not None else None
            dev['longitude'] = float(dev['longitude']) if dev['longitude'] is not None else None

        if isadmin:
            cur.execute('''SELECT DISTINCT ON (s.user_id) s.id as sos_id, s.user_id, s.latitude, s.longitude, s.status, s.acknowledged_by, s.acknowledged_at, s.timestamp, u.full_name, u.email as owner_email FROM sos_events s JOIN users u ON s.user_id = u.id WHERE s.status IN ('active', 'acknowledged') ORDER BY s.user_id, s.timestamp DESC''')
        elif user_circle_id:
            cur.execute('''SELECT DISTINCT ON (s.user_id) s.id as sos_id, s.user_id, s.latitude, s.longitude, s.status, s.acknowledged_by, s.acknowledged_at, s.timestamp, u.full_name, u.email as owner_email FROM sos_events s JOIN users u ON s.user_id = u.id WHERE s.status IN ('active', 'acknowledged') AND (s.user_id = %s OR u.circle_id = %s OR s.circle_id = %s) ORDER BY s.user_id, s.timestamp DESC''', (session['user_id'], user_circle_id, user_circle_id))
        else:
            cur.execute('''SELECT DISTINCT ON (s.user_id) s.id as sos_id, s.user_id, s.latitude, s.longitude, s.status, s.acknowledged_by, s.acknowledged_at, s.timestamp, u.full_name, u.email as owner_email FROM sos_events s JOIN users u ON s.user_id = u.id WHERE s.status IN ('active', 'acknowledged') AND s.user_id = %s ORDER BY s.user_id, s.timestamp DESC''', (session['user_id'],))

        for sos in cur.fetchall():
            devices_list.insert(0, {
                'device_id': f"SOS-USER-{sos['user_id']}", 'sos_id': sos['sos_id'], 'device_name': f"🚨 {sos['full_name'] or sos['owner_email']} (SOS BEACON)",
                'lost_mode': True, 'is_circle_peer': True, 'welfare_check': False, 'status': sos['status'], 'acknowledged_by': sos['acknowledged_by'],
                'owner_email': email if not isadmin else sos['owner_email'].lower(), 'latitude': float(sos['latitude']) if sos['latitude'] is not None else None,
                'longitude': float(sos['longitude']) if sos['longitude'] is not None else None, 'battery_level': None,
                'timestamp': sos['timestamp'].strftime('%Y-%m-%d %H:%M:%S') if sos['timestamp'] else 'Active Now', 'history': []
            })

        if isadmin:
            cur.execute('''SELECT s.id, s.device_id, s.latitude, s.longitude, s.status, s.acknowledged_by, s.acknowledged_at, s.resolved_by, s.resolved_at, s.timestamp, u.full_name as victim_name, c.name as circle_name FROM sos_events s LEFT JOIN users u ON s.user_id = u.id LEFT JOIN circles c ON s.circle_id = c.id ORDER BY s.timestamp DESC LIMIT 25''')
        elif user_circle_id:
            cur.execute('''SELECT s.id, s.device_id, s.latitude, s.longitude, s.status, s.acknowledged_by, s.acknowledged_at, s.resolved_by, s.resolved_at, s.timestamp, u.full_name as victim_name, c.name as circle_name FROM sos_events s LEFT JOIN users u ON s.user_id = u.id LEFT JOIN circles c ON s.circle_id = c.id WHERE s.circle_id = %s OR s.user_id = %s ORDER BY s.timestamp DESC LIMIT 20''', (user_circle_id, session['user_id']))
        else:
            cur.execute('''SELECT s.id, s.device_id, s.latitude, s.longitude, s.status, s.acknowledged_by, s.acknowledged_at, s.resolved_by, s.resolved_at, s.timestamp, u.full_name as victim_name, NULL as circle_name FROM sos_events s LEFT JOIN users u ON s.user_id = u.id WHERE s.user_id = %s ORDER BY s.timestamp DESC LIMIT 20''', (session['user_id'],))
        blackbox_logs = cur.fetchall()

        return render_template('dashboard.html', isadmin=isadmin, email=session['email'], full_name=session.get('full_name') or session['email'], circle=circle_info, circle_members=circle_members, blackbox_logs=blackbox_logs, devices=devices_list)
    finally:
        cur.close()
        conn.close()

# --- FAMILY CIRCLE MANAGEMENT ---
@app.route('/circle/create', methods=['POST'])
def create_circle():
    if 'user_id' not in session: return redirect(url_for('login'))
    circle_name = request.form.get('circle_name', '').strip()
    if not circle_name: return redirect(url_for('dashboard'))

    invite_code = generate_invite()
    conn = get_db_connection()
    cur = conn.cursor()
    try:
        cur.execute("INSERT INTO circles (name, invite_code, created_by) VALUES (%s, %s, %s) RETURNING id", (circle_name, invite_code, session['user_id']))
        circle_id = cur.fetchone()[0]
        cur.execute("UPDATE users SET circle_id = %s WHERE id = %s", (circle_id, session['user_id']))
        conn.commit()
        
        if session['user_id'] in USER_SIDS:
            socketio.server.enter_room(USER_SIDS[session['user_id']], f"circle_{circle_id}", namespace='/')
            
        return redirect(url_for('dashboard'))
    finally:
        cur.close()
        conn.close()

@app.route('/circle/join', methods=['POST'])
def join_circle():
    if 'user_id' not in session: return redirect(url_for('login'))
    invite_code = request.form.get('invite_code', '').strip().upper()
    conn = get_db_connection()
    cur = conn.cursor(cursor_factory=psycopg2.extras.DictCursor)
    try:
        cur.execute("SELECT id, name FROM circles WHERE UPPER(invite_code) = %s", (invite_code,))
        circle = cur.fetchone()
        if circle:
            cur.execute("UPDATE users SET circle_id = %s WHERE id = %s", (circle['id'], session['user_id']))
            conn.commit()
            
            if session['user_id'] in USER_SIDS:
                socketio.server.enter_room(USER_SIDS[session['user_id']], f"circle_{circle['id']}", namespace='/')
                
        return redirect(url_for('dashboard'))
    finally:
        cur.close()
        conn.close()

@app.route('/circle/leave', methods=['POST'])
def leave_circle():
    if 'user_id' not in session: return redirect(url_for('login'))
    user_id = session['user_id']
    conn = get_db_connection()
    cur = conn.cursor()
    try:
        cur.execute("SELECT circle_id FROM users WHERE id = %s", (user_id,))
        old_circle = (cur.fetchone() or {})[0]
        
        cur.execute("UPDATE users SET circle_id = NULL WHERE id = %s", (user_id,))
        conn.commit()
        
        if old_circle and user_id in USER_SIDS:
            socketio.server.leave_room(USER_SIDS[user_id], f"circle_{old_circle}", namespace='/')
            
        return redirect(url_for('dashboard'))
    finally:
        cur.close()
        conn.close()

@app.route('/invite/<invite_code>', methods=['GET'])
def invite_link_get(invite_code):
    invite_code = invite_code.strip().upper()
    if 'user_id' not in session:
        return redirect(url_for('register', invite=invite_code))
        
    conn = get_db_connection()
    cur = conn.cursor(cursor_factory=psycopg2.extras.DictCursor)
    try:
        cur.execute("SELECT id, name FROM circles WHERE UPPER(invite_code) = %s", (invite_code,))
        circle = cur.fetchone()
        if not circle: return redirect(url_for('dashboard'))
            
        html = """
        <!doctype html>
        <html lang="en">
        <head><script src="https://cdn.tailwindcss.com"></script><title>Join Circle</title></head>
        <body class="bg-zinc-950 text-white flex items-center justify-center h-screen">
            <div class="bg-zinc-900 p-8 rounded-3xl text-center max-w-sm border border-zinc-800/50 shadow-2xl">
                <span class="text-4xl block mb-4">🛡️</span>
                <h2 class="text-2xl font-extrabold mb-2 text-white">{{ circle.name }}</h2>
                <p class="text-zinc-400 text-sm mb-8">Warning: Joining this Care Circle will share your live device locations and SOS alerts with all its members.</p>
                <form method="POST" action="/circle/join">
                    <input type="hidden" name="csrf_token" value="{{ csrf_token() }}">
                    <input type="hidden" name="invite_code" value="{{ invite_code }}">
                    <button class="bg-indigo-600 hover:bg-indigo-500 text-white text-xs font-extrabold uppercase tracking-widest px-6 py-3 rounded-xl w-full transition">Confirm & Join</button>
                </form>
                <a href="/dashboard" class="block mt-4 text-xs font-bold text-zinc-500 hover:text-white uppercase tracking-widest">Cancel</a>
            </div>
        </body>
        </html>
        """
        return render_template_string(html, circle=circle, invite_code=invite_code)
    finally:
        cur.close()
        conn.close()

# --- SELF-SERVICE ACCOUNT DELETION ---
@app.route('/account/delete', methods=['POST'])
def delete_my_account():
    if 'user_id' not in session: return redirect(url_for('login'))
    password = request.form.get('password', '')
    conn = get_db_connection()
    cur = conn.cursor(cursor_factory=psycopg2.extras.DictCursor)
    try:
        cur.execute("SELECT password_hash FROM users WHERE id = %s", (session['user_id'],))
        user = cur.fetchone()
        if not user or not check_password_hash(user['password_hash'], password):
            return "Invalid password", 403
        if session.get('email', '').lower() == ADMIN_EMAIL:
            return "System Admin account cannot be deleted via this route.", 403
            
        cur.execute("DELETE FROM users WHERE id = %s", (session['user_id'],))
        conn.commit()
        session.clear()
        return redirect(url_for('index'))
    finally:
        cur.close()
        conn.close()

# --- SOS & EDGE API ---
@app.route('/api/sos', methods=['POST'])
@csrf.exempt
def api_sos():
    data = request.json or {}
    api_key = request.headers.get('X-API-Key', '')
    
    if api_key.startswith("USER_SOS_"):
        if 'user_id' not in session or api_key != f"USER_SOS_{session['user_id']}":
            return jsonify({"error": "Unauthorized. Spoofing detected."}), 403
    elif not api_key and 'user_id' in session:
        api_key = f"USER_SOS_{session['user_id']}"
    
    if not api_key: return jsonify({"error": "Unauthorized. Missing API Key."}), 401

    lat = parse_coordinate(data.get('latitude'), -90.0, 90.0)
    lon = parse_coordinate(data.get('longitude'), -180.0, 180.0)
    if lat == "ERR" or lon == "ERR": return jsonify({"error": "Invalid coordinates"}), 400

    is_breadcrumb = data.get('is_breadcrumb', False)
    real_ip = request.headers.get('CF-Connecting-IP', request.remote_addr)

    conn = get_db_connection()
    cur = conn.cursor(cursor_factory=psycopg2.extras.DictCursor)
    try:
        if api_key.startswith("USER_SOS_"):
            user_id = session['user_id']
            cur.execute("SELECT full_name, email, circle_id FROM users WHERE id = %s", (user_id,))
            user = cur.fetchone()
            device_id = f"SOS-USER-{user_id}"
            device_name = user['full_name'] or user['email']
            circle_id = user['circle_id']

            cur.execute("SELECT id FROM sos_events WHERE user_id = %s AND status IN ('active', 'acknowledged') ORDER BY timestamp DESC LIMIT 1", (user_id,))
            existing = cur.fetchone()
            if existing:
                cur.execute("UPDATE sos_events SET latitude = %s, longitude = %s WHERE id = %s", (lat, lon, existing['id']))
                sos_id = existing['id']
            else:
                cur.execute("INSERT INTO sos_events (device_id, user_id, circle_id, latitude, longitude, status) VALUES (%s, %s, %s, %s, %s, 'active') RETURNING id", (device_id, user_id, circle_id, lat, lon))
                sos_id = cur.fetchone()[0]
        else:
            cur.execute("SELECT d.device_id, d.device_name, d.user_id, u.circle_id FROM devices d JOIN users u ON d.user_id = u.id WHERE d.api_key = %s", (api_key,))
            device = cur.fetchone()
            if not device: return jsonify({"error": "Invalid API Key."}), 403
            device_id, device_name, user_id, circle_id = device['device_id'], device['device_name'], device['user_id'], device['circle_id']

            cur.execute("UPDATE devices SET lost_mode = TRUE WHERE device_id = %s", (device_id,))
            cur.execute("INSERT INTO telemetry (device_id, ip_address, latitude, longitude, battery_level) VALUES (%s, %s, %s, %s, NULL)", (device_id, real_ip, lat, lon))
            
            cur.execute("SELECT id FROM sos_events WHERE device_id = %s AND status IN ('active', 'acknowledged') ORDER BY timestamp DESC LIMIT 1", (device_id,))
            existing_sos = cur.fetchone()
            if existing_sos:
                cur.execute("UPDATE sos_events SET latitude = %s, longitude = %s WHERE id = %s RETURNING id", (lat, lon, existing_sos['id']))
                sos_id = cur.fetchone()[0]
            else:
                cur.execute("INSERT INTO sos_events (device_id, user_id, circle_id, latitude, longitude, status) VALUES (%s, %s, %s, %s, %s, 'active') RETURNING id", (device_id, user_id, circle_id, lat, lon))
                sos_id = cur.fetchone()[0]
                
        conn.commit()
    finally:
        cur.close()
        conn.close()

    if not is_breadcrumb: send_alert(f"🚨 **CRITICAL SOS:** `{device_name}` triggered emergency beacon at Lat: `{lat}`, Lon: `{lon}` (IP: `{real_ip}`)")
    emit_to_circle('sos_alert', {"sos_id": sos_id, "device_id": device_id, "device_name": device_name, "latitude": lat, "longitude": lon, "is_breadcrumb": is_breadcrumb, "timestamp": time.strftime('%Y-%m-%d %H:%M:%S'), "message": f"CRITICAL: SOS Triggered by {device_name}!"}, circle_id=circle_id, user_id=user_id)
    return jsonify({"status": "success", "sos_id": sos_id}), 200

@app.route('/api/sos/acknowledge', methods=['POST'])
@csrf.exempt
def acknowledge_sos():
    if 'user_id' not in session: return jsonify({"error": "Unauthorized"}), 401
    
    device_id = (request.json or {}).get('device_id', '')
    responder_id = session['user_id']
    responder_name = session.get('full_name') or session.get('email', 'Responder')
    is_admin = session.get('email', '').lower() == ADMIN_EMAIL
    
    conn = get_db_connection()
    cur = conn.cursor(cursor_factory=psycopg2.extras.DictCursor)
    try:
        cur.execute("SELECT circle_id FROM users WHERE id = %s", (responder_id,))
        responder_circle = (cur.fetchone() or {})['circle_id']

        target_user_id = None
        if device_id.startswith("SOS-USER-"):
            try:
                target_user_id = int(device_id.replace("SOS-USER-", ""))
            except ValueError:
                return jsonify({"error": "Malformed device ID"}), 400
                
        if target_user_id == responder_id:
            return jsonify({"error": "Cannot acknowledge own SOS"}), 403
            
        if target_user_id:
            cur.execute("SELECT id, circle_id, user_id FROM sos_events WHERE user_id = %s AND status IN ('active', 'acknowledged') ORDER BY timestamp DESC LIMIT 1", (target_user_id,))
        else:
            cur.execute("SELECT id, circle_id, user_id FROM sos_events WHERE device_id = %s AND status IN ('active', 'acknowledged') ORDER BY timestamp DESC LIMIT 1", (device_id,))
            
        sos_event = cur.fetchone()
        if not sos_event: return jsonify({"error": "No active SOS found"}), 403
            
        if not is_admin and (not responder_circle or responder_circle != sos_event['circle_id']):
            return jsonify({"error": "Not authorized for this circle"}), 403

        cur.execute("UPDATE sos_events SET status = 'acknowledged', acknowledged_by = %s, acknowledged_at = CURRENT_TIMESTAMP WHERE id = %s", (responder_name, sos_event['id']))
        conn.commit()
        
        ack_time = time.strftime('%H:%M:%S')
        emit_to_circle('sos_acknowledged', {"device_id": device_id, "responder_name": responder_name, "timestamp": ack_time}, circle_id=sos_event['circle_id'], user_id=sos_event['user_id'])
        return jsonify({"status": "acknowledged", "responder_name": responder_name, "timestamp": ack_time}), 200
    finally:
        cur.close()
        conn.close()

@app.route('/api/sos/cancel', methods=['POST'])
@csrf.exempt
def cancel_user_sos():
    if 'user_id' not in session: return jsonify({"error": "Unauthorized"}), 401
    actor = session.get('full_name') or session.get('email')
    conn = get_db_connection()
    cur = conn.cursor(cursor_factory=psycopg2.extras.DictCursor)
    try:
        cur.execute("SELECT circle_id FROM users WHERE id = %s", (session['user_id'],))
        circle_id = (cur.fetchone() or {})['circle_id']
        cur.execute("UPDATE sos_events SET status = 'resolved', resolved_by = %s, resolved_at = CURRENT_TIMESTAMP WHERE user_id = %s AND status IN ('active', 'acknowledged')", (actor, session['user_id']))
        conn.commit()
        emit_to_circle('sos_resolved', {"device_id": f"SOS-USER-{session['user_id']}", "resolved_by": actor}, circle_id=circle_id, user_id=session['user_id'])
        return jsonify({"status": "resolved"}), 200
    finally:
        cur.close()
        conn.close()

@app.route('/api/heartbeat', methods=['POST'])
@csrf.exempt
def heartbeat():
    data = request.json or {}
    api_key = request.headers.get('X-API-Key')
    if not api_key: return jsonify({"error": "Unauthorized."}), 401

    lat = parse_coordinate(data.get('latitude'), -90.0, 90.0)
    lon = parse_coordinate(data.get('longitude'), -180.0, 180.0)
    if lat == "ERR" or lon == "ERR": return jsonify({"error": "Invalid coordinates"}), 400

    conn = get_db_connection()
    cur = conn.cursor(cursor_factory=psycopg2.extras.DictCursor)
    try:
        cur.execute("SELECT device_id, device_name, lost_mode FROM devices WHERE api_key = %s", (api_key,))
        device = cur.fetchone()
        if not device: return jsonify({"error": "Invalid API Key."}), 403
        
        # --- WATCHDOG: CLEAR OFFLINE FLAG & SEND LOW-BATTERY ALERT ---
        cur.execute("SELECT battery_level FROM telemetry WHERE device_id = %s ORDER BY timestamp DESC LIMIT 1", (device['device_id'],))
        prev = cur.fetchone()
        prev_bat = prev['battery_level'] if prev else None
        
        new_bat = data.get('battery_level')
        bat_val = None
        if new_bat is not None:
            try:
                bat_val = int(new_bat)
                if bat_val <= 15 and (prev_bat is None or prev_bat > 15):
                    send_alert(f"🔋 **LOW BATTERY:** Device `{device['device_name']}` dropped to {bat_val}%.")
            except ValueError:
                bat_val = None
                
        cur.execute("UPDATE devices SET offline_alerted = FALSE WHERE device_id = %s", (device['device_id'],))
        cur.execute("INSERT INTO telemetry (device_id, ip_address, latitude, longitude, battery_level) VALUES (%s, %s, %s, %s, %s)", (device['device_id'], request.headers.get('CF-Connecting-IP', request.remote_addr), lat, lon, bat_val))
        conn.commit()
        return jsonify({"status": "success", "interval_seconds": 60 if device['lost_mode'] else 300}), 200
    finally:
        cur.close()
        conn.close()

# --- HARDWARE & ADMIN ROUTES ---
@app.route('/device/<device_id>/toggle_panic', methods=['POST'])
def toggle_panic(device_id):
    if 'user_id' not in session: return redirect(url_for('login'))
    is_admin = (session.get('email', '').lower() == ADMIN_EMAIL)
    actor_name = session.get('full_name') or session.get('email', 'User')
    conn = get_db_connection()
    cur = conn.cursor(cursor_factory=psycopg2.extras.DictCursor)
    try:
        cur.execute("SELECT circle_id FROM users WHERE id = %s", (session['user_id'],))
        caller_circle_id = (cur.fetchone() or {})['circle_id']

        if device_id.startswith("SOS-USER-"):
            target_user_id = int(device_id.replace("SOS-USER-", ""))
            cur.execute("SELECT circle_id FROM users WHERE id = %s", (target_user_id,))
            target_circle_id = (cur.fetchone() or {})['circle_id']
            if is_admin or target_user_id == session['user_id'] or (caller_circle_id and caller_circle_id == target_circle_id):
                cur.execute("UPDATE sos_events SET status = 'resolved', resolved_by = %s, resolved_at = CURRENT_TIMESTAMP WHERE user_id = %s AND status IN ('active', 'acknowledged')", (actor_name, target_user_id))
                conn.commit()
                emit_to_circle('sos_resolved', {"device_id": device_id, "resolved_by": actor_name}, circle_id=target_circle_id, user_id=target_user_id)
            return redirect(request.referrer or url_for('dashboard'))

        if is_admin:
            cur.execute("UPDATE devices SET lost_mode = NOT COALESCE(lost_mode, FALSE) WHERE device_id = %s RETURNING device_id, device_name, lost_mode, user_id", (device_id,))
        else:
            cur.execute("UPDATE devices d SET lost_mode = NOT COALESCE(d.lost_mode, FALSE) FROM users u WHERE d.device_id = %s AND d.user_id = u.id AND (d.user_id = %s OR (u.circle_id IS NOT NULL AND u.circle_id = %s)) RETURNING d.device_id, d.device_name, d.lost_mode, d.user_id", (device_id, session['user_id'], caller_circle_id))
        
        updated = cur.fetchone()
        if updated:
            cur.execute("SELECT circle_id FROM users WHERE id = %s", (updated['user_id'],))
            owner_circle_id = (cur.fetchone() or {})['circle_id']
            if updated['lost_mode']:
                cur.execute("SELECT latitude, longitude FROM telemetry WHERE device_id = %s ORDER BY timestamp DESC LIMIT 1", (device_id,))
                loc = cur.fetchone() or {}
                lat, lon = loc.get('latitude'), loc.get('longitude')
                cur.execute("INSERT INTO sos_events (device_id, user_id, circle_id, latitude, longitude, status) VALUES (%s, %s, %s, %s, %s, 'active')", (device_id, updated['user_id'], owner_circle_id, lat, lon))
                emit_to_circle('sos_alert', {"device_id": device_id, "device_name": updated['device_name'], "latitude": float(lat) if lat else 0, "longitude": float(lon) if lon else 0, "is_breadcrumb": False, "timestamp": time.strftime('%Y-%m-%d %H:%M:%S'), "message": f"CRITICAL: SOS Triggered by {updated['device_name']}!"}, circle_id=owner_circle_id, user_id=updated['user_id'])
            else:
                cur.execute("UPDATE sos_events SET status = 'resolved', resolved_by = %s, resolved_at = CURRENT_TIMESTAMP WHERE device_id = %s AND status IN ('active', 'acknowledged')", (actor_name, device_id))
                emit_to_circle('sos_resolved', {"device_id": device_id, "resolved_by": actor_name}, circle_id=owner_circle_id, user_id=updated['user_id'])
        conn.commit()
        return redirect(request.referrer or url_for('dashboard'))
    finally:
        cur.close()
        conn.close()

@app.route('/enroll', methods=['GET', 'POST'])
def enroll():
    if 'user_id' not in session: return redirect(url_for('login'))
    if request.method == 'POST':
        device_name = request.form['device_name'].strip()
        device_id = 'DEV-' + str(uuid.uuid4())[:8].upper()
        api_key = 'sk_sentinel_' + secrets.token_hex(16)
        conn = get_db_connection()
        cur = conn.cursor()
        try:
            cur.execute("INSERT INTO devices (device_id, user_id, device_name, api_key) VALUES (%s, %s, %s, %s)", (device_id, session['user_id'], device_name, api_key))
            conn.commit()
            return render_template('install.html', api_key=api_key, device_name=device_name)
        finally:
            cur.close()
            conn.close()
    return render_template('enroll.html')

@app.route('/sos')
def sos_interface():
    if 'user_id' not in session: return redirect(url_for('login'))
    conn = get_db_connection()
    cur = conn.cursor(cursor_factory=psycopg2.extras.DictCursor)
    try:
        cur.execute("SELECT s.id, s.acknowledged_by, c.name as circle_name FROM users u LEFT JOIN circles c ON u.circle_id = c.id LEFT JOIN sos_events s ON s.user_id = u.id AND s.status IN ('active', 'acknowledged') WHERE u.id = %s ORDER BY s.timestamp DESC LIMIT 1", (session['user_id'],))
        row = cur.fetchone()
        return render_template('sentinel_sos_system.html', api_key=f"USER_SOS_{session['user_id']}", user_name=session.get('full_name') or session.get('email'), circle_name=row['circle_name'] if row and row['circle_name'] else "Personal Mode", active_sos=row['id'] is not None if row else False, acknowledged_by=row['acknowledged_by'] if row and row['id'] else None)
    finally:
        cur.close()
        conn.close()

@app.route('/register', methods=['GET', 'POST'])
def register():
    error = None
    if request.method == 'POST':
        email = request.form.get('email', '').strip().lower()
        invite_code = request.form.get('invite_code', '').strip().upper()
        if request.form.get('password') != request.form.get('confirm_password'):
            error = "Passwords do not match."
        else:
            conn = get_db_connection()
            cur = conn.cursor(cursor_factory=psycopg2.extras.DictCursor)
            try:
                cur.execute("SELECT id FROM users WHERE email = %s", (email,))
                if cur.fetchone():
                    error = "Account already exists."
                else:
                    circle_id = None
                    if invite_code:
                        cur.execute("SELECT id FROM circles WHERE UPPER(invite_code) = %s", (invite_code,))
                        c = cur.fetchone()
                        if c: circle_id = c['id']
                    
                    cur.execute("INSERT INTO users (prefix, full_name, email, phone_number, place_of_stay, password_hash, circle_id) VALUES (%s, %s, %s, %s, %s, %s, %s) RETURNING id", (request.form.get('prefix', 'Mr.'), request.form.get('full_name', '').strip(), email, request.form.get('phone_number', '').strip(), request.form.get('place_of_stay', '').strip(), generate_password_hash(request.form.get('password')), circle_id))
                    
                    new_id = cur.fetchone()[0]
                    session.clear()
                    session['user_id'], session['email'], session['full_name'] = new_id, email, request.form.get('full_name', '').strip()
                    conn.commit()
                    return redirect(url_for('dashboard'))
            finally:
                cur.close()
                conn.close()
    return render_template('register.html', error=error)

@app.route('/login', methods=['GET', 'POST'])
def login():
    if request.method == 'POST':
        email = request.form['email'].strip().lower()
        conn = get_db_connection()
        cur = conn.cursor(cursor_factory=psycopg2.extras.DictCursor)
        try:
            cur.execute("SELECT * FROM users WHERE email = %s", (email,))
            user = cur.fetchone()
        finally:
            cur.close()
            conn.close()
            
        if user and check_password_hash(user['password_hash'], request.form['password']):
            isadmin = (user['email'].lower() == ADMIN_EMAIL and ADMIN_EMAIL != "")
            if is_maintenance_active() and not isadmin:
                return render_template('system_maintenance.html'), 503
            
            session.clear()
            session.update({'user_id': user['id'], 'email': user['email'], 'full_name': user['full_name'], 'isadmin': isadmin})
            return redirect(url_for('admin_dashboard') if isadmin else url_for('dashboard'))
        return render_template('login.html', error='Invalid credentials.')
    return render_template('login.html')

@app.route('/admin')
def admin_dashboard():
    if 'user_id' not in session or session.get('email', '').lower() != ADMIN_EMAIL: return redirect(url_for('login', admin=1) if 'user_id' not in session else url_for('dashboard'))
    conn = get_db_connection()
    cur = conn.cursor(cursor_factory=psycopg2.extras.DictCursor)
    try:
        cur.execute("SELECT u.id, u.prefix, u.full_name, u.email, u.phone_number, u.place_of_stay, u.account_tier, u.created_at, c.name as circle_name, c.invite_code FROM users u LEFT JOIN circles c ON u.circle_id = c.id ORDER BY u.created_at DESC")
        users = cur.fetchall()
        cur.execute("SELECT d.device_id, d.device_name, d.api_key, d.lost_mode, u.email as owner_email, t.battery_level, t.timestamp, t.ip_address, t.latitude, t.longitude FROM devices d JOIN users u ON d.user_id = u.id LEFT JOIN LATERAL (SELECT battery_level, timestamp, ip_address, latitude, longitude FROM telemetry WHERE device_id = d.device_id ORDER BY timestamp DESC LIMIT 1) t ON true ORDER BY d.created_at DESC")
        devices = cur.fetchall()
        
        return render_template('admin.html', users=users, devices=devices, maintenance_active=is_maintenance_active(), admin_email=ADMIN_EMAIL)
    finally:
        cur.close()
        conn.close()

@app.route('/admin/toggle_maintenance', methods=['POST'])
def admin_toggle_maintenance():
    if 'user_id' not in session or session.get('email', '').lower() != ADMIN_EMAIL: return redirect(url_for('dashboard'))
    conn = get_db_connection()
    cur = conn.cursor()
    try:
        new_state = 'false' if is_maintenance_active() else 'true'
        cur.execute("INSERT INTO system_settings (key, value) VALUES ('maintenance_mode', %s) ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value", (new_state,))
        conn.commit()
        MAINTENANCE_CACHE['last_checked'] = 0 
        return redirect(url_for('admin_dashboard'))
    finally:
        cur.close()
        conn.close()

@app.route('/admin/delete_user/<int:user_id>', methods=['POST'])
def admin_delete_user(user_id):
    if 'user_id' not in session or session.get('email', '').lower() != ADMIN_EMAIL: return redirect(url_for('dashboard'))
    conn = get_db_connection()
    cur = conn.cursor(cursor_factory=psycopg2.extras.DictCursor)
    try:
        cur.execute("SELECT email FROM users WHERE id = %s", (user_id,))
        target = cur.fetchone()
        
        if target and target['email'].lower() == ADMIN_EMAIL:
            return "Cannot delete the System Admin account", 403
            
        cur.execute("DELETE FROM users WHERE id = %s", (user_id,))
        conn.commit()
        return redirect(url_for('admin_dashboard'))
    finally:
        cur.close()
        conn.close()

@app.route('/admin/delete_device/<device_id>', methods=['POST'])
def admin_delete_device(device_id):
    if 'user_id' not in session or session.get('email', '').lower() != ADMIN_EMAIL: return redirect(url_for('dashboard'))
    conn = get_db_connection()
    cur = conn.cursor()
    try:
        cur.execute("DELETE FROM devices WHERE device_id = %s", (device_id,))
        conn.commit()
        return redirect(url_for('admin_dashboard'))
    finally:
        cur.close()
        conn.close()

@app.route('/admin/user/<int:user_id>')
def admin_user_detail(user_id):
    if 'user_id' not in session or session.get('email', '').lower() != ADMIN_EMAIL: return redirect(url_for('dashboard'))
    conn = get_db_connection()
    cur = conn.cursor(cursor_factory=psycopg2.extras.DictCursor)
    try:
        cur.execute("SELECT u.id, u.prefix, u.full_name, u.email, u.phone_number, u.place_of_stay, u.account_tier, u.created_at, c.name as circle_name, c.invite_code FROM users u LEFT JOIN circles c ON u.circle_id = c.id WHERE u.id = %s", (user_id,))
        client = cur.fetchone()
        if not client: return redirect(url_for('admin_dashboard'))
        cur.execute("SELECT d.device_id, d.device_name, d.api_key, d.lost_mode, d.created_at, t.battery_level, t.timestamp, t.ip_address, t.latitude, t.longitude FROM devices d LEFT JOIN LATERAL (SELECT battery_level, timestamp, ip_address, latitude, longitude FROM telemetry WHERE device_id = d.device_id ORDER BY timestamp DESC LIMIT 1) t ON true WHERE d.user_id = %s ORDER BY d.created_at DESC", (user_id,))
        client_devices = cur.fetchall()
        cur.execute("SELECT id, device_id, latitude, longitude, status, acknowledged_by, acknowledged_at, resolved_by, resolved_at, timestamp FROM sos_events WHERE user_id = %s ORDER BY timestamp DESC LIMIT 20", (user_id,))
        sos_logs = cur.fetchall()
        return render_template('admin_user.html', client=client, devices=client_devices, sos_logs=sos_logs)
    finally:
        cur.close()
        conn.close()

@app.route('/logout')
def logout():
    session.clear()
    return redirect(url_for('index'))

if __name__ == '__main__':
    socketio.run(app, host='0.0.0.0', port=5000)