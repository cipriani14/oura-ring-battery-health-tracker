# Oura Ring Battery Health & Power Tracker

<p align="center">
  <img src="https://img.shields.io/badge/Version-v1.2.0-teal.svg" alt="Version: v1.2.0">
  <img src="https://img.shields.io/badge/License-MIT-blue.svg" alt="License: MIT">
  <img src="https://img.shields.io/badge/Python-3.11+-3776AB?logo=python&logoColor=white" alt="Python 3.11+">
  <img src="https://img.shields.io/badge/FastAPI-0.100+-009688?logo=fastapi&logoColor=white" alt="FastAPI">
  <img src="https://img.shields.io/badge/Docker-Ready-2496ED?logo=docker&logoColor=white" alt="Docker Ready">
</p>

A specialized, lightweight web application built to monitor, analyze, and diagnose **Oura Ring battery health, discharge rates, and recharge cycles**. Yes, this was vibe-coded. No, I don't care if you hate me for it. 

---

## 📸 Screenshots

![Dashboard on a desktop browser](docs/screenshots/dashboard.png)

| The page color follows the battery | The stack: one ring per charge | Dark mode |
| :---: | :---: | :---: |
| ![Low battery on a phone](docs/screenshots/phone-low.png) | ![The stack on a phone](docs/screenshots/phone-stack.png) | ![Dark mode on a phone](docs/screenshots/phone-dark.png) |

---

## ✨ Features

- **⚡ A straight answer first**: "Good until Tuesday", with when it runs out and when to charge it to stay above 20%. The page turns yellow, then red as the battery drops, and green on the charger.
- **💍 The ring is the gauge**: The drawn ring fills to the current battery level, in the color you picked. Drag it and the charge sloshes.
- **📈 Ups and downs**: Battery level and daily use on one shared timeline, with a forecast to empty. 7, 30 or 90 days, all history, or any dates.
- **🏗️ The stack**: Every charge adds a ring to the peg. Its width is how long that charge lasted, its color how it compared with your target (allowing for the faster drain at low battery). Tap one for the details, or open the full charge table.
- **🩺 Is it wearing out?**: Compares how long a full charge lasted in the ring's first month of readings with the last 30 days.
- **📅 Your week**: Shows which days are hardest on the battery.
- **👨‍👩‍👧 Who's next on the charger**: With two or more rings, sorts them by which runs out first.
- **📱 Made for phones**: Works from 360px wide, follows the system's light or dark mode, and has its own Home Screen icon.
- **🔌 Multi-Stage Charge Merger**: Automatically consolidates multi-hour charging sessions into single unified charge events.
- **💍 Multi-Ring Support**: Manage and monitor multiple Oura rings simultaneously with their own names, emojis, colors, and battery targets.
- **🔒 Token Encryption at Rest**: Oura Personal Access Tokens are encrypted in SQLite with Fernet (AES + HMAC) and are never returned by the API. Removing a ring erases its token.
- **🔑 Optional Login**: Set `AUTH_PASSWORD` to protect the dashboard and API with a username and password.
- **🚀 Automatic GitHub Release Update Checker**: Notifies you directly in the dashboard when a new release tag is published on GitHub.
- **🔗 Connect with Oura (OAuth2)**: Secure Oura login with automatic token renewal, replacing Oura's deprecated Personal Access Tokens.
- **🛡️ 100% Self-Hosted & Private**: Runs locally on your machine, server, or Docker container with persistent SQLite storage (`oura_tracker.db`).

---

## 🚀 Quick Start

### Option A: Using Docker & Docker Compose (Recommended)

1. **Clone the repository**:
   ```bash
   git clone https://github.com/cipriani14/oura-ring-battery-health-tracker.git
   cd oura-ring-battery-health-tracker
   ```

2. **Set up Environment Variables**:
   ```bash
   cp .env.example .env
   ```
   Edit `.env`: add your Oura app credentials (see [Connecting to Oura](#-connecting-to-oura)) and choose a dashboard password:
   ```env
   OURA_CLIENT_ID=your_client_id
   OURA_CLIENT_SECRET=your_client_secret
   OURA_REDIRECT_URI=http://localhost:8899/oauth/callback
   AUTH_PASSWORD=choose-a-long-password
   ```

3. **Launch Container**:
   ```bash
   docker compose up -d
   ```

4. **Open Web Dashboard**:
   Navigate to [http://localhost:8899](http://localhost:8899) in your browser.

**Updating**: run `docker compose pull && docker compose up -d`. On Unraid, click **Update Stack** in Compose Manager.

**Switching from a version that was built locally** (v1.2.0 and earlier): in your existing `docker-compose.yml`, replace the three `build:` lines with the line below and leave everything else alone, so the app keeps using the same `data` folder.
```yaml
    image: ghcr.io/cipriani14/oura-ring-battery-health-tracker:latest
```

**Running your own changes**: `docker build -t oura-tracker:dev .`, then set `OURA_TRACKER_IMAGE=oura-tracker:dev` in `.env` and run `docker compose up -d`.

---

### Option B: Running Locally with Python (Without Docker)

1. **Clone the repository**:
   ```bash
   git clone https://github.com/cipriani14/oura-ring-battery-health-tracker.git
   cd oura-ring-battery-health-tracker
   ```

2. **Create a Virtual Environment**:
   ```bash
   python3 -m venv venv
   source venv/bin/activate  # On Windows: venv\Scripts\activate
   ```

3. **Install Dependencies**:
   ```bash
   pip install -r requirements.txt
   ```

4. **Configure Environment File**:
   ```bash
   cp .env.example .env
   ```
   Edit `.env` to add your Oura app credentials (and `AUTH_PASSWORD` if other devices can reach the app). The file is loaded automatically.

5. **Start Application**:
   ```bash
   uvicorn app.main:app --host 127.0.0.1 --port 8000
   ```
   Use `--host 0.0.0.0` only if other devices need access, and set `AUTH_PASSWORD` first.

   To run the tests:
   ```bash
   pip install -r requirements-dev.txt
   pytest
   ```

6. **Access Dashboard**:
   Open [http://localhost:8000](http://localhost:8000) in your browser.

---

## 🔑 Connecting to Oura

Oura has **deprecated Personal Access Tokens**: new ones can no longer be created. Rings now connect through Oura's standard OAuth2 login ("Connect with Oura"). It's a one-time setup:

1. Log in at [developer.ouraring.com/applications](https://developer.ouraring.com/applications) and create a new application (any name, e.g. `Battery Tracker`).
2. **Redirect URI:** Oura only allows `http://` addresses for `localhost`, so enter:
   ```
   http://localhost:8899/oauth/callback
   ```
   This works even though the tracker runs on another machine (see step 4). If the tracker is behind HTTPS (a reverse proxy), use that address instead, e.g. `https://oura.example.com/oauth/callback`, and connecting completes automatically.
3. **Scopes:** tick only **Ring Configuration**. That's all the tracker needs: it covers both ring details and battery history. On Oura's consent screen, switch on *Ring configuration settings* and click **Allow**.
4. Copy the **client ID** and **client secret** into `.env`, with the same redirect URI:
   ```env
   OURA_CLIENT_ID=your_client_id
   OURA_CLIENT_SECRET=your_client_secret
   OURA_REDIRECT_URI=http://localhost:8899/oauth/callback
   ```
5. Restart (`docker compose up -d`) and click **+ → Connect with Oura**:
   - Oura opens in a **new tab**. Log in as the ring's owner and approve.
   - That tab then tries to open `localhost:8899/…` and shows an error like *"This site can't be reached"*. **That's expected.**
   - Copy the full address from that tab (it contains `code=`), paste it into the **Finish connecting** box, and click **Finish connecting**. Do it within a few minutes.

Each family member's ring connects the same way, while logged in to *their* Oura account. A private browser window makes switching accounts easier.

Access tokens renew automatically. If Oura ever revokes access, the dashboard shows a **Reconnect with Oura** banner.

**Already using a Personal Access Token?** It keeps working for now. To move a ring to the new login before Oura switches tokens off, open **Settings**, select the ring, and click **Switch to Oura login**. The ring keeps its history.

---

## 📁 Environment Variables Reference

| Variable | Default Value | Description |
| :--- | :--- | :--- |
| `OURA_CLIENT_ID` | *(None)* | Client ID of your Oura OAuth application. Enables **Connect with Oura**. |
| `OURA_CLIENT_SECRET` | *(None)* | Client secret of your Oura OAuth application |
| `OURA_REDIRECT_URI` | *(derived from request)* | Must exactly match a redirect URI registered with Oura, e.g. `http://localhost:8899/oauth/callback` |
| `OURA_OAUTH_SCOPES` | *(blank)* | Space-separated OAuth scopes to request. Blank uses the scopes enabled on your app in Oura's portal. |
| `OURA_PAT` | *(None)* | Legacy: a Personal Access Token used to create the first ring on startup |
| `AUTH_PASSWORD` | *(None)* | Enables a login (HTTP Basic auth) for the dashboard and API. **Set this whenever the app is reachable from other devices.** |
| `AUTH_USERNAME` | `admin` | Username for the login |
| `SECRET_KEY` | *(auto-generated)* | Key for encrypting stored tokens. If unset, a random key is created next to the database (`.oura_tracker_secret.key`, mode 0600). Back it up together with the database. |
| `DATABASE_URL` | `sqlite:///./oura_tracker.db` | Connection string for SQLite persistent storage |
| `POLL_INTERVAL_MINUTES` | `60` | Background polling frequency for the Oura API (minimum 5) |
| `ALLOWED_HOSTS` | *(any)* | Comma-separated `Host` header allow-list, e.g. `localhost,127.0.0.1,oura.lan`. Protects against DNS-rebinding. |
| `ALLOWED_ORIGINS` | *(same origin)* | Extra origins allowed to make changes, for unusual reverse-proxy setups |
| `UPDATE_CHECK` | `true` | Set to `false` to stop the app from checking GitHub for new releases |
| `ENABLE_API_DOCS` | `false` | Set to `true` to serve the interactive API docs at `/docs` |
| `LOG_LEVEL` | `INFO` | Python log level |

---

## 💻 What Else You Need to Know & Hosting Options

### 1. 24/7 Polling & Background Sync
Because Oura syncs battery updates when your phone connects to the ring, the app continuously polls the Oura API every hour (`POLL_INTERVAL_MINUTES=60`). For continuous historical tracking:
- **Local Machine**: Keep the Python process or Docker container running in the background.
- **Home Server / NAS**: Excellent candidate for home servers running **Unraid**, **Raspberry Pi**, **Synology**, or **Home Assistant** via Docker.
- **Free/Low-Cost Cloud Hosting**: You can deploy this app to platforms like **Render**, **Railway**, **Fly.io**, or any cheap VPS ($3-5/mo) by setting your environment variables in their control panel.

### 2. Security Notes
- **Set `AUTH_PASSWORD`** before exposing the app beyond your own machine. Without it, anyone who can reach the port can view your battery history and add or remove rings (they still can't read your stored tokens).
- **Use HTTPS** if you reach the app over the internet: put it behind a reverse proxy such as Caddy, Traefik or Nginx Proxy Manager. Basic auth over plain HTTP sends the password unencrypted.
- **Back up `data/`** as a whole: it holds both the database and the generated encryption key.
- The container runs as an unprivileged user, and the page loads no third-party scripts (fonts are bundled locally) under a strict Content-Security-Policy.
- Upgrading from v1.0.1 or earlier: stored tokens are re-encrypted automatically on first start. If you had set a custom `SECRET_KEY`, keep it set.

Found a vulnerability? Please report it privately via [GitHub Security Advisories](https://github.com/cipriani14/oura-ring-battery-health-tracker/security/advisories/new) rather than a public issue.

---

## 🛠️ Tech Stack

- **Backend**: FastAPI (Python 3.11), SQLAlchemy, Uvicorn
- **Database**: SQLite
- **Frontend**: Jinja2 Templates, plain CSS & JavaScript with hand-drawn SVG (no libraries, no build step). Bundled fonts: Bagel Fat One and Figtree (SIL Open Font License)
- **Containerization**: Docker, Docker Compose

---

## 📄 License

This project is licensed under the [MIT License](LICENSE).
