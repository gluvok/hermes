# src/integrations

The two services Hermes talks to over HTTP. Import from the package (`from src.integrations.janus import post_to_cloud`), not from its files.

## anpr/: Argus, the local plate reader

| File | Role |
| :--- | :--- |
| `client.py` | Posts a frame (JPEG, or PNG from RTSP) to `/recognize`, alone or as a batch on a worker pool |
| `parsing.py` | Reads the reply: plate, status code, vehicle bounding box |
| `consensus.py` | Picks the plate seen most often during a session |

## janus/: the Janus cloud

| File | Role |
| :--- | :--- |
| `payload.py` | Builds what is sent: normalised plate, weight, at most 3 JPEGs, each 1 MB or smaller, as `images` parts |
| `client.py` | `POST /api/entries/automatic` with the device key, one `Idempotency-Key` per weighment, 3 retries, and the plate and storage fallbacks |
| `response.py` | Reads the reply, records telemetry, and tells a rejection that can never succeed from one worth retrying |

`transmit_entry_multipart` returns `(ok, entry_id, error, timed_out)`.
