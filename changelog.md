# Nutify Changelog

## Unreleased

<!-- Add verified release notes here before preparing a new version. -->

### Security hardening (upstream 0.4.0 review)
* **NUT passwords are no longer visible in the process list.** UPS Commands, UPS Variables and stale-data recovery passed `-p PASSWORD` to `upscmd`/`upsrw`, where `ps` (or any process sharing the PID namespace) could read it. The password now reaches the client through a pipe on standard input. Concurrent requests no longer risk hanging the web server: subprocess `input=` deadlocks under eventlet, so the pipe is filled before the client starts.
* UPS commands are limited to the ones the UPS reports (#220).
* Webhook URLs must be `http://` or `https://`; `file://` and other schemes are refused when saving and when sending.
* The `upsc` service checks no longer run through a shell.
* Deleting a UPS removes everything stored under its id: settings, rate schedule, events, readings, notification choices, NUT login. It also clears its in-memory power and communication state. SQLite reuses the id for the next UPS added, which used to inherit it all (a new UPS could start "on battery").
* `upsd.users` passwords written without quotes (`password = secret`) are read correctly.

### Dependencies and images
* Report charts are drawn with matplotlib. Plotly and Kaleido (which bundled a headless browser) are gone.
* Python libraries updated to the versions in upstream 0.4.0: Authlib 1.10, SQLAlchemy 2.1, pandas 3, numpy 2.5, eventlet 0.41, cryptography 51, Flask-Limiter 4, Flask-WTF 1.3, Flask-SocketIO 5.7, requests 2.34, pytz 2026.6, psutil 7.2, email-validator 2.4. `pip-audit` reports one advisory: Pillow CVE-2026-137940 (ImageMath, not used by Nutify, no fixed release yet).
* ECharts 6.1 (GHSA-fgmj-fm8m-jvvx), React 19.3, Font Awesome 7.3.1. `npm audit`: 0 vulnerabilities.
* Removed Font Awesome `@font-face` rules that pointed at hashed file names from an old build. After any Font Awesome update they would have left icons blank.
* Docker images use Debian 13 (trixie) and Python 3.13 on every platform (the Pi 4 image was on 3.11). The NUT source download is checked against its published SHA-256, and apt security updates are applied at build time.
* CI: Python vulnerability scan (`pip-audit`), tests on Python 3.13 and 3.14, GitHub Actions pinned to commit SHAs, and Dependabot now also watches the Docker base images.

### From upstream 0.4.0
* **Interface translations** (#209), starting with Simplified Chinese: Settings > App & Language, or follow the browser language. Untranslated text (including fork-only screens) stays in English.
* **Browser push notifications** (#213): Settings > App & Language > "Turn on for this browser", then choose which events notify for each UPS. Works in desktop browsers, on Android, and on iPhone/iPad from the Home Screen. Needs HTTPS (or localhost). Push is sent when the UPS uses all notification channels, and follows the per-event delay. Payloads are end-to-end encrypted (RFC 8291) and only Google/Mozilla/Apple/Microsoft push services are accepted (`NUTIFY_WEBPUSH_HOSTS` adds others). App icons and manifest updated for installing Nutify as an app.
* The chart export menu is readable in dark mode, and exported images have a solid background with readable axes (#190).

### Security
* **Fixed remote code execution through NUT Manager targets.** `command_path`, `ups_name` and `host` from the target API were passed straight to `subprocess.run`. `POST /api/multi-nut/targets/test` with `command_path=/usr/bin/python3` and an `ups_name` starting with `-c` ran arbitrary Python as the web user, and a saved target re-ran it on every poll. Admin-only with login on; reachable from any LAN address with `AUTH_ENABLED=false`. Only an absolute path to a real `upsc` binary is accepted now (anything else falls back to `UPSC_BIN`), and UPS names and hosts are validated (no leading `-`, no shell or option characters). A saved target that names another program now runs `upsc` instead.
* New webhooks created through the API verify TLS by default (the UI already did).

### NUT Manager
* Optional **NUT server login per target**: a user name and password for NUT servers that only accept UPS commands, variable changes or driver reloads from a named `upsd.users` account. Stored encrypted, never returned by the API, used first by UPS Commands, UPS Variables and stale-data recovery. **Test login** checks it without changing anything on the server and says whether the account can change settings or is monitor-only.

### Interface
* Six more accent colours (Cyan, Indigo, Pink, Red, Orange, Lime) and a **custom colour** picker with hex entry, in all three skins, light and dark.
* Next skin primary buttons follow the accent instead of a fixed teal gradient.
* Dropdowns no longer grow past their card (NUT config file picker); long values end with an ellipsis.
* Placeholders are lighter and regular weight, so empty fields no longer look filled in (Sign-in & SSO, Material skin). Typed values are no longer bold.
* PowerFlow cost, CO₂ and currency fields have proper padding and their units sit beside the box; settings stat cards stack on phones.
* The notification matrix fits all four channels at desktop width; channels with nothing set up show a disabled "None set up" dropdown instead of an empty one.
* Inline alerts have padding, and success/warning messages are styled.
* **Time picker fixed.** In the Material skin the page banner clipped the Real Time / Today / Date Range menu on Power, Energy, Battery and Voltage, so only a sliver showed. The banner shapes are now drawn as backgrounds and the menu opens in full.
* **Today's From/To times now work.** They were never sent with chart requests and the server ignored them; Power, Battery, Voltage and Energy now show exactly the chosen window.

### Phones
* Charts on Power, Battery, Voltage and Energy were fixed at 350-450px inside 260-300px boxes, so the time axis and lower lines were hidden under the next card. Charts now fill their box; y-axis titles are dropped on phones (the legend names each line) and chart animations are off on touch screens.
* Chart data that arrived while a chart was still being drawn is no longer dropped.
* UPS Info, UPS Commands and UPS Variables use one column on phones; values were running off the right edge of two narrow columns.
* Events show as one compact card per event on phones instead of a table that needed sideways scrolling. "No communication" events get a coloured badge, and the action buttons have labels for screen readers.
* All 11 bottom-bar tabs fit on 360-430px screens, and the time menu stays on screen.

### Overview
* New **Trends** card: one chart each for power (W), load (%) and input voltage (V), with a line per UPS in a fixed colour. Ranges 1 h / 6 h / 24 h / 7 d (remembered); the header row is the legend and shows each UPS's latest value. Gaps in data break the line instead of drawing across them. Backed by `GET /api/fleet/history?window=`.

### Energy and pricing
* **A second UPS no longer starts on UTC and EUR.** In multi-UPS mode a newly added UPS got the column defaults, so its "Today" ran from 17:00 the day before (in Arizona) and its costs were labelled in euros. New UPS settings now copy the primary UPS's timezone, currency, price per kWh and CO₂ factor. *Existing installs: check each UPS under Settings > PowerFlow / General; a UPS added earlier may still be on UTC/EUR.*
* **Totals always match the chart.** The Energy page headline numbers, the cost-trend bars, the time-of-day split and emailed reports now come from one calculation. Previously a 2-day range could show 449 Wh in the tile but bars adding up to 329 Wh, because the tile bridged data gaps of up to 20 minutes while the bars counted only minutes that had readings.
* **Time-of-use prices apply everywhere.** Emailed reports and the Multi-UPS table's 24 h cost used the flat price even when a schedule was set; both now price each interval by its local-time rate. Flat-rate UPS units go through the same code with one price, and their chart bars now show energy (kWh) as well as cost.
* Prices are labelled per kWh: schedule rows and PowerFlow show `$/kWh` / `USD/kWh` beside the box.
* Real-time mode labels what it shows: **Power Draw** (W), **Cost Rate** ($/h) and CO₂ (kg/h), instead of "Total" values without a time unit. Totals under $1 show three decimals.
* Chart tooltips no longer call watt-hours "W"; an energy figure estimated from cost is marked `≈ kWh`.
* Minutes with no readings add no energy.

### Events and reports
* Events recorded before switching from single to multi-UPS show up under their UPS again.
* **Scheduled reports honour their weekdays** and run at the chosen local time (they ran every day, and at the container's time). The schedule list shows local times and days.
* Report preview renders the report (sandboxed) instead of showing raw HTML; dates are local days, so a report no longer starts a day early west of UTC. Each card shows its own messages.
* Sending reports no longer needs an SMTP user name, accepts LAN domains (`ops@home.lan`) and reports mail errors properly (a broken import hid them).

## Version 1.0.0 (nutify-fork, Stable, 20/12/2026)

First release of the maintained fork. Upgrades in place from upstream 0.3.0.

* Compose files pull `ghcr.io/ryanbyte1701/nutify-fork:${NUTIFY_VERSION:-1.0.0}`; building from source moved to the `docker-compose.build.yaml` override. Added `NUTIFY_SQLITE_WAL`, `NUTIFY_SECURE_COOKIES` and `NUTIFY_CSP` to Compose.

### Material 3 skin (new default)
* New Material 3 Expressive skin: tonal colour roles generated from the chosen accent (light and dark), pill buttons, filled cards, navigation rail (bottom bar on phones), outlined fields, M3 switch, segmented chart-window buttons and snackbars. Classic and Next remain selectable; saved choices are kept. Needs a 2023+ browser (OKLCH and `color-mix`).

### Fleet overview (new main page)
* With several UPS configured, Home is now an overview of all of them: cards, totals, and every warning and alarm in one list (computed server-side, `/api/fleet/overview`). The per-UPS dashboard moved to `/ups`.
* Event messages that stored the whole reading dict are shown as a one-line summary.
* Renamer auto-suggestions no longer borrow a standard variable for another one (e.g. `ups.beeper.status` was filled with `ups.status`).
* SQLite now runs in WAL mode with a busy timeout (`NUTIFY_SQLITE_WAL=false` to opt out on network shares); database backups use SQLite's online backup API.

### Upstream merged
* Merged all six open upstream pull requests: #191, #197, #201 (performance: cached profile lookups, shared SQLite engine, cached formula parsing), #200 (renamer no longer maps live readings into thresholds), #203 (real event notification delivery), #208 (upsrw exit status).

### Synology / NAS / Docker
* Entrypoint no longer aborts on ACL-managed shares; unwritable folders are reported with fixes. `PUID`/`PGID` remap the runtime user. `TZ` is honoured.
* New `docker-compose.synology.yaml` (DSM keeps the USB UPS and its NUT server; Nutify connects remotely over host networking).
* Host ports configurable; HTTPS defaults to host port 5443 (DSM owns 443). Forced public DNS removed. `restart: unless-stopped`, image `HEALTHCHECK`, apt security upgrades, GHCR multi-arch workflow.
* Setup: remote-only configurations on `127.0.0.1` no longer try to start local drivers; non-default remote ports are kept in `MONITOR` lines.
* `TZ` and `NUTIFY_CURRENCY` (default USD) set the wizard's defaults and backend fallbacks.

### Interface
* Live charts plot only real data (seeded from the selected UPS's history), with separate W/% axes, a 1m/5m/15m/1h window and gaps when data stops. Synthetic back-fill and random noise were removed from all realtime charts.
* Mobile layout for both skins: bottom tab bar, two-row sticky header, compact cards; legacy page gaps removed (#214).
* Accent colours (7) and an Auto light/dark mode; native controls follow dark mode (#185).
* Multi-UPS picker: opaque, scrollable, status dots and host:port.
* Unified, grouped Settings page with search; plain names (Notifications, Power & Energy, Notification Channels, Variable Mapping …).
* Date beside the top-bar clock (#187). Missing readings show as "--"/N/A instead of 0.0 (#215). Optional command values on the Commands page (#218). PWA manifest.

### Features
* `AUTH_ENABLED=false` no-login mode for trusted LANs, limited to `AUTH_DISABLED_ALLOWED_NETWORKS`; `TRUSTED_PROXIES`; `nutify-reset-admin` command.
* NTP clock-drift monitoring with UI (Settings → NUT & Clock) and an amber top-bar warning.
* Per-target stale data auto-recovery for remote NUT servers (e.g. Raspberry Pi): after `Data stale`/`Driver not connected` persists, Nutify reconnects or runs `upscmd driver.reload-or-exit` (fallback `driver.reload`) with cooldown and hourly limit, logs every step, and exposes settings, a Test now button and the log in the NUT Manager target editor.
* Provision a Raspberry Pi as a NUT server over SSH (Settings → System → Provision NUT Server): installs NUT, detects the UPS, previews and applies tested configs (pollinterval/MAXAGE, udev rule, APC low-battery overrides, stale-data watchdog) with backups, verifies from both sides and adds the Multi-NUT target. Host keys are trust-on-first-use with explicit fingerprint confirmation; adds `paramiko`.

* Time-of-use and seasonal electricity rates per UPS (#202): rules with days, start/end time (may wrap past midnight), optional months and priority, matched on the UPS local time with the flat price as fallback. Editor with today's timeline in Settings → Power & Energy; the Energy page shows the active rate and all energy costs (summary, trend, drill-down, realtime) use it. `GET`/`PUT /api/energy/rates` (writes admin-only).
* Energy comparisons (#183): today/week/month/year vs the previous period (kWh and cost, % change against the same point of the previous period, up/down badges) and a 12 month / 30 day bar chart on the Energy page, per selected UPS, from hourly rollups with time-of-use costs. Periods without samples show "No data" instead of 0. `GET /api/energy/comparisons`.

### Upstream feature requests
* More notification types (#217): OFF/NOTOFF ("UPS output is off"), OVER/NOTOVER (also maps the old OVERLOAD token), ALARM/NOTALARM, BYPASS/NOTBYPASS and CAL/NOTCAL are forwarded by upsmon and selectable in the Event Matrix for Mail, Ntfy, Telegram and Webhook (off until you route them). Templates add the `NOTIFYFLAG` lines and a commented `OFFDURATION 30` explaining that a prolonged OFF can force a shutdown; existing `upsmon.conf` files get the missing lines on the next normalization (never duplicated, custom flags kept; OVER/ALARM only for NUT ≥ 2.8.2). FSD stays folded into SHUTDOWN so existing SHUTDOWN routes keep covering it.

* Notification delay (#205): each Event Matrix row has a Delay (seconds, default 0). The notification waits; if the matching recovery arrives first (ONBATT→ONLINE, COMMBAD/NOCOMM→COMMOK, OFF→NOTOFF, OVER→NOTOVER, ALARM→NOTALARM, BYPASS→NOTBYPASS, CAL→NOTCAL) both notifications are skipped and logged as "suppressed (recovered within Ns)". Events are still recorded immediately. Works for upsmon NOTIFYCMD events and web-side events alike: pending notifications live in `ups_notification_pending`, a background loop in the web process sends due ones and picks up rows whose NOTIFYCMD process died. New column `ups_opt_notification.delay_seconds` is added automatically at startup.

* Battery information you set (#184, #215): admins can set battery type, install date and manufacture date per UPS from the Battery page (pen button on Battery Status). Your values are marked "set by you" and replace NUT's often wrong `battery.type`/`battery.date`/`battery.mfr.date`; empty fields fall back to the UPS. Battery age (years/months) is shown from the install date. The Battery Status rows no longer run together (label/value aligned rows). Stored in `ups_battery_overrides` (created automatically).

* Longer names and descriptions, NMC serial (#188): target names and UPS descriptions may be up to 255 characters; descriptions written to `ups.conf` are made config-safe (no line breaks, double quotes or backslashes that could break out of `desc = "..."`). The top bar and text notifications prefer `ups.serial` over `device.serial`, which APC Network Management Cards fill with the card's own serial.

* More UPS data (#219, #186): the UPS Information page has a "Status Details" card showing, when the UPS publishes them, charger status/type, self-test result/date/schedule, shutdown/restart/reboot countdowns (hidden while -1), beeper state, input sensitivity, last transfer reason and outlet group status (`outlet.N.status`/`outlet.N.desc`).

* Command arguments and variable choices (#218): delay commands (`load.off.delay`, `load.on.delay`, `shutdown.return`, `shutdown.stayoff`, `shutdown.reboot.graceful`) get a seconds field with the NUT default as hint; UPS variables of type ENUM are edited with a list of the allowed values and RANGE variables with a bounded number field. `/api/upsrw/list` now returns `options` and `ranges` and uses the SELECTED option as the value of ENUM variables (upsrw prints no `Value:` line for them).

### Fixes
* Timestamps converted from UTC instead of attaching the display zone (bogus offsets such as -05:51).
* History and UPS commands/variables now target the selected UPS in multi-UPS mode.
* One webhook per event; NOTIFYCMD kept current (#222). Multi-monitor event routing (#192). No false LOWBATT from missing thresholds or stale mappings (#198). Glitched realpower samples rejected (#221). Battery test monitoring (#216). kWh price precision (#182).

### Security
* Werkzeug interactive debugger no longer enabled on every install.
* UPS commands require the `command` permission; NUT admin password no longer logged (#220).
* Cross-site request (Origin) check on state-changing requests; Content-Security-Policy; Secure-cookie flag follows HTTPS.
* `/api/data/all` public only with `PUBLIC_STATUS_API=true`.
* 77 automated tests (was 16).


## Version 0.3.0 (Public Testing, 23/08/2026)

### NUT, targets, and hardware

* Fixed Wizard validation accepting the transient NUT `WAIT` state as success. Single, Multi, local, remote, and mixed final tests now wait for a ready `ups.status`; nominal-power prompts use structured live data and no longer report `ups.realpower.nominal` as missing before driver initialization completes.
* Updated Network UPS Tools to `2.8.5`, including the upstream Arduino HID mappings used by devices such as the UGREEN US3000.
* Added Raspberry Pi 3 support through a dedicated `linux/arm/v7` image tag for 32-bit operating systems. Pi 3 and Pi 4 ARMv7 images share the same compatible build. ([#147](https://github.com/DartSteven/Nutify/issues/147))
* Added complete SNMPv3 setup support, including security level, username, authentication protocol/password, and privacy protocol/password. Network drivers require an explicit UPS hostname or IP address in `port`; the wizard separates the UPS endpoint from the local NUT server, rejects `auto` for SNMP, and blocks invalid preview, test, and save requests. Docker always activates Linux NUT paths while direct macOS development keeps Homebrew paths. ([#157](https://github.com/DartSteven/Nutify/issues/157))
* Fixed target editing when nominal power is unset and moved Test/Save feedback into the target editor. ([#151](https://github.com/DartSteven/Nutify/issues/151))
* Polling interval and metadata changes no longer require a new connection test unless connection identity changed. ([#152](https://github.com/DartSteven/Nutify/issues/152))

### Events and notifications

* Fixed notification settings routes so explicit `target_id` selection is honored consistently by retrieval, single-event updates, batch updates, and email-config lookups. Single-profile dispatch continues to use canonical global scope. ([#166](https://github.com/DartSteven/Nutify/pull/166))
* Added target-scoped script actions for UPS events and battery thresholds. Conditions are evaluated after every successful poll, execute once while active, rearm after recovery, run outside the polling thread, use a bounded timeout, and do not inherit application secrets. ([#137](https://github.com/DartSteven/Nutify/issues/137))
* Fixed single-profile notification dispatch so Event Matrix routes work without switching to Multi Monitor.
* Made `ups_opt_notification` the only Event Matrix routing source. Webhook provider records now contain transport settings only, preventing duplicate/conflicting webhook configuration. ([#136](https://github.com/DartSteven/Nutify/issues/136))
* Fixed saved webhook tests and real event dispatch with encrypted Bearer tokens while keeping API responses masked. ([#154](https://github.com/DartSteven/Nutify/issues/154), [#162](https://github.com/DartSteven/Nutify/issues/162))
* Added auth-less SMTP relay support. Blank username/password now emit `auth off`; sender address is independent from username; incomplete credential pairs fail closed. No-auth configs remain visible in provider, Event Matrix, and report selectors. ([#141](https://github.com/DartSteven/Nutify/issues/141), [#164](https://github.com/DartSteven/Nutify/issues/164))
* Fixed missing target-aware mail routing rows, stable event subjects, UTF-8 multipart MIME output, and duplicate `MIME-Version` headers. ([#132](https://github.com/DartSteven/Nutify/issues/132))
* Added one canonical notification card shared by Mail, Ntfy, Telegram, and Webhook. Target metrics and separate Input/Output values now render consistently in text and graphic modes. ([#129](https://github.com/DartSteven/Nutify/issues/129))
* Fixed event callback argument-order handling and added live-state validation for direct NUT power callbacks.
* Added per-target communication-failure debounce and duplicate-event suppression. A transient query failure no longer creates false `COMMBAD`, `COMMOK`, `ONBATT`, or `LOWBATT` events, and low-charge fallback applies only while NUT explicitly reports battery operation. ([#158](https://github.com/DartSteven/Nutify/issues/158), [#159](https://github.com/DartSteven/Nutify/issues/159))

### Interface and appearance

* Added an appearance controller with independent interface skin (`Classic` or opt-in `Next`) and color mode (`Light` or `Dark`). Classic remains the default, Next styles remain isolated, hero surfaces use dedicated Light/Dark contrast tokens, and login controls retain correct contrast on the light login surface.
* Kept the first-run Wizard permanently on its original Classic Light surface. Saved dashboard skin/theme preferences are temporarily isolated during setup and restored when leaving it, preventing dark cards, labels, and inputs from leaking into the Wizard.

### Authentication and deployment

* Added secure generic OpenID Connect SSO using Authorization Code flow with PKCE S256, state, nonce, exact issuer validation, matching ID-token/UserInfo subjects, explicit group authorization, and immutable `issuer + subject` identity binding. Username/email collisions fail closed; OIDC-only accounts cannot gain local passwords or local role overrides; local administrator login remains available. ([#167](https://github.com/DartSteven/Nutify/pull/167))
* Added **System -> Authentication**, where administrators can configure database-managed OIDC, validate discovery/JWKS, test the complete browser flow, and enable SSO without editing `.env`. Secrets are encrypted and masked; activation is blocked until verification succeeds.
* Added a dual-method login chooser, emergency `/auth/login?local=1` access, masked read-only environment mode, and optional provider-advertised Dynamic Client Registration without persisting its one-time access token.
* Added fully documented Compose profiles: a simple secure default with local login and guided SSO, plus a separate fail-closed `docker-compose.oidc.yaml` override for environment-managed OIDC deployments.
* Preserved Raspberry Pi 3/4 ARMv7 builds by adding the `libffi` build/runtime dependencies required by the OIDC cryptography stack. A complete ARMv7 Docker image build and runtime smoke test passed.
* Restored USB HID discovery and driver access in the secure base Compose profile without restoring privileged mode or the complete host `/dev` tree. Access is limited to Linux USB character devices (major 189), udev metadata is read-only, runtime USB groups are detected dynamically, and host device ownership/modes are never changed. The hardware override remains only for stable serial or non-USB paths.
* Added a verified release pipeline with backend, frontend lint/build, and Compose checks; immutable version tags; atomic `main` + tag publication; GitHub Releases; deployment bundles; SHA-256 checksums; Docker image manifests; resumable interrupted releases; and CI for every push and pull request. Public Testing and Release Candidate builds are published as GitHub pre-releases; Stable builds become the latest release.
* Updated vulnerable frontend transitive dependencies and added a high/critical npm audit release gate. User-controlled target names and locations are HTML-escaped before ECharts globe/map tooltip rendering.
* Added rate-limited admin password recovery using the runtime `SECRET_KEY`; recovery remains restricted to administrator accounts. ([#135](https://github.com/DartSteven/Nutify/issues/135))
* Replaced the default privileged Compose configuration with a least-privilege profile: no complete host `/dev`, `SYS_ADMIN`, `SYS_RAWIO`, or `MKNOD`. USB HID access is constrained to Linux USB major 189; direct serial hardware is available through the explicit `docker-compose.hardware.yaml` override, independently from Single/Multi monitoring profile selection. ([#156](https://github.com/DartSteven/Nutify/issues/156))
* Required `SECRET_KEY` through an ignored `.env`, removed secret fragments from startup logging, and excluded runtime databases, logs, and generated configuration from Docker build context.
* Renamed the user-facing Werkzeug logging option to `HTTP Access Logs`. ([#149](https://github.com/DartSteven/Nutify/issues/149))

### Reports, charts, and performance

* Fixed runaway browser CPU and memory usage caused by a single-profile topbar render loop. Realtime charts keep smooth 24 FPS scrolling while avoiding nested redraws, limiting canvas resolution, matching data refresh to the polling interval, and pausing continuous rendering in hidden tabs.
* Added rolling `Last 7 Days`, `Last 30 Days`, and `Last 12 Months` presets to dashboard charts, manual reports, and scheduled reports. Multi-day axes and CSV exports retain date and time. ([#133](https://github.com/DartSteven/Nutify/issues/133))
* Fixed long-range Energy performance by using materialized rollups and refreshing current hour/day/month/year parents whenever a minute is stored. ([#150](https://github.com/DartSteven/Nutify/issues/150), [#159](https://github.com/DartSteven/Nutify/issues/159))
* Added dynamic discovery and historical graphing for arbitrary `outlet*.realpower` NUT variables. ([#145](https://github.com/DartSteven/Nutify/issues/145))
* Fixed chart legends, labels, axes, and titles in light mode with shared live theme colors. ([#134](https://github.com/DartSteven/Nutify/issues/134))
* Added authenticated HTTP snapshot fallback for topbar telemetry when Socket.IO is unavailable through a reverse proxy. Additional exact origins can be configured with `SOCKETIO_ALLOWED_ORIGINS`; wildcards are rejected. ([#129](https://github.com/DartSteven/Nutify/issues/129))

## Version 0.2.2 (29/04/2026)

* Updated NUT to 2.8.5.
* Fixed Ntfy notifications, SMTP blank credentials, webhooks, mail notification settings, and light-mode chart text.
* Added event script execution, administrator password recovery, and report date presets.

## Version 0.2.0 (2026 - Internal Testing)

* **Frontend Migration To React SPA**
* **Setup Wizard Profile And Topology Flow**
* **Multi-UPS Runtime Integration**
* **Unified Multi-Target Data Storage**
* **Settings Information Architecture Split**
* **Operations Runtime Formulas (New)**
* **Canonical Variable Remapper Improvements**
* **Reports And Notifications Scope Enhancements**
* **Runtime And Service Hardening**
* **Container And Build Pipeline Updates**


## Version 0.1.7 (07/07/2025)

* **User Authentication System**: Implemented multi-user login functionality:
  * Added administrator and user roles
  * Administrator: Full access to all features and configurations
  * User: Configurable permissions for individual pages and options tabs
  * Admin can selectively grant users access to specific dashboard pages (energy, power, commands, etc.)
  * Admin can selectively grant users access to specific options tabs (email, webhooks, advanced, database, etc.)
  * Secure password handling and session management with automatic timeout

* **Enhanced Setup Wizard**: Improved initial configuration experience:
  * Fixed button alignment in Admin Setup step (Next button now properly aligned to right)
  * Corrected button visibility in Review step (Next button no longer appears after Test Connection)
  * Improved user interface consistency across all setup steps
  * Enhanced wizard navigation and visual feedback

* **Authentication System Improvements**:
  * Removed unnecessary "Back to Dashboard" link from login page for better UX
  * Streamlined login interface for cleaner user experience
  * Enhanced password security with proper encryption and validation
  * Added secure session management with automatic timeout

* **Database Schema Enhancements**:
  * Added new user authentication table for login management
  * Implemented secure password storage with hashing
  * Added user role and permission tracking
  * Enhanced data validation and error handling

* **System Stability Improvements**:
  * Moved to NUT 2.8.3 for improved hardware compatibility and stability
  * Rebuilt core architecture for enhanced performance and reliability
  * Added comprehensive admin and user account management system
  * Fixed configuration editor expansion/collapse state persistence across page navigation
  * Improved error handling for incorrect password scenarios with automatic table cleanup

* **Reporting System Enhancements**:
  * Fixed time and battery report generation issues
  * Added new pandas-based data processing for improved report accuracy
  * Enhanced report formatting and data visualization
  * Improved report scheduling and delivery mechanisms

* **Bug Fixes and UI Improvements**:
  * Fixed config editor state management in Advanced settings
  * Resolved navigation issues when switching between configuration tabs
  * Improved JavaScript module loading and error handling
  * Enhanced responsive design across all interface components
  * Fixed various CSS and layout inconsistencies

* **Security Enhancements**:
  * Added user authentication requirement for accessing configuration areas
  * Implemented secure password hashing and storage
  * Added session management with automatic timeout
  * Enhanced input validation and sanitization

## Version 0.1.6 (15/04/2025)

* **Setup Wizard**: Added comprehensive setup wizard:
  * Step-by-step configuration for new installations
  * Automatic NUT configuration without manually editing docker-compose
  * Guided UPS setup with driver selection assistance
  * Intelligent detection of existing UPS devices

* **System Resource Monitoring**: Added real-time system monitoring:
  * CPU usage widget in dashboard header
  * RAM usage widget in dashboard header
  * Dynamic updates via WebSocket

* **Discord Integration**: Enhanced webhook system with Discord support:
  * Native Discord message formatting
  * Customizable bot name and avatar
  * Rich message content with UPS status information

* **Data Export**: Added JSON export functionality:
  * Download complete UPS data in JSON format
  * Accessible from options page
  * Includes all UPS variables and measurements
  * Useful for diagnostics and data analysis

* **Connection Management**: Improved UPS connection reliability:
  * Added connection checker with automatic polling recovery
  * Better handling of intermittent connection issues
  * Intelligent reconnection attempts with backoff strategy
  * Enhanced error reporting for connection failures

* **Configuration Improvements**:
  * Added Initial Setup Variables card in Advanced options
  * Fixed Amazon SES email provider configuration
  * Simplified Docker Compose with mandatory SECRET_KEY for encryption
  * Improved configuration validation and error handling

* **Enhanced UPS Driver Support**:
  * Added support for usbhid-ups
  * Added support for nutdrv_qx
  * Added support for blazer_usb
  * Added support for blazer_ser
  * Added support for snmp-ups
  * Added support for richcomm_usb
  * Added support for tripplite_usb
  * Added support for riello_usb
  * Added support for apcsmart
  * Added support for mge-shut
  * Added support for genericups
  * Added support for iebert
  * Added support for victronups
  * Added support for powercom
  * Added support for clone
  * Added support for upscode2
  * Added support for bestups
  * Added support for belkin
  * Added support for dummy-ups


## Version 0.1.5 (08/04/2025)
  * Fix Mail Provider in Custom mode and Mailgun (Also Fix TLS/STARTTLS)
  * Fix Webhook

## Version 0.1.4 (03/04/2025)
* **Modular Codebase Architecture**: Restructured the entire application into specialized Python modules:
  * Improved code organization with dedicated modules for each feature
  * Enhanced maintainability with clear separation of concerns
  * Simplified future development with standardized module interfaces
  * Optimized import structure to avoid circular dependencies
* **Documentation Updates**:
  * Corrected SNMP UPS configuration guidance to use UPS_PORT instead of UPS_HOST for specifying IP address
  * Special thanks to user @seanpdiaz for identifying this important clarification
* **Pure ORM Implementation**: Complete migration to ORM-based database operations:
  * Replaced all direct SQL queries with SQLAlchemy ORM models
  * Enhanced database integrity with relationship constraints
  * Improved type safety and query performance
  * Added centralized model registry for global access
* **Additional Notification Channels**:
  * **Ntfy Integration**: Added support for Ntfy push notifications:
    * Configurable notification delivery for critical events
    * Support for multiple notification topics
    * Customizable notification priorities and tags
  * **Webhook Support**: Added comprehensive webhook integration:
    * Flexible HTTP callback system for third-party integrations
    * Customizable payload templates for different event types
    * Support for authentication headers and various HTTP methods
    * Detailed delivery status tracking and error handling
  * **Enhanced Email System**: Improved email notification capabilities:
    * Support for multiple email accounts for notification delivery
    * Streamlined email provider configuration with pre-configured settings
    * More flexible recipient management
    * Improved email template customization
* **Advanced Configuration Section**: New dedicated area for advanced settings:
  * NUT configuration management through the web interface
  * Custom polling interval configuration
  * Fine-grained logging controls
  * System diagnostics and troubleshooting tools
* **Modular JavaScript Architecture**: Reorganized frontend code for better maintainability:
  * Split monolithic JavaScript files into specialized modules
  * Created utility libraries for common functions
  * Improved code reuse and organization
  * Enhanced frontend performance with optimized code loading
* **Enhanced Options Interface**:
  * Modular settings sections with improved organization
  * Specialized configuration panels for each feature area
  * Improved validation and error handling
  * Real-time feedback for configuration changes
* **UX/UI Improvements**:
  * Modernized user interface components
  * Enhanced responsive design across all pages
  * Improved accessibility and usability
  * Better visual feedback for user actions
  * Added official Nutify logo and favicon for brand identity
* **Backend Optimizations**:
  * Improved caching strategy for better performance
  * Enhanced error handling and recovery
  * More detailed logging for troubleshooting
  * Optimized database queries for faster response times
* **Improved Event Handling System**:
  * Eliminated direct upsmon.conf queries in favor of native Python integration
  * Streamlined event processing for improved stability and responsiveness
  * Reduced system resource usage with more efficient event tracking
  * Enhanced event detection and notification delivery
* **Real-time Data Optimization**:
  * Implemented WebSocket-based caching for real-time data delivery
  * Significantly reduced CPU and RAM usage by eliminating repetitive upsc calls
  * Improved data refresh rates and consistency across the interface
  * Enhanced user experience with more responsive real-time updates

## Version 0.1.3 (25/03/2025)

* **Enhanced CLIENT Mode Reliability**: Implemented a robust multi-layered detection system for CLIENT mode:
  * Added triple-check system for mode detection (environment variable, flag file, nut.conf)
  * Implemented intelligent driver management to skip local drivers in CLIENT mode
  * Fixed issue with driver startup in CLIENT mode causing permission errors
  * Added detailed debug information for mode detection
* **Improved Service Monitoring**: Enhanced service monitoring in CLIENT mode:
  * Added smart host detection for UPS communication checks
  * Enhanced error recovery for remote UPS connections
  * Implemented graceful handling of driver failures in CLIENT mode
* **Updated Documentation**: Added comprehensive CLIENT mode information to documentation
* **Improved CLIENT Mode Functionality**: Enhanced detection of CLIENT/SERVER mode:
  * Added robust fallback mechanisms for mode detection
  * Fixed issue with driver startup in CLIENT mode
  * Improved error handling when connecting to remote UPS servers
  * Added detailed debug logging for troubleshooting mode configuration
* **Documentation Updates**: Added clearer CLIENT mode setup instructions
* **Error Handling**: Added more comprehensive error messages for improved troubleshooting
* **Operational Modes**: Added operational mode selection with new NUT_TYPE variable:
  * SERVER mode (default): Run full NUT server with local UPS drivers
  * CLIENT mode: Connect to remote NUT server, no local drivers
* **Dynamic Configuration**: Implemented automatic configuration based on selected mode:
  * Dynamic nut.conf generation with appropriate MODE setting
  * Automatic driver management based on operational mode
  * Smart detection and handling of remote UPS connections
* **Flag File Mechanism**: Added flag file mechanism to indicate client mode to all scripts
* **Documentation**: Enhanced documentation with detailed explanations of both modes
* **User Experience**: Improved user experience with clearer configuration options
* **Extended UPS Driver Support**: Added explicit support for nutdrv_qx driver for Megatec/Q1 protocol UPS devices.
* **Improved UPS Compatibility**: Enhanced compatibility with a wider range of UPS models through additional driver options.
* **Updated Documentation**: Added comprehensive documentation on supported UPS drivers and their use cases.
* **Driver Selection Guide**: Added guidance on selecting the appropriate driver for different UPS models.

## Version 0.1.2 (08/03/2025)

* **International Time Format Support**: Added robust time parsing to support various international time formats including AM/PM notation.
* **Enhanced Startup Summary**: Added a clear service summary at container startup showing configuration status, UPS service status, and web interface access URL.
* **Improved Default Values**: Added sensible default values for all configuration parameters in docker-compose.yaml with clear documentation.
* **Simplified UPS Authentication**: UPSCMD_USER and UPSCMD_PASSWORD now automatically use UPS_USER and UPS_PASSWORD values if not specified.
* **Required Parameters Highlighting**: Clearly marked required parameters like ENCRYPTION_KEY in the configuration.
* **Improved Documentation**: Enhanced comments in docker-compose.yaml for better user experience.


## Version 0.1.1 (08/03/2025)

* **Automatic Database Management**: Added automatic check and fix for SQLite database permissions to prevent read-only database errors.
* **Improved Error Handling**: Enhanced templates to handle missing data correctly with existence checks for all fields.
* **UPS Compatibility**: Improved support for UPS devices that don't provide all standard data fields.
* **Security Enhancements**: Modified Dockerfile to add the nut user to necessary groups (plugdev, dialout, input, usb) for proper device access.
* **Fallback Mechanism**: Added dummy UPS configuration for testing or when no physical UPS is detected.
* **Remote Monitoring**: Added netclient support for remote UPS monitoring.
* **SSL Support**: Added automatic SSL certificate generation and management for secure HTTPS connections.
* **Improved Logging**: Enabled startup and debug logging by default for better troubleshooting.
* **Build Fixes**: Fixed Dockerfile to properly create SSL directory instead of copying from non-existent source.
* **Dummy UPS Control**: Fixed dummy UPS fallback to only activate when explicitly enabled.
* **Robust SSL Implementation**: Added gunicorn with eventlet worker for production-grade SSL support.

## Version 0.1.0 (07/03/2025)

* Added automatic check and fix for SQLite database permissions
* Improved templates to handle missing data correctly
* Added existence checks for all fields in templates (battery.html, power.html, energy.html, header.html)
* Fixed "sqlite3.OperationalError: attempt to write a readonly database" error
* Enhanced error handling for UPS devices that don't provide all standard data
* Modified Dockerfile to add nut user to necessary groups (plugdev, dialout, input, usb)
* Added dummy UPS configuration file for fallback when no physical UPS is detected
* Enabled startup and debug logging by default
* Added netclient for remote UPS monitoring
* Simplified UPS verification method

## Version 0.0.1 (05/03/2025)

* First version of Nutify 
