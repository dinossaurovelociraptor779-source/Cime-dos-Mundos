"""Durable snapshot storage for Cime's existing SQLite databases on Vercel.

The app still uses SQLite internally. On Vercel, the full Cime data directory
(auth DB, per-user libraries, and media) is loaded/saved as one compressed
snapshot in the project's Neon PostgreSQL database. A PostgreSQL advisory lock
serializes requests across serverless instances so concurrent saves do not
silently overwrite each other.
"""
from __future__ import annotations

import contextlib
import io
import json
import time
import os
import shutil
import sqlite3
import threading
import zipfile
from pathlib import Path
from typing import Iterator

DATA_DIR = Path(os.getenv("CIME_DATA_DIR", "/tmp/CimeDados")).resolve()
LOCK_KEY = 507_432_051_050
TABLE_SQL = """
CREATE TABLE IF NOT EXISTS public.cime_runtime_snapshot (
    singleton SMALLINT PRIMARY KEY CHECK (singleton = 1),
    version BIGINT NOT NULL,
    payload BYTEA NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
)
"""
MAX_SNAPSHOT_BYTES = 128 * 1024 * 1024
MAX_UNPACKED_BYTES = 512 * 1024 * 1024
_LOCAL_LOCK = threading.RLock()
_LOADED_VERSION: int | None = None
_DATA_DIR_HYDRATED = False
_TABLE_READY = False
_DB_RETRY_AT = 0.0
_DB_RETRY_ERROR = None


class PersistentStoreError(RuntimeError):
    http_status = 503
    code = "CIME_PERSISTENCE_UNAVAILABLE"

    def __init__(
        self,
        message: str,
        diagnostic: dict | None = None,
        code: str | None = None,
    ):
        super().__init__(message)
        self.code = code or type(self).code
        # Only safe, non-secret connection metadata is exposed by the health route.
        self.diagnostic = diagnostic


def _database_error(exc: Exception) -> PersistentStoreError:
    """Translate provider failures into stable, non-sensitive application codes."""
    if isinstance(exc, PersistentStoreError):
        return exc
    category = _connection_error_category(exc)
    if category == "quota_exceeded":
        return PersistentStoreError(
            "O Neon atingiu o limite de transferência do plano gratuito.",
            diagnostic={"reason": "provider_quota_exceeded", "provider": "Neon"},
            code="CIME_DATABASE_QUOTA_EXCEEDED",
        )
    codes = {
        "timeout": "CIME_DATABASE_TIMEOUT",
        "authentication": "CIME_DATABASE_AUTH_FAILED",
        "dns": "CIME_DATABASE_CONNECTION_FAILED",
        "network": "CIME_DATABASE_CONNECTION_FAILED",
        "network_address": "CIME_DATABASE_CONNECTION_FAILED",
        "connection_refused": "CIME_DATABASE_CONNECTION_FAILED",
        "tls": "CIME_DATABASE_CONNECTION_FAILED",
    }
    return PersistentStoreError(
        "O armazenamento permanente do Cime está indisponível.",
        diagnostic={"reason": category},
        code=codes.get(category, "CIME_PERSISTENCE_UNAVAILABLE"),
    )


def _remember_temporary_failure(exc: PersistentStoreError) -> None:
    global _DB_RETRY_AT, _DB_RETRY_ERROR
    delays = {
        "CIME_DATABASE_QUOTA_EXCEEDED": 60,
        "CIME_DATABASE_CONNECTION_FAILED": 10,
        "CIME_DATABASE_TIMEOUT": 10,
    }
    delay = delays.get(exc.code)
    if delay:
        _DB_RETRY_AT = time.monotonic() + delay
        _DB_RETRY_ERROR = exc


def _open_store_connection():
    """Limit repeated attempts within this instance; retry after the cooldown."""
    global _DB_RETRY_AT, _DB_RETRY_ERROR
    with _LOCAL_LOCK:
        if _DB_RETRY_ERROR is not None and time.monotonic() < _DB_RETRY_AT:
            raise PersistentStoreError(
                str(_DB_RETRY_ERROR), diagnostic=_DB_RETRY_ERROR.diagnostic,
                code=_DB_RETRY_ERROR.code,
            )
        try:
            conn = _connect()
        except PersistentStoreError as exc:
            # Existing connection diagnostics can classify multiple attempts.
            attempts = (exc.diagnostic or {}).get("attempts", [])
            categories = {item.get("category") for item in attempts if isinstance(item, dict)}
            if exc.code == "CIME_PERSISTENCE_UNAVAILABLE":
                if "timeout" in categories:
                    exc = PersistentStoreError(str(exc), diagnostic={"reason": "timeout"}, code="CIME_DATABASE_TIMEOUT")
                elif "authentication" in categories:
                    exc = PersistentStoreError(str(exc), diagnostic={"reason": "authentication"}, code="CIME_DATABASE_AUTH_FAILED")
                elif categories.intersection({"dns", "network", "network_address", "connection_refused", "tls"}):
                    exc = PersistentStoreError(str(exc), diagnostic={"reason": "connection_failed"}, code="CIME_DATABASE_CONNECTION_FAILED")
            _remember_temporary_failure(exc)
            raise exc
        except Exception as exc:
            error = _database_error(exc)
            _remember_temporary_failure(error)
            raise error from exc
        _DB_RETRY_AT = 0.0
        _DB_RETRY_ERROR = None
        return conn


def _transfer_log(metrics: dict) -> None:
    # Payload bytes exclude protocol overhead and do not replace Neon billing metrics.
    print("cime_persistence " + json.dumps(metrics, separators=(",", ":")), flush=True)


class _DiscardWriter:
    def write(self, value):
        return len(value)

    def flush(self):
        return None

    def close(self):
        return None


def _data_dir_fingerprint() -> tuple[tuple[str, int, int, int, int], ...]:
    """Return a cheap signature of persisted files without reading their contents."""
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    signature = []
    ignored_suffixes = (".db-journal", ".db-shm")
    for path in sorted(DATA_DIR.rglob("*")):
        if not path.is_file() or path.is_symlink():
            continue
        if path.name.endswith(ignored_suffixes):
            continue
        try:
            stat = path.stat()
        except FileNotFoundError:
            # A SQLite WAL/checkpoint may replace a file while it is inspected.
            continue
        signature.append((
            path.relative_to(DATA_DIR).as_posix(),
            int(stat.st_size),
            int(stat.st_mtime_ns),
            int(stat.st_ctime_ns),
            int(stat.st_ino),
        ))
    return tuple(signature)


class RequestStore:
    def __init__(self, conn, cursor, write: bool, version: int, snapshot_exists: bool):
        self.conn = conn
        self.cursor = cursor
        self.write = bool(write)
        self.version = int(version)
        self.snapshot_exists = bool(snapshot_exists)
        self.saved = False
        self.aborted = False
        self.metrics = {"operation": "write" if write else "read", "download_bytes": 0, "upload_attempt_bytes": 0, "upload_confirmed_bytes": 0, "download_count": 0, "upload_count": 0}
        # Capture after restoring the shared snapshot and before the request runs.
        self.initial_fingerprint = _data_dir_fingerprint()

    def save(self) -> int:
        global _LOADED_VERSION, _DATA_DIR_HYDRATED
        if self.saved or not self.write:
            return int(_LOADED_VERSION or 0)
        # Many API requests use POST but only read data. Avoid re-compressing and
        # re-uploading the full library/media snapshot unless files really changed.
        if self.snapshot_exists and _data_dir_fingerprint() == self.initial_fingerprint:
            self.saved = True
            return self.version
        started = time.monotonic()
        payload = _pack_data_dir()
        self.metrics["pack_ms"] = round((time.monotonic() - started) * 1000)
        if len(payload) > MAX_SNAPSHOT_BYTES:
            raise PersistentStoreError(
                "O conjunto de dados do Cime ultrapassou o limite seguro do snapshot."
            )
        self.metrics["upload_attempt_bytes"] += len(payload)
        self.metrics["upload_count"] += 1
        self.cursor.execute(
            """
            INSERT INTO public.cime_runtime_snapshot
                (singleton, version, payload, updated_at)
            VALUES (1, 1, %s, now())
            ON CONFLICT (singleton) DO UPDATE SET
                version = public.cime_runtime_snapshot.version + 1,
                payload = EXCLUDED.payload,
                updated_at = now()
            RETURNING version
            """,
            (payload,),
        )
        row = self.cursor.fetchone()
        self.metrics["upload_confirmed_bytes"] += len(payload)
        version = int(row[0]) if row else int(_LOADED_VERSION or 0) + 1
        _LOADED_VERSION = version
        _DATA_DIR_HYDRATED = True
        self.version = version
        self.snapshot_exists = True
        self.saved = True
        self.initial_fingerprint = _data_dir_fingerprint()
        return version

    def attach_response(self, handler) -> None:
        """Save before HTTP headers reach the client, so success means persisted."""
        global _DATA_DIR_HYDRATED
        handler._cime_snapshot_version = self.version
        original_end_headers = handler.end_headers
        original_send_response = handler.send_response
        response_status = [200]

        def track_response(code, *args, **kwargs):
            response_status[0] = int(code)
            return original_send_response(code, *args, **kwargs)

        def guarded_end_headers():
            global _DATA_DIR_HYDRATED
            if self.write and response_status[0] >= 400 and not self.saved:
                # Restore from the durable copy on the next request if it changed.
                if _data_dir_fingerprint() != self.initial_fingerprint:
                    _DATA_DIR_HYDRATED = False
                self.aborted = True
            if self.write and not self.saved and not self.aborted:
                try:
                    self.save()
                except Exception as exc:
                    self.aborted = True
                    _DATA_DIR_HYDRATED = False
                    error = _database_error(exc)
                    _remember_temporary_failure(error)
                    try:
                        handler._headers_buffer = []
                        body = json.dumps({
                            "ok": False,
                            "error": "Não foi possível salvar a alteração no banco permanente.",
                            "code": error.code if error.code != "CIME_PERSISTENCE_UNAVAILABLE" else "CIME_PERSISTENCE_SAVE_FAILED",
                        }, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
                        handler.send_response(503)
                        handler.send_header("Content-Type", "application/json; charset=utf-8")
                        handler.send_header("Cache-Control", "no-store")
                        handler.send_header("Content-Length", str(len(body)))
                        original_end_headers()
                        handler.wfile.write(body)
                        handler.wfile = _DiscardWriter()
                    except Exception:
                        pass
                    return
            return original_end_headers()

        handler.send_response = track_response
        handler.end_headers = guarded_end_headers


def _safe_connection_hint(exc: Exception) -> str:
    """Return a short connection error hint with hosts, addresses and credentials removed."""
    import re

    hint = str(exc)
    hint = re.sub(r'(?i)postgres(?:ql)?://\S+', '[connection-string]', hint)
    hint = re.sub(
        r'(?i)(password|passwd|user|username|host|dbname|database)\s*=\s*[^\s,;]+',
        r'\1=[redacted]',
        hint,
    )
    hint = re.sub(r'"[^"]+"', '"[redacted]"', hint)
    hint = re.sub(r'\b(?:[0-9]{1,3}\.){3}[0-9]{1,3}\b', '[ip]', hint)
    hint = re.sub(r'(?i)\b[a-z0-9-]+(?:\.[a-z0-9-]+)*\.neon\.tech\b', '[neon-host]', hint)
    return hint[:600]


def _connection_error_category(exc: Exception) -> str:
    """Classify a database connection failure without exposing its DSN or password."""
    message = str(exc).lower()
    sqlstate = str(getattr(exc, "sqlstate", "") or getattr(exc, "pgcode", "") or "")
    if "exceeded the quota" in message or ("quota" in message and "exceeded" in message):
        return "quota_exceeded"
    if sqlstate == "28P01" or any(part in message for part in (
        "password authentication failed", "authentication failed", "invalid password",
        "no password supplied", "invalid authorization specification",
    )) or ("role " in message and "does not exist" in message):
        return "authentication"
    if any(part in message for part in (
        "could not translate host name", "name or service not known",
        "temporary failure in name resolution", "nodename nor servname",
    )):
        return "dns"
    if "cannot assign requested address" in message:
        return "network_address"
    if "timeout" in message or "timed out" in message or "timeout expired" in message:
        return "timeout"
    if "connection refused" in message:
        return "connection_refused"
    if "ssl" in message or "certificate" in message or "tls" in message:
        return "tls"
    if "network is unreachable" in message or "no route to host" in message:
        return "network"
    if sqlstate:
        return "postgres_error"
    return "operational_error"


def _resolve_ipv4(host: str, port: int) -> list[str]:
    """Resolve IPv4 targets for platforms whose socket stack cannot use IPv6."""
    import socket

    try:
        answers = socket.getaddrinfo(host, port, family=socket.AF_INET, type=socket.SOCK_STREAM)
        return list(dict.fromkeys(
            str(answer[4][0]) for answer in answers if answer and answer[4]
        ))
    except Exception:
        return []


def _connect_dsn(psycopg, source: str, dsn: str, failures: list[dict[str, str]]):
    """Try the provider DSN normally, then pin the socket to resolved IPv4 addresses."""
    from urllib.parse import urlsplit

    options = {"connect_timeout": 8, "application_name": "cime-dos-mundos-5.0"}
    if "sslmode=" not in dsn.lower():
        options["sslmode"] = "require"
    try:
        conn = psycopg.connect(dsn, **options)
        conn.autocommit = True
        return conn
    except Exception as exc:
        category = _connection_error_category(exc)
        if category == "quota_exceeded":
            raise PersistentStoreError(
                "O banco permanente do Cime atingiu o limite de uso do Neon.",
                diagnostic={"reason": "provider_quota_exceeded", "provider": "Neon"},
                code="CIME_DATABASE_QUOTA_EXCEEDED",
            ) from exc
        failures.append({
            "source": source,
            "category": category,
            "error_type": type(exc).__name__,
            "hint": _safe_connection_hint(exc),
        })

    try:
        parsed = urlsplit(dsn)
        host = parsed.hostname or ""
        port = int(parsed.port or 5432)
    except Exception:
        host, port = "", 5432
    addresses = _resolve_ipv4(host, port) if host else []
    if not addresses:
        failures.append({
            "source": source + "_ipv4",
            "category": "no_ipv4_address",
            "error_type": "AddressResolutionError",
            "hint": "Nenhum endereço IPv4 foi retornado para o host do banco.",
        })
        return None

    for address in addresses:
        try:
            conn = psycopg.connect(dsn, hostaddr=address, **options)
            conn.autocommit = True
            return conn
        except Exception as exc:
            category = _connection_error_category(exc)
            if category == "quota_exceeded":
                raise PersistentStoreError(
                    "O banco permanente do Cime atingiu o limite de uso do Neon.",
                    diagnostic={"reason": "provider_quota_exceeded", "provider": "Neon"},
                    code="CIME_DATABASE_QUOTA_EXCEEDED",
                ) from exc
            failures.append({
                "source": source + "_ipv4",
                "category": category,
                "error_type": type(exc).__name__,
                "hint": _safe_connection_hint(exc),
            })
    return None


def _connect():
    try:
        import psycopg
    except Exception as exc:
        raise PersistentStoreError("O driver PostgreSQL não foi instalado no backend.") from exc

    failures: list[dict[str, str]] = []
    connection_targets: list[tuple[str, str]] = []

    # Prefer direct (non-pooled) Neon endpoints because the store holds a
    # PostgreSQL session advisory lock for the whole request.
    for name in ("POSTGRES_URL_NON_POOLING", "DATABASE_URL_UNPOOLED"):
        value = str(os.getenv(name, "")).strip()
        if value and all(value != existing for _, existing in connection_targets):
            connection_targets.append((name, value))

    for name, dsn in connection_targets:
        conn = _connect_dsn(psycopg, name, dsn, failures)
        if conn is not None:
            return conn

    # Neon also provides individual PG* settings. Use only its unpooled host.
    host = str(os.getenv("PGHOST_UNPOOLED", "")).strip()
    user = str(os.getenv("PGUSER") or os.getenv("POSTGRES_USER") or "").strip()
    password = str(os.getenv("PGPASSWORD") or os.getenv("POSTGRES_PASSWORD") or "")
    database = str(os.getenv("PGDATABASE") or os.getenv("POSTGRES_DATABASE") or "").strip()
    if host and user and password and database:
        port = int(os.getenv("PGPORT", "5432"))
        addresses = _resolve_ipv4(host, port)
        if not addresses:
            failures.append({
                "source": "PGHOST_UNPOOLED",
                "category": "no_ipv4_address",
                "error_type": "AddressResolutionError",
                "hint": "Nenhum endereço IPv4 foi retornado para o host do banco.",
            })
        for address in addresses:
            try:
                conn = psycopg.connect(
                    host=host,
                    hostaddr=address,
                    user=user,
                    password=password,
                    dbname=database,
                    port=port,
                    sslmode="require",
                    connect_timeout=8,
                    application_name="cime-dos-mundos-5.0",
                )
                conn.autocommit = True
                return conn
            except Exception as exc:
                category = _connection_error_category(exc)
                if category == "quota_exceeded":
                    raise PersistentStoreError(
                        "O banco permanente do Cime atingiu o limite de uso do Neon.",
                        diagnostic={"reason": "provider_quota_exceeded", "provider": "Neon"},
                        code="CIME_DATABASE_QUOTA_EXCEEDED",
                    ) from exc
                failures.append({
                    "source": "PGHOST_UNPOOLED_ipv4",
                    "category": category,
                    "error_type": type(exc).__name__,
                    "hint": _safe_connection_hint(exc),
                })

    if not connection_targets and not (host and user and password and database):
        raise PersistentStoreError(
            "A conexão PostgreSQL do Cime não está configurada.",
            diagnostic={"reason": "missing_database_configuration"},
        )

    raise PersistentStoreError(
        "Não foi possível conectar ao banco permanente do Cime.",
        diagnostic={"reason": "connection_failed", "attempts": failures},
    )

def _clear_data_dir() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    for child in DATA_DIR.iterdir():
        try:
            if child.is_dir() and not child.is_symlink():
                shutil.rmtree(child)
            else:
                child.unlink(missing_ok=True)
        except FileNotFoundError:
            pass


def _restore_data_dir(payload: bytes) -> None:
    try:
        with zipfile.ZipFile(io.BytesIO(payload), "r") as archive:
            infos = archive.infolist()
            total = sum(max(0, int(item.file_size)) for item in infos)
            if total > MAX_UNPACKED_BYTES:
                raise PersistentStoreError("O backup permanente excede o limite de restauração.")
            root = DATA_DIR.resolve()
            for item in infos:
                target = (root / item.filename).resolve()
                if target != root and root not in target.parents:
                    raise PersistentStoreError("O backup contém um caminho inválido.")
            _clear_data_dir()
            archive.extractall(root)
    except PersistentStoreError:
        raise
    except Exception as exc:
        raise PersistentStoreError("Não foi possível restaurar os dados permanentes do Cime.") from exc


def _checkpoint_sqlite_files() -> None:
    if not DATA_DIR.exists():
        return
    for path in DATA_DIR.rglob("*.db"):
        if not path.is_file():
            continue
        try:
            with contextlib.closing(sqlite3.connect(str(path), timeout=5)) as db:
                row = db.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()
                if row and int(row[0] or 0) != 0:
                    raise PersistentStoreError("Um banco SQLite está ocupado durante a gravação.")
        except PersistentStoreError:
            raise
        except Exception as exc:
            raise PersistentStoreError("Não foi possível preparar os arquivos do Cime para gravação.") from exc


def _pack_data_dir() -> bytes:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    _checkpoint_sqlite_files()
    buffer = io.BytesIO()
    try:
        files = [
            path for path in sorted(DATA_DIR.rglob("*"))
            if path.is_file() and not path.is_symlink()
            and not path.name.endswith((".db-wal", ".db-shm", ".db-journal"))
        ]
        unpacked_size = sum(path.stat().st_size for path in files)
        if unpacked_size > MAX_UNPACKED_BYTES:
            raise PersistentStoreError("Os dados locais excedem o limite seguro de restauração.")
        with zipfile.ZipFile(
            buffer, mode="w", compression=zipfile.ZIP_DEFLATED, compresslevel=5
        ) as archive:
            for path in files:
                archive.write(path, path.relative_to(DATA_DIR).as_posix())
        return buffer.getvalue()
    except PersistentStoreError:
        raise
    except Exception as exc:
        raise PersistentStoreError("Não foi possível compactar os dados do Cime.") from exc


def check_persistence_status() -> dict:
    """Check Neon connectivity and snapshot metadata without downloading the snapshot."""
    conn = _open_store_connection()
    cursor = conn.cursor()
    try:
        try:
            cursor.execute(
                "SELECT version FROM public.cime_runtime_snapshot WHERE singleton = 1"
            )
            row = cursor.fetchone()
            return {
                "database_connected": True,
                "snapshot_exists": row is not None,
                "snapshot_version": int(row[0]) if row else 0,
            }
        except Exception as exc:
            sqlstate = str(
                getattr(exc, "sqlstate", "") or getattr(exc, "pgcode", "") or ""
            )
            if sqlstate == "42P01":
                return {
                    "database_connected": True,
                    "snapshot_exists": False,
                    "snapshot_version": 0,
                }
            error = _database_error(exc)
            _remember_temporary_failure(error)
            raise error from exc
    finally:
        try:
            cursor.close()
        except Exception:
            pass
        try:
            conn.close()
        except Exception:
            pass


@contextlib.contextmanager
def request_context(write: bool = False) -> Iterator[RequestStore | None]:
    """Acquire the cross-instance lock and hydrate the local SQLite directory."""
    global _LOADED_VERSION, _DATA_DIR_HYDRATED, _TABLE_READY
    if str(os.getenv("CIME_DEPLOYMENT", "")).lower() != "vercel":
        yield None
        return

    with _LOCAL_LOCK:
        started = time.monotonic()
        conn = _open_store_connection()
        cursor = conn.cursor()
        locked = False
        store = None
        metrics = {"operation": "write" if write else "read", "download_bytes": 0, "upload_attempt_bytes": 0, "upload_confirmed_bytes": 0, "download_count": 0, "upload_count": 0}
        try:
            try:
                cursor.execute("SET statement_timeout = '45000ms'")
                cursor.execute("SELECT pg_advisory_lock(%s)", (LOCK_KEY,))
                locked = True
                if not _TABLE_READY:
                    cursor.execute(TABLE_SQL)
                    _TABLE_READY = True
                # Read the small version field first. The snapshot can contain
                # the entire user library and media, so downloading its BYTEA on
                # every request wastes Neon network-transfer quota.
                cursor.execute(
                    "SELECT version FROM public.cime_runtime_snapshot WHERE singleton = 1"
                )
                row = cursor.fetchone()
                if row:
                    remote_version = int(row[0])
                    exists = True
                    # Rehydrate only on a cold instance or after another request
                    # has committed a newer snapshot.
                    if (
                        _LOADED_VERSION != remote_version
                        or not _DATA_DIR_HYDRATED
                        or not DATA_DIR.exists()
                    ):
                        cursor.execute(
                            "SELECT payload FROM public.cime_runtime_snapshot WHERE singleton = 1"
                        )
                        payload_row = cursor.fetchone()
                        if payload_row is None:
                            raise PersistentStoreError(
                                "O snapshot permanente do Cime mudou durante a leitura."
                            )
                        payload = bytes(payload_row[0])
                        metrics["download_count"] += 1
                        metrics["download_bytes"] += len(payload)
                        _restore_data_dir(payload)
                        _DATA_DIR_HYDRATED = True
                    _LOADED_VERSION = remote_version
                else:
                    _LOADED_VERSION = 0
                    remote_version = 0
                    exists = False
            except PersistentStoreError:
                raise
            except Exception as exc:
                error = _database_error(exc)
                _remember_temporary_failure(error)
                raise error from exc

            store = RequestStore(conn, cursor, write, remote_version, exists)
            store.metrics.update(metrics)
            yield store
        finally:
            if store is not None:
                metrics = store.metrics
            metrics["elapsed_ms"] = round((time.monotonic() - started) * 1000)
            _transfer_log(metrics)
            if locked:
                try:
                    cursor.execute("SELECT pg_advisory_unlock(%s)", (LOCK_KEY,))
                except Exception:
                    pass
            try:
                cursor.close()
            except Exception:
                pass
            try:
                conn.close()
            except Exception:
                pass
