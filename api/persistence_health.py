import json
import os
from http.server import BaseHTTPRequestHandler

os.environ.setdefault("CIME_DATA_DIR", "/tmp/CimeDados")
os.environ["CIME_DEPLOYMENT"] = "vercel"


class handler(BaseHTTPRequestHandler):
    def do_GET(self):
        try:
            from cime_persistent_store import check_persistence_status, PersistentStoreError

            state = check_persistence_status()
            connected = bool(state.get("database_connected"))
            snapshot_exists = bool(state.get("snapshot_exists"))
            payload = {
                "ok": connected,
                "version": "5.0",
                "storage": "Neon PostgreSQL",
                "persistent": connected,
                "database_connected": connected,
                "snapshot_exists": snapshot_exists,
                "snapshot_version": int(state.get("snapshot_version") or 0),
                "snapshot_size_bytes": int(state.get("snapshot_bytes") or 0),
                "message": (
                    "Conexão com o banco permanente confirmada."
                    if connected
                    else "O armazenamento permanente não está ativo."
                ),
            }
            status = 200 if connected else 503
        except PersistentStoreError as exc:
            payload = {
                "ok": False,
                "version": "5.0",
                "storage": "Neon PostgreSQL",
                "persistent": False,
                "database_connected": False,
                "snapshot_exists": False,
                "error": str(exc),
                "code": getattr(exc, "code", "CIME_PERSISTENCE_UNAVAILABLE"),
                "diagnostic": getattr(exc, "diagnostic", None),
            }
            status = 503
        except Exception:
            payload = {
                "ok": False,
                "version": "5.0",
                "persistent": False,
                "database_connected": False,
                "error": "Não foi possível verificar o armazenamento permanente.",
            }
            status = 500

        raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)
