import os, sys, json, traceback
from pathlib import Path
from http.server import BaseHTTPRequestHandler

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

os.environ.setdefault("CIME_DATA_DIR", "/tmp/CimeDados")
os.environ.setdefault("CIME_PORT", "80")
os.environ.setdefault("CIME_BIND", "0.0.0.0")
os.environ["CIME_DEPLOYMENT"] = "vercel"
# OAuth MUST use one fixed production callback. Do not let VERCEL_URL or an old
# Vercel environment variable replace it, because Google compares redirect_uri exactly.
os.environ["CIME_PUBLIC_URL"] = "https://cime-dos-mundos.vercel.app"
os.environ["GOOGLE_REDIRECT_URI"] = os.environ["CIME_PUBLIC_URL"] + "/oauth/google/callback"

_HANDLER_CLASS = None
_IMPORT_ERROR = None


def _public_base():
    explicit = str(os.getenv("CIME_PUBLIC_URL", "")).strip().rstrip("/")
    if explicit:
        return explicit
    for key in ("VERCEL_PROJECT_PRODUCTION_URL", "VERCEL_URL"):
        host = str(os.getenv(key, "")).strip().rstrip("/")
        if host:
            return host if host.startswith(("http://", "https://")) else "https://" + host
    return ""


_GATEWAY = None
_IMPORT_ERROR = None
_BOOT_DONE = False

# These routes only deliver public interface assets. They must remain available
# even when the external persistent database is suspended by a provider quota.
_STATIC_GET_PATHS = frozenset({
    "/", "/index.html", "/login", "/cadastro", "/register",
    "/app", "/app.html", "/manifest.json", "/service-worker.js",
    "/icon-192.png", "/icon-512.png",
})


def _load_gateway():
    global _GATEWAY, _IMPORT_ERROR, _BOOT_DONE
    if _GATEWAY is not None:
        return _GATEWAY
    if _IMPORT_ERROR is not None:
        raise _IMPORT_ERROR

    try:
        import server_v5 as cime
        from server_v5 import Gateway, bootstrap

        public = _public_base()
        if public:
            cime.public_lan_base = lambda: public
            # Re-assert the same exact URI after importing server_v5 so local
            # defaults or an old client_secret.json cannot overwrite production OAuth.
            os.environ["GOOGLE_REDIRECT_URI"] = public + "/oauth/google/callback"

        if not _BOOT_DONE:
            bootstrap()
            _BOOT_DONE = True

        # Copy the gateway implementation onto the lightweight Vercel handler.
        # This keeps /api/health independent from heavyweight imports while
        # preserving the original Gateway request handling for every other route.
        # Copy helpers only; keep the wrapper methods so every invocation
        # restores Vercel's rewritten route before dispatching to the gateway.
        for name in ("send_json", "send_html", "body", "read_body", "public"):
            setattr(handler, name, getattr(Gateway, name))
        handler.send_file = getattr(Gateway, "send_file", None)
        handler.protocol_version = getattr(Gateway, "protocol_version", "HTTP/1.1")
        handler.server_version = getattr(Gateway, "server_version", "CimeDosMundos/5.0")
        _GATEWAY = Gateway
        return _GATEWAY
    except Exception as exc:
        _IMPORT_ERROR = exc
        raise


class handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "CimeDosMundos/5.0"

    def _health(self):
        public = _public_base()
        raw = json.dumps({
            "ok": True,
            "version": "5.0",
            "service": "Cime dos Mundos",
            "deployment": "vercel",
            "online": bool(public),
            "public_url": public or None,
        }, ensure_ascii=False, separators=(",", ":")).encode("utf-8")

        self.send_response(200)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def _delegate(self, method):
        # Vercel instances have ephemeral /tmp storage. Hydrate the local SQLite
        # directory from PostgreSQL for every request and persist every mutation
        # before the HTTP response is sent to the browser.
        from urllib.parse import urlparse
        from cime_persistent_store import request_context, PersistentStoreError

        path = urlparse(self.path).path.rstrip("/") or "/"
        get_write_paths = {
            "/api/auth/status",
            "/api/bootstrap",
            "/api/library/enrich",
            "/api/library/covers",
            "/api/import/history/consolidate",
            "/oauth/google/start",
            "/oauth/google/callback",
            "/api/google_oauth_callback",
            "/api/google_oauth_callback.py",
        }
        write = method in ("do_POST", "do_PUT", "do_DELETE") or (
            method == "do_GET" and path in get_write_paths
        )

        try:
            if method == "do_GET" and path in _STATIC_GET_PATHS:
                gateway = _load_gateway()
                return gateway.do_GET(self)

            with request_context(write=write, route=path) as store:
                if store is not None:
                    store.attach_response(self)
                gateway = _load_gateway()
                return getattr(gateway, method)(self)
        except PersistentStoreError as exc:
            quota_exceeded = getattr(exc, "code", "") == "CIME_DATABASE_QUOTA_EXCEEDED"
            error_message = (
                "O banco permanente do Cime atingiu o limite de uso do Neon. "
                "Nenhum dado foi apagado; o acesso será restabelecido quando a cota for liberada."
                if quota_exceeded
                else "Não foi possível acessar ou salvar os dados permanentes do Cime."
            )
            raw = json.dumps({
                "ok": False,
                "version": "5.0",
                "error": error_message,
                "code": getattr(exc, "code", "CIME_PERSISTENCE_UNAVAILABLE"),
            }, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
            try:
                self.send_response(503)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Cache-Control", "no-store")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)
            except Exception:
                pass
        except Exception as exc:
            raw = json.dumps({
                "ok": False,
                "version": "5.0",
                "error": "Backend Python não conseguiu inicializar.",
                "detail": str(exc),
            }, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
            try:
                self.send_response(500)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Cache-Control", "no-store")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)
            except Exception:
                pass

    def _restore_route(self):
        # Vercel rewrites /api/* and /oauth/* to this gateway function.
        # Preserve the original pathname in an internal query parameter so
        # Gateway keeps seeing the real route (e.g. /api/auth/login).
        try:
            from urllib.parse import parse_qs, urlencode, urlparse
            q = parse_qs(urlparse(self.path).query, keep_blank_values=True)
            candidates = [str(value or "").strip() for value in q.get("__cime_path", [])]
            original = next((value for value in reversed(candidates)
                             if value.startswith("/") and (value.rstrip("/") or "/") != "/api/cime"), "")
            if original:
                clean = []
                for key, vals in q.items():
                    if key == "__cime_path":
                        continue
                    for value in vals:
                        clean.append((key, value))
                self.path = original.rstrip("/") or "/"
                if clean:
                    self.path += "?" + urlencode(clean, doseq=True)

            parsed = urlparse(self.path)
            if parsed.path in ("/api/google_login", "/api/google-login"):
                self.path = "/api/auth/google/credential" + (("?" + parsed.query) if parsed.query else "")
                return
            if parsed.path == "/api/cime" or parsed.path.startswith("/api/cime/"):
                suffix = parsed.path[len("/api/cime"):] or "/"
                self.path = "/api" + suffix + (("?" + parsed.query) if parsed.query else "")
        except Exception:
            pass

    def do_GET(self):
        self._restore_route()
        path = self.path.split("?", 1)[0].rstrip("/") or "/"
        qs = self.path.split("?", 1)[1] if "?" in self.path else ""
        if path in ("/api/health", "/api/cime_health", "/health") or "health=1" in qs:
            return self._health()
        if path == "/api/persistence/health":
            from api.persistence_health import handler as PersistenceHandler
            return PersistenceHandler.do_GET(self)
        if path == "/api/qr":
            try:
                from api.qr import handler as QRHandler
                return QRHandler.do_GET(self)
            except Exception as exc:
                raw = json.dumps({"error": "QR indisponível.", "detail": str(exc)[:300]},
                                 ensure_ascii=False, separators=(",", ":")).encode("utf-8")
                self.send_response(500)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Cache-Control", "no-store")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)
                return
        return self._delegate("do_GET")

    def do_POST(self):
        self._restore_route()
        return self._delegate("do_POST")

    def do_PUT(self):
        self._restore_route()
        return self._delegate("do_PUT")

    def do_DELETE(self):
        self._restore_route()
        return self._delegate("do_DELETE")

    def do_OPTIONS(self):
        self._restore_route()
        return self._delegate("do_OPTIONS")
