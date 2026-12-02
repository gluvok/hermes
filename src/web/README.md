# src/web

The diagnostics console on port 8080 (Flask).

| Path | Role |
| :--- | :--- |
| `app.py` | App factory, security headers, error handlers |
| `server.py` | Runs the app on a background thread |
| `auth.py` | Per-request superadmin check (HTTP Basic, no login or session), the per-IP attempt limit, and the startup check for required secrets |
| `validation.py` | Checks for values posted to the config and Wi-Fi routes |
| `blueprints/api/` | JSON routes, one file per resource: `status.py`, `settings.py` (`/api/config`), `wifi.py`. `blueprint.py` holds the shared `api_bp` |
| `blueprints/views.py` | The two HTML pages |
| `templates/`, `static/` | Dashboard, Wi-Fi page, bundled Tailwind and Lucide |

`GET /api/status` is anonymous and returns health only; a valid token adds configuration, the latest weighment and the event log.
