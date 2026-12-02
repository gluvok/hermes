# Hermes Architecture

Hermes runs on a Raspberry Pi 5 at a weighbridge. It reads the scale over UART, captures ANPR and overview camera frames, asks the local Argus service for plate readings, and uploads one entry per weighment to the Janus cloud. A Flask console on port 8080 and an nmcli-based hotspot with a captive portal handle diagnostics and Wi-Fi setup.

This document describes what the code does today. For module-level detail see [CODEBASE_REFERENCE.md](CODEBASE_REFERENCE.md).

---

## 1. Data flow

```mermaid
graph TD
    Scale[Scale indicator, UART] --> UART[ScaleUARTReader]
    UART -->|weight| Stab[ScaleStabilityMachine]
    Stab -->|start / stable / reset| Sess[WeighbridgeSessionManager]
    Sess -->|every 1 s| Cams[Cameras: HTTP snapshot or RTSP]
    Cams -->|JPEG / lossless PNG| Argus[Argus /recognize]
    Argus -->|plate or status| Sess
    Sess -->|package| Upload[CloudUpload thread]
    Upload -->|POST /api/entries/automatic| Cloud[Janus cloud]
    Watchdog[WiFiWatchdog] -->|online / offline| Stab
    Watchdog -->|offline| Hotspot[Hotspot + captive portal]
    Web[Flask console :8080] --- Sess
```

One weighment, in order:

1. The scale reports a weight at or above `min_weight`. The stability machine starts a session. Nothing is sent to Argus yet.
2. Halfway through the stability window (`stability_duration / 2`), a background thread grabs every camera (ANPR and auxiliary) and compresses each frame in RAM.
3. When the weight has stayed within `stability_tolerance` for `stability_duration` (default 10 s, ±2 kg), the stable weight is locked and a 5 s post-stability timer starts. The ANPR loop starts with it: at 0 s, 1 s, ... 5 s every ANPR camera is grabbed and each frame is queued for Argus on a 2-worker pool.
4. After 5 s the session is finalized without waiting on slow Argus calls: requests still queued are cancelled. The plate is the most frequent reading across all samples, or `NO_PLATE_DETECTED`.
5. If Hermes is online, a `CloudUpload_<session_id>` thread posts the package to the cloud. The state machine then ignores the scale until the weight falls below `min_weight` (one upload per truck).

`main.loop()` and the UART thread both call `check_session_progress()`. The phase change inside it is lock-protected, so only one caller receives the package.

### The queue is opt-in: offline weighing and replay of failed uploads

- By default, while the watchdog reports offline, the state machine ignores scale input and aborts any active session. A failed upload is dropped and counted, the `OutboxDrain` thread is not started, and rows left in the outbox by an earlier run stay there until the flag is on again. Meant for factories with more than one center, where an entry must never arrive late.
- With `HERMES_OFFLINE_QUEUE=1` (read at startup; unset or `0` is off) it does neither: weights are processed offline, the session carries on, and the LED stays red until it ends (idle is yellow while offline).
- If the package completes while offline, it is queued in the outbox and a `WEIGHMENT_QUEUED` event is logged; the drain delivers it once Wi-Fi is back.
- With the flag on, if the upload fails in a way the cloud may accept later (network error, timeout, 5xx, 408, 429, 401/403, 404, after the in-call retries), `src/core/outbox.py` stores plate, weight, up to 3 JPEGs, `created_at`, `attempts` and the `Idempotency-Key` in SQLite (`upload_outbox`, `upload_outbox_images` in `data/hermes.db`). The key is minted once per weighment, before the first attempt.
- The `OutboxDrain` thread (started and supervised by `main.py`) replays rows oldest first, one at a time, every 30 s and as soon as the watchdog reports Wi-Fi back. It stops the pass at the first failure and deletes a row on 200 or 201. janus dedupes on (center, key), so a replay is safe. The LED is cyan while rows wait. A cycle is skipped while the watchdog reports offline (the POST would only burn a timeout).
- A 4xx the entry itself caused (a `400` that survives the plate and storage fallbacks, `413`, `422`, ...) is logged, dropped and counted. `401`, `403`, `404` (wrong `BASE_URL` or a route not deployed yet), `408` and `429` never delete a row: it stays and is retried. A full outbox (500 rows) refuses the new weighment with a critical log, an `OUTBOX_FULL` event and a count.

`cloud.unsent_weighments` in `GET /api/status` counts weighments lost for good (a dropped 4xx, a full or unwritable outbox, or any failed upload while the queue is off). It is in memory and resets on restart. `cloud.outbox_pending` is the queue size (it survives restarts) and `cloud.auth_failing` is true after 3 consecutive 401/403 replies, until the next accepted upload.

### Cloud upload

`POST {BASE_URL}/api/entries/automatic` with headers `x-api-key: <device_key>` and `Idempotency-Key: <UUIDv7>` (one per weighment, reused by every retry and fallback), timeout 20 s per attempt, redirects not followed. `BASE_URL` must be `https` (plain `http` only for 127.0.0.1, ::1 or localhost); anything else stops Hermes at import with a `ValueError`. Multipart fields: `vehicle_number` (left out when no plate was read, so janus stores null), `weight`, and up to 3 `images` file parts (`truck_<label>.jpg`, sorted so ANPR cameras come first); a photo over 1 MB is dropped, since janus rejects it. Janus uploads the files to storage and stores their URLs. The center comes from the key; no `center_id` is sent. `408`, `429`, `500`, `502`, `503`, `504`, connection errors and timeouts are retried 3 times (0 s, 4 s, 8 s, or the server's `Retry-After` on `429`/`503`, capped at 60 s). A `400` naming the vehicle registration is re-posted once without `vehicle_number`; a `400` with "storage" in the body is re-posted once without images. HTTP 200 (replay) or 201 is success. Other statuses are recorded as `CLOUD_AUTH_FAILED` (401), `CLOUD_AUTH_FORBIDDEN` (403), `CLOUD_VALIDATION_ERROR` (400), `CLOUD_RATE_LIMITED` (429) or `CLOUD_UPLOAD_ERROR`. On success the LED pulses blue for 10 s.

### Images

HTTP snapshots are used as received. RTSP frames are saved as lossless PNG (`compress_level=1`), so Argus and the upload crop see the decoded pixels; Argus receives them as `frame.png`. Before upload, every photo is cut to a 16:9 region and JPEG-encoded once at quality 85, without scaling (`src/services/image_compressor.py`). The cloud client sends the bytes as is; it does not compress again, and drops any photo over 1 MB.

ANPR crop: when an Argus reply carries `results[0].vehicle_box` (`[x1, y1, x2, y2]` in pixels of the frame that was sent), the session keeps the last 5 such frames per ANPR camera. When the session completes it takes the latest frame whose plate matches the winning plate (else the latest with a box) and cuts a 16:9 region around the box: the smallest 16k × 9k region that holds the box plus `anpr_crop_padding` px on every side, centred on the box and kept inside the frame where it fits. Where it does not fit, the region extends past the frame and that area is black, so the vehicle is never cut. EXIF orientation is not applied, because the box is in raw pixels. That crop becomes the camera's `anpr_N` snapshot. If there is no usable box (none sent, malformed, or empty after clamping to the frame), the largest centred 16:9 region of the frame is uploaded, as for fleet snapshots.

### ANPR statuses

Each Argus call yields a plate or a status code: `SUCCESS`, `NO_PLATE_DETECTED`, `EMPTY_IMAGE`, `ANPR_BAD_RESPONSE` (HTTP 200 with a non-JSON body), `ANPR_HTTP_<code>`, `ANPR_TIMEOUT`, `ANPR_CONNECTION_ERROR`, `ANPR_REQUEST_ERROR`, `ANPR_WORKER_ERROR`. The session counts every status. The count is in the package as `anpr_status_counts` and is logged as an `ANPR` system event ("Session X statuses: {...}"), so an Argus outage is visible as many non-`SUCCESS` counts and not only as a missing plate.

---

## 2. Threads and supervision

| Thread | Started by | Job |
| :--- | :--- | :--- |
| main | `main.py` | `loop()` every 1 s: supervise, then `check_session_progress()` |
| `ScaleUART` | `ScaleUARTReader.start()` | Read serial, parse weights, drive the stability machine. Reopens the port every 5 s after a loss. |
| `FallbackWebServer` | `start_web_server()` | Flask console, `:8080` |
| `WiFiWatchdog` | `start_wifi_watchdog()` | Connectivity checks every 1 s |
| `ANPRLoop_<id>` | weight stabilized | Capture ANPR frames at 0 s, 1 s, ... 5 s, queue them on the Argus worker pool (2 workers) |
| `FleetCapture_<id>` | mid-stability or stable | Capture all cameras and compress |
| `CloudUpload_<id>` | session finalized | Upload one entry |
| `CaptiveHTTP`, `CaptiveDNS` | hotspot start | Captive portal, only while the hotspot is up |

`main.loop()` restarts the UART reader and the watchdog if their threads died. The web server and portal threads are not supervised.

The watchdog is the only code that probes the network (TCP to the Janus cloud host first, then 1.1.1.1:53 and 8.8.8.8:53, 1.5 s each). After 5 consecutive failed checks (about 5 s if the link refuses connections, up to about 30 s if it silently drops packets) it calls `notify_network_status(False)`, which updates the stability machine first and the LED second, so an LED fault cannot stop the weighment from going offline. The UART thread reuses that verdict and never probes. The stability machine assumes online until the watchdog says otherwise.

Locks: `ConfigManager`/`RuntimeConfig` (`RLock`), the UART line buffer, the session manager, telemetry (`_events_lock`, `_live_lock`), the Wi-Fi vault, nmcli (`nmcli_lock`, serializes all nmcli calls), `ScaleStabilityMachine` (`RLock`), `ScaleUARTReader._lifecycle_lock` (`RLock`), `_argus_probe_lock` (`Lock`).

---

## 3. Console security

- **Credentials**: `SUPERADMIN_PASS` alone; there is no user name.
- **No login, no session**: protected routes check the credentials on every request, sent in an `X-Admin-Secret` header (URL-encoded, so non-ASCII secrets work; HTTP Basic is not accepted). The console keeps them in `sessionStorage` for the tab. The console is plain HTTP, so the password crosses the LAN on each protected request.
- **Attempt limit**: 5 wrong credentials per client IP per 60 s, then HTTP 429 (even for the right password). Requests without credentials do not count. The captive portal `/connect` shares the same limiter.
- **Anonymous `GET /api/status`** returns health only: scale state and weight, Argus online, cloud `unsent_weighments`, `outbox_pending` and `auth_failing`, Wi-Fi `connected` and `hotspot_active`. With valid credentials it adds SSID, config values, latest weighment, error counts and the event log.
- **Headers** on every response: `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, and a Content-Security-Policy that allows only same-origin resources plus inline scripts and styles.
- **No CORS**: no CORS headers are sent.
- **Input**: `serial_port` must match `/dev/ttyAMA*`, `ttyS*`, `ttyUSB*`, `ttyACM*`, `serial0/1` or `serial/by-id/*`. Baud rate must be in a fixed list. `min_weight` must be 1 to 100000 kg. Camera URLs must be http, https or rtsp. The dashboard HTML-escapes server-supplied values it renders.
- **Logs** mask `user:pass@` in camera URLs.

---

## 4. Wi-Fi, hotspot and captive portal

Package `src/devices/wifi/` drives NetworkManager through `nmcli` (via `sudo -n` when not root).

- When the watchdog sees 5 failed checks, it starts the emergency hotspot: SSID `hermes`, connection `hermes-hotspot`, gateway `10.42.0.1`, WPA2 passphrase from `HERMES_HOTSPOT_PASS`. If that variable is shorter than 8 characters, the hotspot refuses to start. When connectivity returns, the watchdog stops the hotspot.
- The portal serves a Wi-Fi setup page on port 80 (falls back to 8088 with iptables redirects), a DNS responder that answers every query with the gateway IP (binds UDP 53, else 5354; iptables also redirects interface port 53 to 5354), DHCP option 114 and `/.well-known/captive-portal` (RFC 8908), and maps `hermes.local` and `hermes.config` in `/etc/hosts`.
- `POST /connect` on the portal requires `admin_password` (the console password) in the JSON body, with the shared per-IP limiter. Bodies over 4096 bytes get 413. On success it joins the network, saves it to the vault and stops the hotspot. On failure the hotspot restarts if it was up. Before joining, it deletes an existing profile only if that profile is a station-mode profile for the same SSID.
- Saved networks are kept in the `wifi_networks` table, password in plain text. `GET /api/wifi/saved` returns SSIDs without passwords and needs a token.
- While the hotspot is up, the watchdog scans every 120 s for a network saved in the vault. If one is in range it leaves the hotspot and rejoins it; if that fails the hotspot comes back. A hotspot that will not start is retried at most every 30 s. **Needs a test on a real Pi**: scanning while in AP mode depends on the Wi-Fi chip.
- All nmcli runs hold a lock, and the watchdog pauses itself during hotspot and connect transitions.

---

## 5. Configuration

| Value | Source | Editable in the console |
| :--- | :--- | :--- |
| `device_key` | `DEVICE_KEY` in the environment or `.env` | No |
| `anpr_server_url` | `client_config.py` (`http://127.0.0.1:8000/recognize`) | No |
| `min_weight`, `serial_port`, `serial_baudrate`, `stability_duration`, `stability_tolerance`, `anpr_camera_urls`, `auxiliary_camera_urls`, `anpr_crop_padding` | `runtime_config` table in `data/hermes.db`, else `client_config.py` | Yes (`POST /api/config`) |
| `wifi_ssid` | `runtime_config` | Yes (`POST /api/wifi`) |
| Wi-Fi passwords | `wifi_networks` table (the vault) in `data/hermes.db` | Yes (`POST /api/wifi`) |

`client_config.py` holds no credentials. There are no licence files: janus identifies the center from the key. Defaults until changed in the console: `min_weight` 200 kg, serial `/dev/ttyAMA0` at 2400 baud.

### Environment

| Variable | Purpose |
| :--- | :--- |
| `DEVICE_KEY` | Janus device key, sent as `x-api-key`. Required. |
| `BASE_URL` | Cloud base URL, `https`. Required. |
| `SUPERADMIN_PASS` | Console and portal admin password. Required. |
| `HERMES_HOTSPOT_PASS` | Hotspot WPA2 passphrase, 8+ characters. Required. |
| `HERMES_OFFLINE_QUEUE` | `1` turns the SQLite queue on: weighing continues while Wi-Fi is down, and failed uploads are replayed. Default `0`, off (single attempt with in-call retries, nothing delivered late). |

The four required variables are read with no default (`src/config/env.py`): if one is missing or empty, Hermes stops at import with python-decouple's `UndefinedValueError` naming it. The Argus request timeout is a constant (30 s), not a setting. On the Pi, systemd loads them from `data/hermes.env`. The file is written by `scripts/deploy.py` from the deployer's local environment. For local runs, put them in `.env` (see `.env.example`). Every variable is read with python-decouple: the process environment first, then `.env`.

---

## 6. Build and deploy

`scripts/deploy.py --host <user>@<pi-host>`:

1. Requires `DEVICE_KEY`, `BASE_URL`, `SUPERADMIN_PASS` and `HERMES_HOTSPOT_PASS` in the local environment, or exits.
2. Rsyncs the repo to `/opt/hermes` (never `data/` or `.env`: the Pi's database and your local secrets stay where they are), runs `uv sync --locked`, builds the native binary with Nuitka (`scripts/build.py`), then deletes all `.py` files, `scripts/`, `tests/` and `docs/` on the Pi.
3. Writes `data/hermes.env` (mode 600; the four required settings, plus `HERMES_OFFLINE_QUEUE` when set locally).
4. Creates the system user `hermes` (groups `dialout`, `gpio`, `netdev`), installs `/etc/sudoers.d/hermes` after `visudo -c`, and installs and restarts the `hermes` systemd unit.

The service runs as user `hermes` with `ProtectSystem=strict`, write access limited to `data/`, `/etc/hosts` and the NetworkManager dnsmasq directory, and `CAP_NET_BIND_SERVICE` for port 80. The sudoers drop-in allows only the commands Hermes runs with `sudo -n`: `nmcli`, the portal's `iptables` rules, `fuser -k -9 80/tcp`, and the `/etc/hosts` and dnsmasq file edits.

**Needs a test on a real Pi.** The non-root user, sudoers drop-in and unit hardening have unit tests but have not been run on hardware.

---

## 7. Local storage

`data/hermes.db` (SQLite, WAL) holds four tables: `runtime_config` (key, JSON value), `wifi_networks`, and the outbox pair `upload_outbox` and `upload_outbox_images`, which keep a weighment and its images only until the cloud accepts it (section 1). Frames and delivered weighments are never stored.

---

## 8. RGB LED

GPIO 17 red, 27 green, 22 blue (via `python-periphery`, mock mode when no GPIO). The controller shows the highest-ranking state that applies. Magenta: the cloud did not answer and the upload is being retried; with the queue off it stays until the truck leaves if the retries run out. Red: weighment in progress (stays red offline with `HERMES_OFFLINE_QUEUE=1`). Blue: 10 s pulse once the weighment is recorded, meaning uploaded, or queued when the queue is on. Yellow: offline. Cyan: online with weighments still in the outbox. Green: online, ready, outbox empty.

---

## 9. Code conventions

- Functions stay within 60 lines (NASA JPL Rule 4). One function, `transmit_entry_multipart`, is 64 lines because of its docstring. Tooling does not enforce this.
- CI and the pre-push hook run `ruff check`, `ty check` and `pytest`.
