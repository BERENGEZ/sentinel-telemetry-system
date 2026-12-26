# Sentinel

Sentinel shows my devices on a map, tells me when one goes offline or runs low on battery, and lets my family
send and answer SOS alerts. It is a personal project, not an emergency service.

Built with Flask, PostgreSQL, Socket.IO and Leaflet, and run with Docker Compose behind a Cloudflare tunnel.

## Pages

- **Map**: devices, their recent path and any open SOS
- **Devices**: add, rename, remove or mark as lost
- **Circle**: a private family group with invite codes
- **SOS**: send an alert and see past ones
- **Settings**: profile, password, delete account
- **Admin**: users, devices and maintenance mode

## How the code is organised

```
app.py               entry point for gunicorn
sentinel/
  config.py          settings from environment variables
  db.py              database connection and tables
  security.py        sign-in, permissions, attempt limits
  devices.py         device queries
  sos.py             SOS: start, update position, acknowledge, resolve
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
