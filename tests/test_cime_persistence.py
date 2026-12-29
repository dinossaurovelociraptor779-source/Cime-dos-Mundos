import contextlib
import io
import sqlite3
import zipfile
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import cime_persistent_store as store
from cime_request_policy import is_write_request


class FakeCursor:
    def __init__(self, db):
        self.db = db
        self.row = None

    def execute(self, sql, params=None):
        self.db.queries.append((sql.strip(), params))
        if self.db.failure and self.db.failure in sql:
            raise RuntimeError("Your project has exceeded the quota for data transfer")
        if "SELECT version" in sql:
            self.row = (self.db.version,) if self.db.version is not None else None
        elif "SELECT payload" in sql:
            self.row = (self.db.payload,)
        elif "INSERT INTO" in sql:
            self.row = ((self.db.version or 0) + 1,)
        else:
            self.row = None

    def fetchone(self):
        return self.row

    def close(self):
        pass


class FakeConnection:
    def __init__(self, version=7, payload=b"zip-data", failure=None):
        self.version, self.payload, self.failure = version, payload, failure
        self.queries = []

    def cursor(self):
        return FakeCursor(self)

    def close(self):
        pass


class FakeHandler:
    def __init__(self):
        self.wfile = io.BytesIO()
        self.statuses = []
        self.headers = []
        self.ended = 0
        self._headers_buffer = []

    def send_response(self, status):
        self.statuses.append(status)

    def send_header(self, *args):
        self.headers.append(args)

    def end_headers(self):
        self.ended += 1


class PersistenceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.stack = contextlib.ExitStack()
        self.addCleanup(self.stack.close)
        self.stack.enter_context(patch.object(store, "DATA_DIR", Path(self.tmp.name)))
        self.stack.enter_context(patch.dict(os.environ, {"CIME_DEPLOYMENT": "vercel"}))
        for name, value in [("_LOADED_VERSION", None), ("_DATA_DIR_HYDRATED", False),
                            ("_TABLE_READY", False), ("_DB_RETRY_AT", 0.0),
                            ("_DB_RETRY_ERROR", None)]:
            self.stack.enter_context(patch.object(store, name, value))
        self.stack.enter_context(patch.object(store, "_transfer_log"))

    def test_readonly_posts_and_writes(self):
        for path in ("/api/anime/catalog-batch", "/api/anime/search", "/api/vision/analyze"):
            self.assertFalse(is_write_request("do_POST", path))
        self.assertTrue(is_write_request("do_POST", "/api/titles"))
        self.assertTrue(is_write_request("do_GET", "/api/library/enrich"))
        self.assertFalse(is_write_request("do_GET", "/api/titles"))
        self.assertTrue(is_write_request("do_PATCH", "/api/unknown"))

    def test_cold_warm_and_new_version(self):
        db = FakeConnection()
        with patch.object(store, "_connect", return_value=db), patch.object(store, "_restore_data_dir") as restore:
            with store.request_context() as first:
                self.assertEqual(first.metrics["download_bytes"], len(db.payload))
            with store.request_context() as warm:
                self.assertEqual(warm.metrics["download_count"], 0)
            db.version = 8
            with store.request_context() as changed:
                self.assertEqual(changed.metrics["download_count"], 1)
            self.assertEqual(restore.call_count, 2)
        self.assertEqual(sum("SELECT payload" in q for q, _ in db.queries), 2)
        self.assertEqual(sum("CREATE TABLE" in q for q, _ in db.queries), 1)

    def test_unchanged_write_does_not_upload(self):
        db = FakeConnection()
        with patch.object(store, "_connect", return_value=db), patch.object(store, "_restore_data_dir"), \
             patch.object(store, "_pack_data_dir") as pack:
            with store.request_context(write=True) as request:
                request.save()
                self.assertEqual(request.metrics["upload_count"], 0)
            pack.assert_not_called()

    def test_changed_write_records_payload(self):
        db = FakeConnection()
        with patch.object(store, "_connect", return_value=db), patch.object(store, "_restore_data_dir"), \
             patch.object(store, "_pack_data_dir", return_value=b"new-zip"):
            with store.request_context(write=True) as request:
                (store.DATA_DIR / "example.db").write_bytes(b"changed")
                self.assertEqual(request.save(), 8)
                self.assertEqual(request.metrics["upload_attempt_bytes"], 7)
                self.assertEqual(request.metrics["upload_confirmed_bytes"], 7)

    def test_real_zip_preserves_large_library_and_media(self):
        db_path = store.DATA_DIR / "library.db"
        with contextlib.closing(sqlite3.connect(db_path)) as connection:
            connection.execute("CREATE TABLE titles (id INTEGER PRIMARY KEY, rating REAL, progress INTEGER, favorite INTEGER, seasons TEXT, notes TEXT)")
            connection.executemany("INSERT INTO titles VALUES (?, ?, ?, ?, ?, ?)", [
                (i, 8.4, 6, i % 2, '[{"rating":9}]', "observação") for i in range(750)
            ])
            connection.commit()
        media = store.DATA_DIR / "users_media" / "cover.bin"
        media.parent.mkdir()
        media.write_bytes(bytes(range(256)) * 20)
        before = store._pack_data_dir()
        with contextlib.closing(sqlite3.connect(db_path)) as connection:
            connection.execute("UPDATE titles SET rating = 9.1 WHERE id = 1")
            connection.commit()
        after = store._pack_data_dir()
        self.assertNotEqual(before, after)
        with zipfile.ZipFile(io.BytesIO(after)) as archive:
            self.assertIn("library.db", archive.namelist())
            self.assertEqual(archive.read("users_media/cover.bin"), media.read_bytes())
            self.assertTrue(archive.read("library.db").startswith(b"SQLite format 3"))
        with contextlib.closing(sqlite3.connect(db_path)) as connection:
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM titles").fetchone()[0], 750)
            self.assertEqual(connection.execute("SELECT rating FROM titles WHERE id=1").fetchone()[0], 9.1)

    def test_quota_and_cooldown_then_recovery(self):
        failure = store.PersistentStoreError("Quota", code="CIME_DATABASE_QUOTA_EXCEEDED")
        with patch.object(store, "_connect", side_effect=[failure, FakeConnection()]) as connect:
            for _ in range(2):
                with self.assertRaises(store.PersistentStoreError) as caught:
                    with store.request_context():
                        self.fail("An unavailable database must not be used")
                self.assertEqual(caught.exception.code, "CIME_DATABASE_QUOTA_EXCEEDED")
            self.assertEqual(connect.call_count, 1)
            store._DB_RETRY_AT = 0
            with patch.object(store, "_restore_data_dir"):
                with store.request_context() as request:
                    self.assertTrue(request.snapshot_exists)
            self.assertEqual(connect.call_count, 2)

    def test_query_quota_is_not_an_empty_library(self):
        db = FakeConnection(failure="SELECT payload")
        with patch.object(store, "_connect", return_value=db):
            with self.assertRaises(store.PersistentStoreError) as caught:
                with store.request_context():
                    self.fail("A failed download must not be treated as empty")
            self.assertEqual(caught.exception.code, "CIME_DATABASE_QUOTA_EXCEEDED")

    def test_failed_save_never_reports_success(self):
        request = store.RequestStore(None, None, True, 7, True)
        handler = FakeHandler()
        body = handler.wfile
        request.attach_response(handler)
        failure = store.PersistentStoreError("Quota", code="CIME_DATABASE_QUOTA_EXCEEDED")
        with patch.object(request, "save", side_effect=failure):
            handler.send_response(200)
            handler.end_headers()
        self.assertEqual(handler.statuses[-1], 503)
        self.assertIn(b"CIME_DATABASE_QUOTA_EXCEEDED", body.getvalue())
        self.assertFalse(store._DATA_DIR_HYDRATED)

    def test_failed_request_does_not_save_partial_changes(self):
        request = store.RequestStore(None, None, True, 7, True)
        handler = FakeHandler()
        request.attach_response(handler)
        (store.DATA_DIR / "example.db").write_bytes(b"partial")
        with patch.object(request, "save") as save:
            handler.send_response(400)
            handler.end_headers()
            save.assert_not_called()
        self.assertFalse(store._DATA_DIR_HYDRATED)


if __name__ == "__main__":
    unittest.main()
