# src/devices

Everything physical: the scale, the cameras, the status LED and the Wi-Fi radio. Each module runs without its hardware (mock GPIO, simulated `nmcli`), which is how the tests run.

| Path | Role |
| :--- | :--- |
| `scale/` | `reader.py`: `ScaleUARTReader`, the thread that owns the serial port and buffers packets. `parser.py`: reads the weight out of one packet |
| `camera.py` | Grabs one frame per camera: the HTTP snapshot as received, or a lossless PNG from RTSP |
| `led/` | The RGB status LED |
| `wifi/` | Connectivity watchdog, fallback hotspot and captive portal, all through `nmcli` |

## led/

`controller.py` shows the highest-ranking state that applies; `driver.py` drives the three GPIO pins; `colors.py` names the colours.

| Colour | Meaning |
| :--- | :--- |
| Magenta | The cloud is not answering: the upload is being retried, or was lost |
| Red | Weighment in progress |
| Blue | Weighment recorded (10 s): uploaded, or queued |
| Yellow | Offline |
| Cyan | Online, queued weighments are still being sent |
| Green | Online, ready, nothing queued |

## wifi/

`watchdog.py` is the only code that probes the network. Its verdict goes to the stability machine and the LED through `notify_network_status`. When the network is gone it starts the hotspot (`hotspot.py`) and the captive portal (`portal_*.py`), where an admin can join another network (`connection.py`, `scanner.py`).
