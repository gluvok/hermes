# src/config

Every setting Hermes reads, and where it comes from. Import the `config` singleton (`from src.config import config`) rather than reading a source directly.

| File | What it holds |
| :--- | :--- |
| `constants.py` | Fixed timings and limits |
| `client_config.py` | Compiled-in defaults (serial port, thresholds, Argus URL). No credentials |
| `license.py` | Signs and verifies `data/client.lic` (Ed25519) |
| `store.py` | The `runtime_config` table in `data/hermes.db` |
| `runtime.py` | `RuntimeConfig`: locked in-memory view of that table |
| `manager.py` | `ConfigManager`: one property per setting, picking the right source |

## Where a value comes from

| Setting | Order of sources |
| :--- | :--- |
| `device_key` | `DEVICE_KEY` in the environment or `.env`, then the license |
| `gluvok_base_url`, `anpr_server_timeout`, `offline_queue_enabled` | `GLUVOK_BASE_URL`, `ANPR_SERVER_TIMEOUT`, `HERMES_OFFLINE_QUEUE` in the environment or `.env`, read once at startup |
| `device_id`, `center_id`, `min_weight` | The license, then `client_config.py` |
| Serial port, stability window, camera URLs, Wi-Fi | The console (SQLite), then `client_config.py` |

Environment settings are read with [python-decouple](https://pypi.org/project/python-decouple/): the process environment wins, then the `.env` file at the project root. `.env.example` lists every variable.
