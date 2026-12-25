# Sentinel

Sentinel shows where your devices are, tells you when one goes offline or runs low on battery, and lets a family
circle send and answer SOS alerts. It is a personal project, not an emergency service.

## What it does

| Section | What it is for |
| --- | --- |
| **Map** | Live positions of your devices, your circle's devices and any open SOS |
| **Devices** | Add, rename, remove, see setup steps, mark as lost |
| **Circle** | Create or join a private group and invite people |
| **SOS** | Raise an alert, see its history |
| **Settings** | Profile, password, sign out, delete account |
| **Admin** | All users and devices, maintenance mode (administrator only) |

Alerts are also sent to Discord if a webhook is set.

## How the code is organised

```
app.py               entry point for gunicorn
sentinel/
  config.py          settings from environment variables
  db.py              database connection and tables
  security.py        sign-in, permissions, attempt limits
  devices.py         device queries
  sos.py             SOS: raise, move, acknowledge, resolve
  realtime.py        live updates (Socket.IO)
  alerts.py          Discord messages
  tasks.py           offline check, deleting old locations
  routes/            one file per section, plus api.py for devices
templates/           pages; layout.html holds the menu, base.html the page head
static/              app.css, page scripts and the libraries they use
tests/               run with tests/run.sh
```

## Run it

```bash
cp .env.example .env    # then fill it in
docker compose up -d --build
```

The code is built into the image, so run the second command again after every change.

## Test it

```bash
tests/run.sh
```

This uses throwaway containers and never touches the live database.

## Back up and restore

```bash
docker exec sentinel_db sh -c 'pg_dump -Fc -U "$POSTGRES_USER" "$POSTGRES_DB"' > sentinel.dump
docker exec -i sentinel_db sh -c 'pg_restore --clean --if-exists -U "$POSTGRES_USER" -d "$POSTGRES_DB"' < sentinel.dump
```

Keep a copy of the dump on another machine.

## Device API

Devices send `POST /api/heartbeat` with an `X-API-Key` header and a JSON body:

```json
{"latitude": 41.9, "longitude": 12.5, "battery_level": 80}
```

`POST /api/sos` with the same header raises an SOS. It is accepted even without a position.

## Security notes

- Secrets live only in `.env`, which is ignored by git and left out of the Docker image.
- The database accepts connections from the server itself only. The website is reached through a Cloudflare tunnel.
- Run one gunicorn worker only: live connections and sign-in limits are kept in memory.
