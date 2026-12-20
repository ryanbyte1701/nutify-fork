<p align="right">
<a href="https://www.buymeacoffee.com/DartSteven" target="_blank">
  <img src="https://img.buymeacoffee.com/button-api/?text=Buy%20me%20a%20coffee&amp;&amp;slug=DartSteven&amp;button_colour=FFDD00&amp;font_colour=000000&amp;font_family=Cookie&amp;outline_colour=000000&amp;coffee_colour=ffffff" width="160"/>
</a>
</p>

<div align="center">
  <img src="pic/Nutify_Logo.png" alt="Nutify official logo" width="200"/>
</div>

<p align="center">
  <a href="https://github.com/ryanbyte1701/nutify-fork/blob/main/changelog.md" target="_blank">
    <!-- NUTIFY_RELEASE_BADGE_START -->
    <img alt="Changelog" src="https://img.shields.io/badge/changelog-1.0.0-green">
    <!-- NUTIFY_RELEASE_BADGE_END -->
  </a>
  <a href="https://github.com/DartSteven/Nutify/wiki" target="_blank">
    <img alt="Wiki" src="https://img.shields.io/badge/wiki-updated-0ea5e9">
  </a>
  <a href="https://github.com/DartSteven/Nutify/discussions" target="_blank">
    <img alt="Discussions" src="https://img.shields.io/badge/community-discussions-orange">
  </a>
  <a href="https://github.com/ryanbyte1701/nutify-fork/actions/workflows/ci.yml" target="_blank">
    <img alt="CI" src="https://github.com/ryanbyte1701/nutify-fork/actions/workflows/ci.yml/badge.svg">
  </a>
  <a href="https://github.com/ryanbyte1701/nutify-fork/releases" target="_blank">
    <img alt="GitHub Release" src="https://img.shields.io/github/v/release/ryanbyte1701/nutify-fork">
  </a>
</p>

<h1 align="center">Nutify - UPS Monitoring System</h1>

Nutify is an open-source UPS monitoring and management platform built on top of <a href="https://networkupstools.org">Network UPS Tools (NUT)</a>. It provides real-time status, historical telemetry, alerts, scheduled reports, and interactive charts through a modern web interface. From single-UPS setups to mixed local/remote multi-UPS fleets, Nutify helps you configure, monitor, and operate your power infrastructure from one place.
> **About this fork.** `nutify-fork` is a maintained fork of
> [DartSteven/Nutify](https://github.com/DartSteven/Nutify). It merges the open
> upstream fixes and adds reliable Synology/NAS deployment, a mobile layout,
> honest live charts, accent themes, NTP drift monitoring, an optional
> no-login LAN mode, and a security review. See [`changelog.md`](changelog.md)
> under *Fork* for the full list. Report fork issues in this repository.

<p align="center">
  <img src="pic/Readme/Main-Light.jpg" alt="Energy dashboard" width="640"/>
</p>

<p align="center">
  <img src="pic/Readme/Battery-Light.jpg" alt="Battery dashboard" width="220"/>
  <img src="pic/Readme/Power-Light.jpg" alt="Power dashboard" width="220"/>
  <img src="pic/Readme/Voltage-Light.jpg" alt="Voltage dashboard" width="245"/>
</p>

<p align="center">
  <img src="pic/Readme/Energy-Light.jpg" alt="Energy dashboard" width="220"/>
  <img src="pic/Readme/EnergyDetails-Light.jpg" alt="Energy Details dashboard" width="275"/>
</p>



## Current Version

<!-- NUTIFY_CURRENT_VERSION_START -->
- Version: `1.0.0` (nutify-fork, Stable)
<!-- NUTIFY_CURRENT_VERSION_END -->

**Upgrading from upstream Nutify 0.3.0:** keep your existing data folder. New
tables are created on first start, and existing settings, targets and history
are kept. Back up the folder first (it is a single SQLite database plus
config files). Versions older than 0.3.0 are not supported; start those from
an empty folder.

**Docker images:** each release is built for amd64 and arm64 and published as
`ghcr.io/ryanbyte1701/nutify-fork:1.0.0` (multi-arch; `latest` follows `main`).
Use it by setting `NUTIFY_IMAGE=ghcr.io/ryanbyte1701/nutify-fork:1.0.0` in
`.env`, or build locally with `docker compose up -d --build`.

## Supported Architectures

Nutify is available for multiple hardware platforms:

| Architecture | Docker Image Tag | Devices |
|--------------|------------------|---------|
| 🖥️ **AMD64/x86_64** | dartsteven/nutify:latest-amd64 | Standard PCs, servers, most cloud VMs |
| 🍎 **Apple Silicon (ARM64)** | dartsteven/nutify:latest-mac-arm64  | Apple M1/M2/M3+ Macs running Docker |
| 🍓 **Raspberry Pi 3 – 32-bit OS required** | dartsteven/nutify:latest-raspberrypi3-armv7 | For Raspberry Pi 3 running a 32-bit OS |
| 🍓 **Raspberry Pi 4 – 32-bit OS required** | dartsteven/nutify:latest-raspberrypi4-armv7 | For Raspberry Pi 4 running a 32-bit OS |
| 🍓 **Raspberry Pi 4 / 5 – 64-bit OS required** | dartsteven/nutify:latest-raspberrypi5-arm64 | For Raspberry Pi 4 or 5 running a 64-bit OS |

## Quick Start (Docker)

The Compose file builds this fork's image locally (or pulls it from GHCR when
`NUTIFY_IMAGE` is set). It avoids privileged mode and the complete host
`/dev` tree; only Linux USB device nodes (major 189) and read-only udev
metadata are exposed so the setup wizard can find a USB UPS.

```bash
git clone https://github.com/ryanbyte1701/nutify-fork.git && cd nutify-fork
cp .env.example .env
sed -i "s/^SECRET_KEY=.*/SECRET_KEY=$(openssl rand -hex 32)/" .env
# edit .env: TZ, NUTIFY_CURRENCY, PUID/PGID, AUTH_ENABLED ...
docker compose up -d --build
```

Open `http://<host>:5050` and follow the setup wizard.

| File | Use it when |
| --- | --- |
| [`docker-compose.yaml`](docker-compose.yaml) | Standard Linux host; Nutify drives a USB UPS or talks to remote NUT servers. |
| [`docker-compose.synology.yaml`](docker-compose.synology.yaml) | Synology DSM — DSM keeps the USB UPS, Nutify connects to DSM's NUT server. |
| `docker-compose.hardware.yaml` (override) | A serial or non-USB device needs to be passed through. |
| `docker-compose.oidc.yaml` (override) | SSO configured from environment variables. |

### Synology DSM

DSM grabs a USB UPS for its own UPS service, so a container cannot open the
same device. The reliable setup is to let DSM keep it and run its NUT server:

1. **Control Panel → Hardware & Power → UPS**: enable UPS support, enable
   *network UPS server*, and add the NAS's own IP under *Permitted DiskStation
   Devices*.
2. Create `/volume1/docker/nutify`, copy `docker-compose.synology.yaml` there
   as `docker-compose.yaml`, and add a `.env` with `SECRET_KEY`, `PUID`/`PGID`
   (run `id` over SSH; usually `1026`/`100`), `TZ` and `NUTIFY_CURRENCY`.
3. **Container Manager → Project → Create** from that folder.
4. In the wizard choose *Remote NUT*: host `127.0.0.1` (or the NAS IP), port
   `3493`, UPS `ups`, user `monuser`, password `secret` (DSM's fixed
   built-in credentials).

What changed for Synology in this fork: startup no longer crashes on
ACL-managed shares, `PUID`/`PGID` match file ownership, port 443 is no
longer claimed (HTTPS defaults to host port 5443), forced public DNS was
removed, and remote-only setups on `127.0.0.1` no longer try to start local
drivers. The container log prints exactly which folder is unwritable and how
to fix it.

To let Nutify own the USB UPS instead, disable UPS support in DSM and use the
standard `docker-compose.yaml`.

### Login on or off

`AUTH_ENABLED=true` (default) requires the Nutify login. For a trusted home or
lab network you can set `AUTH_ENABLED=false`:

- Only clients in `AUTH_DISABLED_ALLOWED_NETWORKS` are served (default:
  loopback, `10/8`, `172.16/12`, `192.168/16`, `100.64/10`, link-local and
  IPv6 ULA). Everyone else gets HTTP 403.
- Everyone on those networks is an administrator, including UPS commands
  such as shutdown. **Never publish the port to the internet with login off.**
- Behind a reverse proxy, set `TRUSTED_PROXIES` so the real client address is
  used.
- Setup run with login off creates an `admin` account with a random password.
  To turn login on later (or recover a lost password), run
  `docker exec -it Nutify nutify-reset-admin` and choose a new password.

Serving Nutify over HTTPS through a reverse proxy? Set
`NUTIFY_SECURE_COOKIES=true` so the session cookie is marked Secure.

Regardless of login, state-changing requests sent from another website are
rejected (Origin check), and requests for unknown public host names are
refused to block DNS rebinding. **Behind a reverse proxy with a domain name,
set `NUTIFY_ALLOWED_HOSTS=nutify.example.com`** (or you will get "Unknown host
name"). Add public proxy origins to `NUTIFY_ALLOWED_ORIGINS`
if your proxy rewrites the `Host` header.

### Environment reference

| Variable | Default | Purpose |
| --- | --- | --- |
| `SECRET_KEY` | *(required)* | Session signing and credential encryption. Keep it stable. |
| `TZ` | `UTC` | Container timezone and the wizard's default timezone (IANA name). |
| `NUTIFY_CURRENCY` | `USD` | Default energy-cost currency (ISO 4217). |
| `NUTIFY_SQLITE_WAL` | `true` | SQLite write-ahead logging (fewer "database is locked" errors). Set `false` only if `instance/` is on an NFS/SMB share. |
| `PUID` / `PGID` | image default `1000` | Run as the owner of `./Nutify` (NAS shares). |
| `AUTH_ENABLED` | `true` | `false` disables login (trusted LAN only). |
| `AUTH_DISABLED_ALLOWED_NETWORKS` | private ranges | CIDRs allowed while login is off; `any` to skip. |
| `TRUSTED_PROXIES` | *(empty)* | Proxies whose `X-Forwarded-For` is trusted. |
| `NUTIFY_ALLOWED_ORIGINS` | *(empty)* | Extra origins allowed to make changes. |
| `NUTIFY_ALLOWED_HOSTS` | *(empty)* | Public host names (reverse proxy) Nutify answers to; IPs and LAN names always work. `*.example.com` supported. |
| `AUTH_TRUSTED_HEADER` | *(empty)* | Reverse-proxy SSO header with the username (e.g. `Remote-User`); only from `TRUSTED_PROXIES`. Existing Nutify accounts only unless `AUTH_TRUSTED_HEADER_AUTOCREATE=true`. |
| `AUTH_TRUSTED_HEADER_GROUPS` / `AUTH_TRUSTED_HEADER_ADMIN_GROUP` | *(empty)* | Groups header and the group that maps to administrator (with auto-create). |
| `PUBLIC_STATUS_API` | `false` | Serve `/api/data/all` without login (dashboard widgets). |
| `NTP_ENABLED` | `true` | Clock-drift monitoring. |
| `NTP_SERVERS` | `pool.ntp.org,time.cloudflare.com` | Servers to compare against (`host` or `host:port`). |
| `NTP_CHECK_INTERVAL` | `3600` | Seconds between checks. |
| `NTP_MAX_DRIFT_MS` | `2000` | Drift that turns the top-bar clock amber. |
| `NUTIFY_HTTP_PORT` / `NUTIFY_HTTPS_PORT` / `NUTIFY_NUT_PORT` | `5050` / `5443` / `3493` | Host ports. The `3493` (upsd) mapping is commented out in `docker-compose.yaml`; uncomment it for netserver mode. |
| `NUTIFY_IMAGE` / `NUTIFY_DOCKERFILE` | local build / AMD64 | Use a registry image, or build for arm64. |
| `SSL_ENABLED` | `false` | Serve HTTPS from `./Nutify/ssl`. |
| `NUTIFY_SECURE_COOKIES` | `false` | Mark the session cookie Secure (HTTPS reverse proxy). |
| `NUTIFY_CSP` | `on` | Content-Security-Policy header; `off` to disable. |
| `SOCKETIO_ALLOWED_ORIGINS` | *(empty)* | Exact reverse-proxy origins for realtime updates. |

### Time sync (NTP)

Containers share the host clock and Nutify never changes it. It compares the
clock with NTP servers, shows offset/stratum/last check in
**Settings → Advanced → Clock**, and turns the top-bar clock amber when the
drift exceeds `NTP_MAX_DRIFT_MS`. Fix drift in the host settings (Synology:
Control Panel → Regional Options → Time).

### Stale data recovery (remote NUT servers)

Small remote NUT servers (for example a Raspberry Pi Zero W with a USB UPS)
sometimes keep answering `Data stale` / `Driver not connected` until the
driver is restarted. Each Multi-UPS target can opt in to automatic recovery in
**Settings → Advanced → NUT & Clock → NUT Manager → Edit target → Stale data
recovery** (off by default, stored per target in the database):

* **Stale after** (default 60 s, min 15 s): how long the data must be stale.
* **Action**: *Reconnect only* (re-read the UPS) or *Reload driver on the NUT
  server*, which runs `upscmd <ups>@<host> driver.reload-or-exit` (NUT 2.8+,
  falls back to `driver.reload`; on Debian/Raspberry Pi OS the
  `nut-driver@` systemd unit restarts an exited driver).
* **Cooldown** (default 300 s) and **max attempts per hour** (default 4).
* **upsd user/password** for the reload action. The password is stored
  encrypted with `SECRET_KEY` and never shown again. Without one, Nutify tries
  the credentials from `upsmon.conf` MONITOR lines.

On the NUT server add an account with instant-command rights to
`upsd.users` and reload upsd (`systemctl reload nut-server`):

```ini
[nutify]
  password = <strong password>
  instcmds = driver.reload-or-exit driver.reload
```

Every detection, attempt, result, skip (cooldown/limit) and the final
"recovered" event (with the stale duration) is shown in the card's recovery
log and written to the system log. **Test now** runs the configured action
once. A watchdog on the NUT server itself (cron running
`systemctl restart nut-driver@<ups>` when `upsc` says stale) remains a good
backup, for example when the Pi is unreachable.

### Energy rates

**Settings → Power & Energy** holds the flat price per kWh and optional
time-of-use rates per UPS: each rate has a price, days, a start/end time
(22:00–06:00 runs into the next morning, equal times mean all day), optional
months for seasonal prices and a priority (highest wins). Times use the UPS
timezone; hours outside every rate use the flat price.

The Energy page compares today, this week, month and year with the previous
period (the % change is measured against the same point of that period) and
charts the last 12 months or 30 days; periods without data show "No data".

### Appearance and mobile

The palette button in the top bar switches skins: **Material 3** (the default,
Google's Material 3 Expressive look with tonal colors built from the accent),
Classic and Next. It also sets Light/Dark/Auto (follows the OS) and one of
seven accent colors. A skin you picked before keeps working. On phones
the sidebar becomes a bottom tab bar and the header shows the UPS picker and
live metrics in two rows. Nutify can be added to the home screen.

For reverse proxies, SSO and serial devices see the upstream
[wiki](https://github.com/DartSteven/Nutify/wiki); those parts are unchanged.

## Overview page (several UPS)

With more than one UPS configured (multi profile), **Home** is a fleet overview:
every UPS as a card (status, battery, load, runtime, power, input/output
voltage, last update), fleet totals, and one list of every active warning and
alarm. Alerts are computed on the server (`GET /api/fleet/overview`) from NUT
status flags (OB, LB, OVER, RB, BYPASS, OFF, FSD, ALARM), `ups.alarm`, the UPS's
own thresholds (`battery.charge.low/warning`, `battery.runtime.low`,
`input.transfer.low/high`), load ≥ 80 % / 95 %, battery temperature, stale or
missing data, and unreachable NUT servers. The page refreshes every 5 seconds
from the poller's latest reading. The single-UPS dashboard moved to `/ups`
(sidebar: **UPS Dashboard**); **Dashboard** on a card opens it for that UPS.
Single-UPS installs keep the dashboard as Home.

## Web-Based Configuration

The setup wizard allows you to configure:
- Monitoring profile (`Single Monitor` or `Multi Monitor`)
- Fleet topology based on the selected profile:
  - Single: `Standalone`, `Network Server`, or `Network Client`
  - Multi: `Remote NUT Only`, `Local Targets Only`, or `Mixed Local + Remote`
- Connection method: `Manual Configuration` or `Auto-detect with nut-scanner`
- Driver selection from the supported NUT driver catalog
- Local and remote connection parameters (`host`, `port`, `username`, `password`, `ups identifier`)
- Per-target metadata:
  - `Target Display Name (UI label)`
  - `Target Timezone`
  - `Target Currency`
  - `Polling Interval`
- Validation flow with test actions before save (`Test Target`, `Test & Save Primary Target`)
- Final configuration preview and controlled restart to apply generated NUT files


## Provision a Raspberry Pi NUT server

Settings → System → **Provision NUT Server** (admins only) turns a Raspberry Pi
(Raspberry Pi OS Lite / Debian bookworm, e.g. a Pi Zero W) with a USB UPS into a
NUT network server, so you no longer hand-edit five config files.

1. **Nutify's SSH key** – Nutify creates one ed25519 key in `instance/ssh/`.
   Copy the shown command onto the Pi (`mkdir -p ~/.ssh && echo '<key>' >> ~/.ssh/authorized_keys ...`),
   or enter the Pi user's password once and Nutify installs the key itself. Passwords are never stored or logged.
2. **Target Pi** – host, SSH user, UPS name. Click *Fetch host key*, compare the
   fingerprint with `ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub` on the Pi and confirm it.
   Trusted keys go to `instance/ssh/known_hosts`; if a key later changes, provisioning stops.
   If sudo asks for a password, enter it (used for that run only, fed to `sudo -S`).
3. **Run** – Nutify installs `nut nut-client nut-server` if needed (10+ minutes on a Zero W),
   runs `nut-scanner -U`, and lets you pick the UPS if several are plugged in.
4. **Review** – every generated file is shown before anything changes: `nut.conf` (netserver),
   `ups.conf` (`pollinterval = 5`, and for APC `ignorelb` + `override.battery.charge.low/runtime.low`),
   `upsd.conf` (`LISTEN`, `MAXAGE 30`), `upsd.users` (admin, monitor and a narrow `nutify` recovery
   account with random passwords), `upsmon.conf`, a udev rule for USB reconnects and a one-minute
   watchdog cron that restarts `nut-driver@<UPS>` when data goes stale.
5. **Apply** – old files are backed up to `/etc/nut/backup-<timestamp>/`, the new ones are
   installed as `root:nut 640`, udev and NUT are restarted and `upsc <UPS>@localhost` is checked on the Pi.
6. **Verify & register** – Nutify runs `upsc <UPS>@<pi>:3493` itself. If that fails while the Pi works
   locally, allow TCP 3493 from the Nutify host to the Pi (firewall / VLAN rule). In the Multi Monitor
   profile the UPS is added as a target automatically; in Single Monitor you get the values to enter.
   The generated accounts are shown once (masked, with reveal/copy) and kept encrypted in the job history.

API: `GET /api/provision/ssh-key`, `POST /api/provision/hostkey`, `POST|GET /api/provision/jobs`,
`GET /api/provision/jobs/<id>`, `POST /api/provision/jobs/<id>/continue`.

## Tested UPS Models

Nutify aims for broad compatibility with UPS devices supported by Network UPS Tools (NUT). 

**Is your UPS model working with Nutify but not listed here?** Please help us expand this list by sharing your experience in the

[UPS Compatibility List discussion](https://github.com/DartSteven/Nutify/discussions/category/general)

Knowing which models work helps the entire community.

While Nutify should work with most NUT-compatible devices, the models listed above have specific confirmation from users.

## Documentation [Nutify Wiki](https://github.com/DartSteven/Nutify/wiki)

For detailed documentation, including:
- Complete configuration options
- Advanced features
- Troubleshooting
- Screenshots and examples
- Technical details
- ... And More ...


## 
## 🤖 AI Workflow, Project Philosophy & Governance
 

> *"Is it vibe coding, or is it augmented engineering?"*

I believe writing software today without an AI copilot isn't just slower—it fundamentally changes how we achieve high code quality and speed. However, I want to be 100% transparent about how AI is used in this repository.

### 💡 My Core Concept: AI-Augmented vs. Vibe Coding

This project utilizes AI, but **it is NOT "vibe coding"**. 

* **Vibe Coding (What I DO NOT do):** Blindly prompting an AI to write code from scratch, accepting code without understanding the underlying architecture, or shipping unverified logic.
* **AI-Augmented Engineering (My Workflow):**
  1. **Human Architecture & Core Logic:** I design the entire system, write the core functional codebase, and verify that the logic works as intended.
  2. **Automated AI Review & Refactoring:** I leverage AI agents as an instant, high-speed code reviewer to:
     - 🛡️ **Security Audit:** Spot edge cases, memory leaks, and vulnerabilities.
     - ⚡ **Performance:** Identify performance bottlenecks and optimize execution.
     - 🧹 **Code Hygiene:** Clean up dead code, leftover test functions, and draft snippets in seconds.

This approach turns **5 hours of tedious manual code review into 1 minute of automated optimization**, while maintaining strict human ownership over the architecture.

---

### 🤝 Trust & Community Support

* **To Users & Backers:** If you trust this methodology and appreciate an augmented, high-speed, high-quality development process, your support and trust mean the world to me. If not, thank you for stopping by anyway!

### 🛠️ Contribution Guidelines (For Contributors)

Contributions are very welcome! If you plan to open a Pull Request using AI tools:

1. **Respect the standard:** You are free to use AI tools (GitHub Copilot, Claude, Cursor, ChatGPT, etc.) to assist your work.
2. **Understand what you submit:** You must understand the logic, architecture, and behavior of the code you contribute.
3. **No raw AI dumps:** PRs consisting of raw, unverified AI outputs without personal review or testing will be rejected. 



Every push and pull request validates backend dependencies and Python source,
the React production build, and Compose deployment files. See
[CONTRIBUTING.md](CONTRIBUTING.md) before submitting a change and
[SECURITY.md](SECURITY.md) for private vulnerability reporting.

## License

This project is licensed under the MIT License - see [LICENSE](LICENSE).

<!-- NUTIFY_WHATS_NEW_START -->
## What's New

Read the [current release notes](https://github.com/DartSteven/Nutify/wiki/Release-Notes-0.3.0).
<!-- NUTIFY_WHATS_NEW_END -->

## Support the Project

Nutify is developed and maintained in my free time. If you find this project useful and would like to support its continued development, please consider making a donation.

Your support helps cover development costs and encourages further improvements and new features. Thank you for your generosity!

<p align="center">
  <a href="https://www.blockchain.com/btc/address/bc1qprc948hf49s88cyfhennj5yaafewr8vat9qrk9" target="_blank">
    <img alt="Donate Bitcoin" src="https://img.shields.io/badge/Donate%20Bitcoin-F7931A?style=flat&logo=bitcoin&logoColor=white" width="160">
  </a>
  &nbsp;&nbsp;
<a href="https://www.buymeacoffee.com/DartSteven" target="_blank">
  <img src="https://img.buymeacoffee.com/button-api/?text=Buy%20me%20a%20coffee&amp;&amp;slug=DartSteven&amp;button_colour=FFDD00&amp;font_colour=000000&amp;font_family=Cookie&amp;outline_colour=000000&amp;coffee_colour=ffffff" width="160"/>
</a>
  </a>
</p>

## Stargazers over time
[![Stargazers over time](https://starchart.cc/DartSteven/Nutify.svg?variant=adaptive)](https://starchart.cc/DartSteven/Nutify)
