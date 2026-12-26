# Changelog

## Unreleased

### 🎨 A completely new look
- The page now opens with a plain answer ("Good until Tuesday") and a ring that fills to the battery level. The background color follows the battery: blue, yellow, red, and green while charging.
- **The stack** replaces the charge list: every charge is a ring on a peg, as wide as it lasted. The full table is still there, one tap away.
- Battery level and daily use share one timeline and one range picker, with a forecast to empty.
- New: **Is it wearing out?** compares the ring's first month with the last 30 days, and **Your week** shows which days use the most battery.
- With two or more rings, **Who's next on the charger** sorts them by which runs out first.
- **Forecasts follow the battery level.** Rings drain faster in the lower half, so the app now learns each ring's own curve instead of using one average. Run-out times near the end are no longer too optimistic.
- Daily-use colors now compare each day with what's usual for that ring at that battery level, so a normal low-battery day isn't marked as heavy use.
- Light and dark mode, bottom-sheet dialogs on phones, and a Home Screen icon.
- Chart.js is gone. The charts are drawn by the page itself.
- Demo mode shows one consistent simulated ring instead of unrelated sample numbers.

### 🐳 Ready-made Docker image
- `docker-compose.yml` now pulls `ghcr.io/cipriani14/oura-ring-battery-health-tracker:latest` instead of building from source, so Unraid's **Update Stack** button (or `docker compose pull && docker compose up -d`) updates the app. Images are published for x86-64 and ARM64. See the README for switching an existing install.

### 🐛 Fixes
- Daily use needs at least 6 hours of readings, so today no longer shows a false spike just after the (UTC) day starts.
- The server no longer freezes for 30 seconds or more when several pages load at once.
- The chart no longer gets stuck under a blue selection box in iPad Safari.
- Browsers pick up new styles and scripts right after an upgrade.

## v1.2.0 — 2026-12-16

Oura has deprecated Personal Access Tokens, so this release adds **Connect with Oura** (OAuth2). New users need it to set up the app, and existing users should switch to it before Oura turns old tokens off.

### ⚠️ Upgrading
1. Create an application at [developer.ouraring.com/applications](https://developer.ouraring.com/applications):
   - **Redirect URI:** `http://localhost:8899/oauth/callback`. Oura only allows `http://` for `localhost`; this works even when the tracker runs on another machine.
   - **Scopes:** tick **Ring Configuration** only.
2. Add these to `.env`:
   ```env
   OURA_CLIENT_ID=...
   OURA_CLIENT_SECRET=...
   OURA_REDIRECT_URI=http://localhost:8899/oauth/callback
   ```
3. Rebuild: `docker compose up -d --build`
4. For each existing ring, open **⚙️ Settings → Switch to Oura login**. History is kept.

Existing token-based rings keep working until you switch them.

### ✨ Connect with Oura (OAuth2)
Oura has deprecated Personal Access Tokens and no longer lets people create new ones (#1). Rings can now connect through Oura's OAuth2 login:
- A **Connect with Oura** button in *Add Ring*, with authorization-code flow, PKCE and single-use `state`.
- Access tokens renew automatically, and Oura's single-use refresh tokens are saved immediately after each renewal.
- A **Reconnect with Oura** banner appears if Oura revokes access.
- Existing token-based rings keep working, and can be switched to the new login from Settings.
- Works without HTTPS: Oura only accepts `http://` redirects to `localhost`, so with `http://localhost:8899/oauth/callback` Oura opens in a new tab and you paste the resulting address back into the dashboard. Behind HTTPS, it completes automatically.
- Removing an OAuth ring revokes its access token with Oura.
- New settings: `OURA_CLIENT_ID`, `OURA_CLIENT_SECRET`, `OURA_REDIRECT_URI`, `OURA_OAUTH_SCOPES` (blank by default, so the scopes ticked in Oura's developer portal apply). Only the **Ring Configuration** scope is needed.

### 🐛 Fixes
- Uses Oura's own `charging` and `in_charger` flags for battery samples, so charging periods are excluded from drain-rate measurements accurately.
- Sends an explicit `User-Agent`, which the Oura API now requires.
- Battery samples without a timestamp are skipped instead of being stamped with the current time.

## v1.1.0 — 2026-12-16

A security-focused release. Upgrading is recommended for everyone.

### ⚠️ Before you upgrade
- **Back up your `data/` folder.** On first start, stored Oura tokens are re-encrypted in a new format that older versions can't read. To roll back, restore this backup along with the old code.
- **Rebuild the container** (`docker compose up -d --build`). The app code is now built into the image instead of mounted from the host, so editing files on the server has no effect until you rebuild.
- **Set `AUTH_PASSWORD`** in `.env` if anything other than the host itself can reach the app.
- If you started the app under a custom Compose project name, add `COMPOSE_PROJECT_NAME=<that name>` to `.env`. Otherwise the new container's name conflicts with the old one.
- After upgrading, back up `data/` again: it now also holds the encryption key (`.oura_tracker_secret.key`).

### 🔒 Security
- Stored Oura tokens are now encrypted with Fernet (AES + HMAC). The old scheme was a reversible XOR with a publicly known default key. Existing tokens are migrated automatically.
- Optional dashboard login (HTTP Basic auth) via `AUTH_PASSWORD` / `AUTH_USERNAME`, with lockout after repeated failed attempts.
- Fixed stored cross-site scripting (XSS) through ring labels. All page scripts now run under a strict Content-Security-Policy.
- Cross-site requests can no longer make changes (CSRF protection). Optional `ALLOWED_HOSTS` protects against DNS rebinding.
- Chart.js is bundled locally instead of loaded from an unpinned CDN.
- Ring input is validated, and the CSV export can no longer carry spreadsheet formulas.
- Removing a ring now erases its stored token.
- Syncs are throttled per ring, so the Oura API can't be hammered.
- The container runs as an unprivileged user with Linux capabilities dropped.
- API docs are off by default (`ENABLE_API_DOCS=true` turns them on), and security headers are added to every response.

### 🐛 Fixes
- No longer stores a made-up 85% reading when the Oura API returns no data.
- The hourly sync fetches only the last 7 days instead of re-downloading the full history.
- The drain rate leaves out charging periods, so a top-up no longer hides the real rate. Days with no data show as gaps instead of repeating the previous day.
- Custom date ranges now filter the history and drain-rate charts.
- Fixed a JavaScript error on every dashboard refresh, and fixed the colour picker in Settings.
- The dashboard shows `--` instead of placeholder numbers when there's no data.
- `.env` is now loaded when running without Docker.
- `check_oura_api.py` now sends the real token instead of the encrypted one.

### ✨ Improvements
- Ring comparison table, shown when two or more rings are registered.
- Editable target battery life per ring.
- Keyboard and click-outside closing for dialogs, plus a better layout on narrow screens.
- Faster history sync for large backfills.
- New settings: `UPDATE_CHECK`, `ALLOWED_ORIGINS`, `LOG_LEVEL`.
- Automated test suite with GitHub Actions CI.

## v1.0.1

Charge session merger, battery metrics, and GitHub update checker.
