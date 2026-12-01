# src/core

The weighment itself: from the first weight above the threshold to an entry the cloud has accepted. Nothing here touches hardware directly.

| File | Role |
| :--- | :--- |
| `stability.py` | `ScaleStabilityMachine`: decides when a weight is a truck, when it is stable, and what to do with the finished package |
| `session/` | `WeighbridgeSessionManager`: collects ANPR readings and camera frames for one truck and builds the package |
| `outbox/` | The SQLite queue for weighments the cloud has not accepted (only with `HERMES_OFFLINE_QUEUE=1`) |
| `telemetry.py` | In-memory counters and event log shown by the console |
| `db.py`, `wifi_vault.py` | SQLite setup and saved Wi-Fi networks |
| `logger.py` | Coloured log output |

## One weighment

1. `devices/scale/` feeds each weight to `stability.process_new_weight`.
2. Above the threshold a session starts.
3. After 10 s of steady weight `session/` samples the ANPR cameras once a second for 5 s, then returns a package: plate, weight, snapshots.
4. `stability.py` uploads it on its own thread. A failed upload goes to the outbox when the queue is on, and is otherwise dropped and counted.

## session/

`WeighbridgeSessionManager` is one object with one lock. Its methods are grouped by concern, one file each:

| File | Role |
| :--- | :--- |
| `state.py` | `SessionPhase`, and `SessionState`: every field a session collects, plus the lock |
| `manager.py` | The lifecycle: `start_session`, `on_weight_stabilized`, `check_session_progress`, `reset_session` |
| `anpr_sampling.py` | The once-a-second ANPR capture loop that runs after the weight locks and the Argus readings it records |
| `fleet_capture.py` | One compressed snapshot from every camera, taken on a background thread |
| `packaging.py` | Builds the final package: winning plate, cropped ANPR frames, snapshots |

## outbox/

| File | Role |
| :--- | :--- |
| `store.py` | The two tables and their operations: `enqueue`, `next_row`, `remove`, `note_attempt` |
| `drain.py` | The `OutboxDrain` thread: sends rows oldest first, one at a time, every 30 s and as soon as Wi-Fi returns |

Each row keeps the weighment's UUIDv7 `Idempotency-Key`, so a replay can never create a second entry.
