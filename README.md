# Oura Ring Battery Health & Power Tracker

<p align="center">
  <img src="https://img.shields.io/badge/Version-v1.1.0-teal.svg" alt="Version: v1.1.0">
  <img src="https://img.shields.io/badge/License-MIT-blue.svg" alt="License: MIT">
  <img src="https://img.shields.io/badge/Python-3.11+-3776AB?logo=python&logoColor=white" alt="Python 3.11+">
  <img src="https://img.shields.io/badge/FastAPI-0.100+-009688?logo=fastapi&logoColor=white" alt="FastAPI">
  <img src="https://img.shields.io/badge/Docker-Ready-2496ED?logo=docker&logoColor=white" alt="Docker Ready">
</p>

A specialized, lightweight web application built to monitor, analyze, and diagnose **Oura Ring battery health, discharge rates, and recharge cycles**. Yes, this was vibe-coded. No, I don't care if you hate me for it. 

---

## 📸 Screenshots

| Main Dashboard & Battery Metrics | 
| :---: | 
| ![Dashboard Preview](docs/screenshots/dashboard.png) | 

---

## ✨ Features

- **⚡ Real-Time Battery State**: Displays live battery percentage, charging state (`normal`, `low`, `charging`, `full`), hardware generation, and firmware version.
- **📉 Daily Drain Rate Line Graph (%/day)**: Dedicated Chart.js line graph plotting net daily power consumption over 7, 14, 30, or 90 days with color-coded baseline bands (Healthy <16%, Moderate Wear 16–25%, Degraded >25%) to track cell efficiency over time.
- **⏱️ Recharge Cycle & Duration Metrics**: Computes average days between charges and average time to charge per session.
- **🔌 Multi-Stage Charge Merger**: Automatically consolidates multi-hour charging sessions into single unified charge events.
- **📊 Daily Discharge Rate Analytics**: Calculates actual daily battery consumption (`%/day`) based on rolling historical sync logs.
- **⏳ Remaining Runtime Estimator**: Accurately projects remaining battery life in hours and days before reaching 0%.
- **🩺 Battery Cell Health Rating**: Evaluates degradation by comparing actual daily drain against nominal baselines (12-15%/day for ~7-day runtime).
- **📈 Discharge & Recharge Curves**: Interactive Chart.js graphs displaying continuous battery level history over 7, 14, 30, or 90 days.
- **💍 Multi-Ring Support**: Manage and monitor multiple Oura rings simultaneously with custom labels, emojis, color tags, purchase dates, and individual target runtimes.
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
   docker compose up -d --build
   ```

4. **Open Web Dashboard**:
   Navigate to [http://localhost:8899](http://localhost:8899) in your browser.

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
5. Restart (`docker compose up -d --build`) and click **+ Add Ring → Connect with Oura**:
   - Oura opens in a **new tab**. Log in as the ring's owner and approve.
   - That tab then tries to open `localhost:8899/…` and shows an error like *"This site can't be reached"*. **That's expected.**
   - Copy the full address from that tab (it contains `code=`), paste it into the **Finish Connecting** box on the dashboard, and click **Finish Connecting**. Do it within a few minutes.

Each family member's ring connects the same way, while logged in to *their* Oura account. A private browser window makes switching accounts easier.

Access tokens renew automatically. If Oura ever revokes access, the dashboard shows a **Reconnect with Oura** banner.

**Already using a Personal Access Token?** It keeps working for now. To move a ring to the new login before Oura switches tokens off, open **⚙️ Settings**, select the ring, and click **Switch to Oura login**. The ring keeps its history.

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
- The container runs as an unprivileged user, and the page loads no third-party scripts (Chart.js is bundled locally) under a strict Content-Security-Policy.
- Upgrading from v1.0.1 or earlier: stored tokens are re-encrypted automatically on first start. If you had set a custom `SECRET_KEY`, keep it set.

Found a vulnerability? Please report it privately via [GitHub Security Advisories](https://github.com/cipriani14/oura-ring-battery-health-tracker/security/advisories/new) rather than a public issue.

---

## 🛠️ Tech Stack

- **Backend**: FastAPI (Python 3.11), SQLAlchemy, Uvicorn
- **Database**: SQLite
- **Frontend**: Jinja2 Templates, Vanilla CSS & JavaScript, Chart.js (bundled)
- **Containerization**: Docker, Docker Compose

---

## 📄 License

This project is licensed under the [MIT License](LICENSE).
