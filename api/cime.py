import os,sys,json
from pathlib import Path
from http.server import BaseHTTPRequestHandler
from urllib.parse import parse_qs,urlparse,urlencode

ROOT=Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0,str(ROOT))

os.environ.setdefault("CIME_DATA_DIR","/tmp/CimeDados")
os.environ.setdefault("CIME_PORT","80")
os.environ.setdefault("CIME_BIND","0.0.0.0")
os.environ["CIME_DEPLOYMENT"]="vercel"
os.environ["CIME_PUBLIC_URL"]="https://cime-dos-mundos.vercel.app"
os.environ["GOOGLE_REDIRECT_URI"]=os.environ["CIME_PUBLIC_URL"]+"/oauth/google/callback"

_gateway=None
_boot=False

def load_gateway():
    global _gateway,_boot
    if _gateway is not None:
        return _gateway
    import server_v5 as cime
    from server_v5 import Gateway,bootstrap
    cime.public_lan_base=lambda:"https://cime-dos-mundos.vercel.app"
    os.environ["GOOGLE_REDIRECT_URI"]="https://cime-dos-mundos.vercel.app/oauth/google/callback"
    if not _boot:
        bootstrap()
        _boot=True
    _gateway=Gateway
    return _gateway

PERSISTENT_GET_WRITE_PATHS = frozenset({
    # These GET handlers perform database writes (metadata enrichment, session
    # renewal, first-time library initialization, and OAuth state/session updates).
    "/api/auth/status",
    "/api/bootstrap",
    "/api/library/enrich",
    "/api/library/covers",
    "/api/import/history/consolidate",
    "/oauth/google/start",
    "/oauth/google/callback",
    "/api/google_oauth_callback",
    "/api/google_oauth_callback.py",
})


def _is_write_request(method, path):
    """Return True for every route that can change the durable Cime data."""
    if method in ("do_POST", "do_PUT", "do_DELETE", "do_PATCH"):
        return True
    return method == "do_GET" and path in PERSISTENT_GET_WRITE_PATHS


class handler(BaseHTTPRequestHandler):
    protocol_version="HTTP/1.1"
    server_version="CimeDosMundos/5.0"

    def _restore_route(self):
        try:
            q=parse_qs(urlparse(self.path).query,keep_blank_values=True)
            # Vercel can append its own rewrite parameter when a request was
            # already sent through /api/cime. Prefer the real public API path,
            # never the gateway's own /api/cime sentinel.
            candidates=[str(value or "").strip() for value in q.get("__cime_path",[])]
            original=next((value for value in reversed(candidates)
                           if value.startswith("/") and (value.rstrip("/") or "/")!="/api/cime"),"")
            if original:
                clean=[]
                for key,vals in q.items():
                    if key=="__cime_path":
                        continue
                    for value in vals:
                        clean.append((key,value))
                self.path=original.rstrip("/") or "/"
                if clean:
                    self.path+="?"+urlencode(clean,doseq=True)
            # Native Vercel routing sends /api/cime/... directly to this file.
            # Gateway expects the public API path /api/....
            parsed=urlparse(self.path)
            # Google login has a dedicated public alias. If Vercel ever sends
            # that request through the generic gateway, normalize it before
            # delegating to server_v5 so it can never end in "Rota não encontrada".
            if parsed.path in ("/api/google_login","/api/google-login"):
                self.path="/api/auth/google/credential"
                if parsed.query:
                    self.path+="?"+parsed.query
                return
            if parsed.path=="/api/cime" or parsed.path.startswith("/api/cime/"):
                suffix=parsed.path[len("/api/cime"):] or "/"
                self.path="/api"+suffix
                if parsed.query:
                    self.path+="?"+parsed.query
        except Exception:
            pass

    def _run(self,method):
        self._restore_route()
        path = urlparse(self.path).path.rstrip("/") or "/"
        write_request = _is_write_request(method, path)
        if method == "do_GET" and path == "/api/persistence/health":
            from api.persistence_health import handler as PersistenceHandler
            return PersistenceHandler.do_GET(self)
        try:
            from cime_persistent_store import request_context, PersistentStoreError
            with request_context(write=write_request, route=path) as store:
                if store is not None:
                    store.attach_response(self)
                try:
                    cls=load_gateway()
                    # Copy only request helpers. Do not overwrite handler.do_GET/do_POST:
                    # those wrappers must restore Vercel's __cime_path on every invocation.
                    for name in ("send_json","send_html","body","read_body","public"):
                        setattr(handler,name,getattr(cls,name))
                    handler.send_file=getattr(cls,"send_file",None)
                    handler.protocol_version=getattr(cls,"protocol_version","HTTP/1.1")
                    handler.server_version=getattr(cls,"server_version","CimeDosMundos/5.0")

                    if method == "do_GET" and path == "/api/persistence/health":
                        return self.send_json({
                            "ok": True,
                            "version": "5.0",
                            "storage": "Neon PostgreSQL" if store is not None else "local",
                            "persistent": bool(store is not None),
                            "snapshot_exists": bool(store.snapshot_exists) if store is not None else False,
                            "snapshot_version": int(store.version) if store is not None else 0
                        })
                    return getattr(cls,method)(self)
                except Exception as exc:
                    raw=json.dumps({
                        "ok":False,
                        "error":"Backend Python não conseguiu processar a solicitação.",
                        "detail":str(exc)[:800]
                    },ensure_ascii=False,separators=(",",":")).encode("utf-8")
                    self.send_response(500)
                    self.send_header("Content-Type","application/json; charset=utf-8")
                    self.send_header("Cache-Control","no-store")
                    self.send_header("Content-Length",str(len(raw)))
                    self.end_headers()
                    self.wfile.write(raw)
        except PersistentStoreError as exc:
            quota_exceeded = getattr(exc, "code", "") == "CIME_DATABASE_QUOTA_EXCEEDED"
            error_message = (
                "O banco permanente do Cime atingiu o limite de uso do Neon. "
                "Nenhum dado foi apagado; o acesso será restabelecido quando a cota for liberada."
                if quota_exceeded
                else "O armazenamento permanente do Cime está indisponível. A alteração não foi confirmada."
            )
            raw=json.dumps({
                "ok":False,
                "error":error_message,
                "code":getattr(exc,"code","CIME_PERSISTENCE_UNAVAILABLE")
            },ensure_ascii=False,separators=(",",":")).encode("utf-8")
            self.send_response(503)
            self.send_header("Content-Type","application/json; charset=utf-8")
            self.send_header("Cache-Control","no-store")
            self.send_header("Content-Length",str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

    def _google_fallback_get(self):
        # Do not handle OAuth here: direct responses bypass the persistent
        # request wrapper. Let _run() dispatch through Gateway under the
        # PostgreSQL snapshot lock so OAuth state and sessions are durable.
        return False

    def _google_fallback_post(self):
        try:
            parsed=urlparse(self.path)
            path=parsed.path.rstrip("/") or "/"
            if path not in ("/api/google_oauth_callback","/api/google_oauth_callback.py"):
                return False
            n=int(self.headers.get("Content-Length","0") or 0)
            body=self.rfile.read(n)
            d=json.loads(body.decode("utf-8") or "{}")
            from cime_persistent_store import request_context, PersistentStoreError
            with request_context(write=True, route="/api/google_oauth_callback") as store:
                if store is not None:
                    store.attach_response(self)
                import server_v5
                server_v5.bootstrap()
                from api.google_oauth_callback import finish_login
                finish_login(self,str(d.get("code") or ""),str(d.get("state") or ""),as_json=True)
            return True
        except Exception as exc:
            status = 503 if exc.__class__.__name__ == "PersistentStoreError" else 400
            raw=json.dumps({"ok":False,"error":str(exc)[:500]},ensure_ascii=False,separators=(",",":")).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type","application/json; charset=utf-8")
            self.send_header("Cache-Control","no-store")
            self.send_header("Content-Length",str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)
            return True

    def _qr_fallback_get(self):
        # Defensive fallback for deployments where Vercel's exact /api/qr
        # rewrite is shadowed by the catch-all /api/:path* gateway rewrite.
        if (urlparse(self.path).path.rstrip("/") or "/") != "/api/qr":
            return False
        try:
            from api.qr import handler as QRHandler
            QRHandler.do_GET(self)
        except Exception as exc:
            raw=json.dumps({"error":"QR indisponível.","detail":str(exc)[:300]},
                           ensure_ascii=False,separators=(",",":")).encode("utf-8")
            self.send_response(500)
            self.send_header("Content-Type","application/json; charset=utf-8")
            self.send_header("Cache-Control","no-store")
            self.send_header("Content-Length",str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)
        return True

    def _health_fallback_get(self):
        path = (urlparse(self.path).path.rstrip("/") or "/")
        if path not in ("/api/health", "/api/cime_health", "/health"):
            return False
        try:
            from api.health import handler as HealthHandler
            HealthHandler.do_GET(self)
        except Exception as exc:
            raw = json.dumps({"ok": False, "error": "Health indisponível.", "detail": str(exc)[:300]},
                             ensure_ascii=False, separators=(",", ":")).encode("utf-8")
            self.send_response(500)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)
        return True

    def do_GET(self):
        self._restore_route()
        if self._health_fallback_get():
            return
        if self._qr_fallback_get():
            return
        if self._google_fallback_get():
            return
        return self._run("do_GET")

    def do_POST(self):
        self._restore_route()
        if self._google_fallback_post():
            return
        return self._run("do_POST")

    def do_PUT(self):
        self._restore_route()
        return self._run("do_PUT")

    def do_DELETE(self):
        self._restore_route()
        return self._run("do_DELETE")

    def do_OPTIONS(self):
        self._restore_route()
        return self._run("do_OPTIONS")
