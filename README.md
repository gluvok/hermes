# Hermes

Weighbridge controller for a Raspberry Pi 5. It reads the scale over UART, captures ANPR and overview camera frames, gets plate readings from the local Argus service, and uploads one entry per weighment to the Janus cloud. A Flask console on port 8080 and a fallback hotspot with a captive portal handle diagnostics and Wi-Fi setup.

Architecture: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md). Module reference: [docs/CODEBASE_REFERENCE.md](docs/CODEBASE_REFERENCE.md).

**The queue is opt-in (`HERMES_OFFLINE_QUEUE=1`).** Leave it off at factories with more than one center: a failed upload is then dropped and counted in `cloud.unsent_weighments`, and nothing is ever delivered late. With it on, if an upload fails in a way the cloud may accept later (network error, timeout, 5xx, 408, 429, 401/403, 404), the weighment is stored in SQLite with its `Idempotency-Key` and retried one by one, every 30 s and as soon as Wi-Fi returns, until the cloud answers 200 or 201. A weighment that completes while Wi-Fi is offline is queued the same way. A weighment the cloud rejects as invalid (a 400 after the fallbacks, 413, 422, ...) or arriving at a full outbox is dropped and counted in `cloud.unsent_weighments` on `/api/status`. `cloud.outbox_pending` is the queue size; `cloud.auth_failing` turns true after 3 consecutive 401/403 replies.

**Weighing offline needs the queue.** By default the scale is ignored and any active session is aborted while Wi-Fi is down. With `HERMES_OFFLINE_QUEUE=1` the session carries on, the LED stays red until it ends, and the finished weighment goes to the outbox. `scripts/deploy.py` forwards the variable to the Pi when it is set in your local shell.

**Uploaded photos are 16:9 crops.** If Argus returns `results[0].vehicle_box` (`[x1, y1, x2, y2]`), the ANPR snapshot is cropped to the smallest 16:9 region that holds that box plus the padding set on the config page (ANPR Crop Padding, px). Without a box, the largest centred 16:9 region of the frame is uploaded. Each photo is JPEG-encoded once at quality 85, at full resolution.

## Requirements

- Free-threaded Python 3.14t (`uv sync` installs it from `.python-version`) and [uv](https://docs.astral.sh/uv/)
- Linux with NetworkManager (`nmcli`) for Wi-Fi features

## Run from source

Copy `.env.example` to `.env` and fill it in. Hermes does not start unless `DEVICE_KEY`, `BASE_URL`, `SUPERADMIN_PASS` and `HERMES_HOTSPOT_PASS` are all set:

```bash
cp .env.example .env
uv sync
uv run python main.py
```

Settings are read with python-decouple: a variable exported in your shell overrides the same line in `.env`. The cloud device key is `DEVICE_KEY`, sent as the `x-api-key` header to `BASE_URL`.

## Build a native binary

```bash
uv run python scripts/build.py --run   # build and launch
uv run python scripts/build.py         # build into dist/hermes
```

## Deploy to a Pi

Set `DEVICE_KEY`, `BASE_URL`, `SUPERADMIN_PASS` and `HERMES_HOTSPOT_PASS` in your local shell, then:

```bash
uv run python scripts/deploy.py --host <user>@<pi-host>
```

The script syncs the code to `/opt/hermes`, builds the binary on the Pi, deletes all `.py` files there, writes `data/hermes.env` from your local secrets, creates the `hermes` system user with a sudoers drop-in, and installs and starts the `hermes` systemd service.

**Not yet tested on a Pi:** running as the `hermes` user with the sudoers drop-in. Test a deploy on hardware before relying on it.

Service control on the Pi:

```bash
sudo systemctl status hermes
sudo systemctl restart hermes
sudo journalctl -u hermes -f
cd /opt/hermes && ./run.sh        # run in the foreground
```

## Console

`http://<pi-ip>:8080`. Sign in with `SUPERADMIN_PASS`; there is no user name.

- Without signing in, `/api/status` shows health only.
- Signed in, you can change the minimum weight, serial port, baud rate, stability window and tolerance, camera URLs, and Wi-Fi.
- There is no login endpoint or session: the browser sends the password with every protected request (`X-Admin-Secret` header) and forgets them when the tab closes or you sign out.
- Wrong passwords are limited to 5 per minute per IP.

## Wi-Fi fallback

When connectivity checks fail twice in a row, Hermes starts a hotspot named `hermes` (passphrase `HERMES_HOTSPOT_PASS`) and a captive portal at `http://10.42.0.1` (`http://hermes.local`). Joining a network from the portal requires the admin password. The hotspot stops when the internet returns. While offline, weighing is blocked unless `HERMES_OFFLINE_QUEUE=1`.

While the hotspot is up, Hermes looks every two minutes for a Wi-Fi network it has joined before and rejoins it on its own.

Command-line alternative from a source checkout (deploy removes it from the Pi): `sudo python3 wifi_setup.py --scan`, or `--connect --ssid <SSID> --password <PWD>`, or `--hotspot`.

## LED

When several states apply, the one highest in this table shows.

| Color | Meaning |
| :--- | :--- |
| Magenta | The cloud is not answering: the upload is being retried. If the retries run out with the queue off, it stays until the truck leaves (the weighment is lost) |
| Red | Weighment in progress (also offline with `HERMES_OFFLINE_QUEUE=1`) |
| Blue | Weighment recorded (10 s): uploaded, or queued when `HERMES_OFFLINE_QUEUE=1`. The truck may leave |
| Yellow | Offline |
| Cyan | Online, queued weighments are still being sent |
| Green | Online, ready, nothing queued |

GPIO 17 red, 27 green, 22 blue.

## Simulator

Runs whole weighment cycles with no hardware attached and checks the LED sequence and what the cloud received:

```bash
uv run python scripts/simulate.py
```

The scale, cameras, Argus and the cloud are stand-ins on localhost; the parser, stability machine, session, upload client, queue and LED controller are the real code. Scenarios: `online`, `no-plate`, `server-down`, `server-down-queue`, `offline`, `offline-queue`. Name one to run it alone, add `-v` for Hermes's log, or `--realtime` for production timings. It never contacts the real Janus server, and it keeps its queue and settings in a temporary database, not `data/hermes.db`.

## Development

```bash
uv run ruff check --fix && uv run ty check && uv run pytest -q
```

The same checks run in CI and in `.githooks/pre-push`. Git does not run that hook until you enable it once per clone:

```bash
git config core.hooksPath .githooks
```
