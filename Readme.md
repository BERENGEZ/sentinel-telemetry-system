# 🌍 Sentinel: Enterprise IoT Telematics Platform

**Sentinel** is a production-grade, full-stack fleet tracking and telemetry ingestion platform. Designed with a Zero-Trust security architecture and a highly optimized relational database, it allows users to provision hardware nodes, track live geographical coordinates, monitor battery vitals, and execute remote security protocols.

## 🚀 Key Features

- **Real-Time Command Center:** A sleek, dark-mode dashboard utilizing **Leaflet.js** to map fleet locations, render historical telemetry trails, and auto-focus bounding boxes.
- **Role-Based Access Control (RBAC):** Built-in "Admin Mode" dashboard logic. Standard operatives only see their assigned hardware; System Admins visualize the entire global fleet dynamically.
- **Cross-Platform Edge Agents:** Includes native, auto-generated deployment payloads for device tracking:
  - **Windows:** Persistent PowerShell daemon running under `NT AUTHORITY\SYSTEM` (bypasses battery throttling).
  - **Linux:** Background `systemd` daemon utilizing Wi-Fi NetworkManager triangulation and IP fallbacks.
  - **Mobile:** Configuration macros for iOS (Apple Shortcuts) and Android (Automate).
- **Panic Protocol & Webhooks:** Integrated event-driven Discord webhooks for instant low-battery alerts and remote "Lost Mode" triggers.
- **Asynchronous UX:** Dynamic map rendering and background API fetches ensure the UI never freezes during data ingestion.

---

## 🛠️ Tech Stack & Architecture

### Backend & API

- **Python / Flask:** Core REST API and routing.
- **Gunicorn:** Multi-worker WSGI server for concurrent telemetry ingestion.
- **PostgreSQL:** Relational database utilizing `LEFT JOIN LATERAL` optimization for high-speed coordinate queries.
- **Werkzeug:** Cryptographic password hashing and session management.

### Frontend

- **Tailwind CSS:** Utility-first framework for a responsive, enterprise-grade UI.
- **Leaflet.js & OpenStreetMap:** High-performance interactive mapping.
- **Jinja2:** Server-side HTML templating with secure boolean state passing.

### Infrastructure & DevOps (The Proxmox Lab)

- **Docker & Docker Compose:** Fully containerized microservices (API + Database).
- **Cloudflare Tunnels:** Public internet traffic routing without exposing origin server IPs or opening firewall ports.
- **Tailscale (WireGuard):** Zero-Trust, passwordless SSH access for secure, backend server management.
- **Environment Isolation:** Strict `.env` credential management ensuring zero hardcoded secrets in the codebase.

---

## 🔒 Security Posture

Sentinel was engineered with enterprise security standards in mind:

1. **Zero-Trust Access:** Admin SSH access is restricted exclusively to authenticated Tailscale network nodes.
2. **Obfuscated Origin:** Public traffic is routed through Cloudflare, preventing DDoS attacks and IP scanning.
3. **SQL Injection Prevention:** 100% of database interactions utilize `psycopg2` parameterized queries.
4. **Environment Variables:** Application keys, database credentials, and admin fallbacks are strictly managed via Docker `.env` files and stripped from source control.

---

## ⚙️ Local Deployment

To run Sentinel locally or on a private server:

**1. Clone the repository**

```bash
git clone https://github.com/BERENGEZ/sentinel-telemetry-system.git
cd sentinel

**2. Configure the environment**
Create a .env file in the root directory and populate your secrets:

FLASK_SECRET_KEY=your_super_secret_key
POSTGRES_DB=sentinel_data
POSTGRES_USER=postgres
POSTGRES_PASSWORD=your_database_password
DISCORD_WEBHOOK_URL=your_discord_webhook
ADMIN_EMAIL=admin@yourdomain.com
ADMIN_PASS=secure_admin_password

**3. Launch the fleet**
Docker compose up -d
```
