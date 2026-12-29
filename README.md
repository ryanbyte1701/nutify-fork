<div align="center">
  <img src="pic/Nutify_Logo.png" alt="Nutify logo" width="200"/>
</div>

<p align="center">
  <a href="https://github.com/ryanbyte1701/nutify-fork/releases/latest"><img alt="Release" src="https://img.shields.io/github/v/release/ryanbyte1701/nutify-fork"></a>
  <a href="https://github.com/ryanbyte1701/nutify-fork/actions/workflows/ci.yml"><img alt="CI" src="https://github.com/ryanbyte1701/nutify-fork/actions/workflows/ci.yml/badge.svg"></a>
  <a href="https://github.com/ryanbyte1701/nutify-fork/blob/main/changelog.md"><img alt="Changelog" src="https://img.shields.io/badge/changelog-1.0.0-green"></a>
  <a href="LICENSE"><img alt="License" src="https://img.shields.io/badge/license-MIT-blue"></a>
</p>

<h1 align="center">Nutify (fork) - UPS Monitoring</h1>

Nutify is an open-source UPS monitoring and management app built on
<a href="https://networkupstools.org">Network UPS Tools (NUT)</a>: live status,
history, alerts, energy cost, reports and UPS commands in one web interface,
for a single UPS or a fleet of local and remote ones.

**`nutify-fork`** is a maintained fork of
[DartSteven/Nutify](https://github.com/DartSteven/Nutify). Version 1.0 adds a
fleet overview with alarms, a Material 3 interface, reliable Synology/NAS
deployment, a mobile layout, honest live charts, NTP drift monitoring, an
optional no-login LAN mode, stale-data auto-recovery and Raspberry Pi NUT
server provisioning, plus a full security review. Report issues for the fork
[here](https://github.com/ryanbyte1701/nutify-fork/issues).

<p align="center">
  <img src="pic/Readme/fork/overview.jpg" alt="Overview page with two UPS units, one in alarm" width="720"/>
</p>
<p align="center">
  <img src="pic/Readme/fork/overview-mobile.jpg" alt="Overview on a phone" width="200"/>
  <img src="pic/Readme/fork/settings.jpg" alt="Settings in the Material 3 skin" width="420"/>
</p>

## Features

- **Overview of every UPS** with one list of warnings and alarms: on battery,
  low battery, overload, replace battery, bypass, UPS alarms, low charge or
  runtime against the UPS's own thresholds, high load or temperature, input
  voltage out of range, stale data and unreachable NUT servers.
- **Per-UPS dashboards** for battery, power, voltage and energy, with live
  charts drawn from real history (1 min to 1 h windows).
- **Single or multi-UPS**: USB/serial UPS on the same host, remote NUT servers,
  or both. SNMP and network drivers supported.
- **Notifications** by email, Ntfy, Telegram and webhooks, with per-event
  routing and delay; scheduled reports; event history.
- **Energy and cost** with flat or time-of-use rates and period comparisons.
- **UPS commands and variables** (tests, beeper, shutdown) for administrators.
- **Synology/NAS friendly**: PUID/PGID, safe startup on ACL shares, a
  dedicated compose file for DSM's built-in NUT server.
- **Raspberry Pi helpers**: set up a Pi as a NUT server from the UI, and
  auto-recover a remote driver when its data goes stale.
- **Appearance**: Material 3 (default), Classic and Next skins, light/dark/auto
  and seven accent colors; works on phones and installs to the home screen.
- **Security**: optional login (local accounts, OIDC SSO or a trusted proxy
  header), admin/user roles, CSRF and DNS-rebinding protection, CSP.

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
The Compose files pull it by default; `NUTIFY_VERSION` in `.env` picks the
version. To build from source, add `-f docker-compose.build.yaml`.

## Supported Architectures

| Platform | Image | Devices |
| --- | --- | --- |
| amd64 / x86_64 | `ghcr.io/ryanbyte1701/nutify-fork:1.0.0` | PCs, servers, Intel/AMD Synology "+" models |
| arm64 | `ghcr.io/ryanbyte1701/nutify-fork:1.0.0` | Raspberry Pi 4/5 (64-bit OS), Apple Silicon, ARM NAS |
| armv7 (32-bit) | build locally: `NUTIFY_DOCKERFILE=Dockerfile/Dockerfile.RaspberryPi4` | Raspberry Pi 3/4 on a 32-bit OS |

The tag is multi-arch, so Docker pulls the right one. `-amd64` / `-arm64`
suffixed tags and `latest` (follows `main`) are also published.

## Quick Start (Docker)

The Compose file pulls the published image (`NUTIFY_VERSION`, default
`1.0.0`). It avoids privileged mode and the complete host
`/dev` tree; only Linux USB device nodes (major 189) and read-only udev
metadata are exposed so the setup wizard can find a USB UPS.

```bash
git clone https://github.com/ryanbyte1701/nutify-fork.git && cd nutify-fork
cp .env.example .env
sed -i "s/^SECRET_KEY=.*/SECRET_KEY=$(openssl rand -hex 32)/" .env
# edit .env: TZ, NUTIFY_CURRENCY, PUID/PGID, AUTH_ENABLED ...
docker compose up -d
```

To build the image yourself (any platform, including 32-bit armv7):

```bash
NUTIFY_DOCKERFILE=Dockerfile/Dockerfile.RaspberryPi5 \
  docker compose -f docker-compose.yaml -f docker-compose.build.yaml up -d --build
```

To update, change `NUTIFY_VERSION` (or keep `latest`) and run
`docker compose pull && docker compose up -d`.

Open `http://<host>:5050` and follow the setup wizard.

| File | Use it when |
| --- | --- |
| [`docker-compose.yaml`](docker-compose.yaml) | Standard Linux host; Nutify drives a USB UPS or talks to remote NUT servers. |
| [`docker-compose.synology.yaml`](docker-compose.synology.yaml) | Synology DSM — DSM keeps the USB UPS, Nutify connects to DSM's NUT server. |
| `docker-compose.build.yaml` (override) | Build the image from source instead of pulling it. |
| `docker-compose.hardware.yaml` (override) | A serial or non-USB device needs to be passed through. |
| `docker-compose.oidc.yaml` (override) | SSO configured from environment variables. |

### Synology DSM

DSM grabs a USB UPS for its own UPS service, so a container cannot open the
same device. The reliable setup is to let DSM keep it and run its NUT server:

1. **Control Panel → Hardware & Power → UPS**: enable UPS support, enable
   *network UPS server*, and add the NAS's own IP under *Permitted DiskStation
   Devices*.
2. Create `/volume1/docker/nutify`, copy `docker-compose.synology.yaml` there
   as `docker-compose.yaml` (the only file needed; the image is pulled), and
   add a `.env` with `SECRET_KEY`, `PUID`/`PGID`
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
| `NUTIFY_WEBPUSH_SUBJECT` | fork URL | Contact URL or `mailto:` sent to push services with browser notifications. |
| `NUTIFY_WEBPUSH_HOSTS` | *(empty)* | Extra push-service host names to accept, comma-separated (Google, Mozilla, Apple and Microsoft are built in). |
| `NTP_ENABLED` | `true` | Clock-drift monitoring. |
| `NTP_SERVERS` | `pool.ntp.org,time.cloudflare.com` | Servers to compare against (`host` or `host:port`). |
| `NTP_CHECK_INTERVAL` | `3600` | Seconds between checks. |
| `NTP_MAX_DRIFT_MS` | `2000` | Drift that turns the top-bar clock amber. |
| `NUTIFY_HTTP_PORT` / `NUTIFY_HTTPS_PORT` / `NUTIFY_NUT_PORT` | `5050` / `5443` / `3493` | Host ports. The `3493` (upsd) mapping is commented out in `docker-compose.yaml`; uncomment it for netserver mode. |
| `NUTIFY_VERSION` | `1.0.0` | Image version to pull from GHCR (`latest` follows `main`). |
| `NUTIFY_IMAGE` | GHCR image | Full image reference, overriding `NUTIFY_VERSION`. |
| `NUTIFY_DOCKERFILE` | AMD64 | Dockerfile used with `docker-compose.build.yaml`. |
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

For OIDC SSO and serial devices see the upstream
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

Nutify works with UPS models supported by NUT (see the
[NUT hardware compatibility list](https://networkupstools.org/stable-hcl.html)).
The fork's automated and browser tests run against NUT 2.8.x with simulated
UPS units; it has not yet been verified on every real model. If yours works
(or doesn't), please [open an issue](https://github.com/ryanbyte1701/nutify-fork/issues).

## Documentation

This README covers everything added or changed in the fork. For the parts that
are unchanged (wizard details, notification providers, OIDC, troubleshooting),
the upstream [Nutify Wiki](https://github.com/DartSteven/Nutify/wiki) still
applies. Release notes: [`changelog.md`](changelog.md) and
[GitHub Releases](https://github.com/ryanbyte1701/nutify-fork/releases).

## Contributing

Issues and pull requests are welcome. Every pull request runs the backend
tests, the frontend lint and production build, an npm audit gate and Compose
validation. See [CONTRIBUTING.md](CONTRIBUTING.md), and report security
problems privately as described in [SECURITY.md](SECURITY.md). AI-assisted
contributions are fine as long as you understand, test and can explain what
you submit.

## Credits

Nutify was created by [DartSteven](https://github.com/DartSteven); this fork
builds on that work and keeps it MIT licensed. If Nutify is useful to you,
consider supporting the original author:
<a href="https://www.buymeacoffee.com/DartSteven">Buy me a coffee</a>.

## License

MIT, see [LICENSE](LICENSE).
