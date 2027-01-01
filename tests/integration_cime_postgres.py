"""Verifica o armazenamento com PostgreSQL descartável e dados sintéticos."""
import json
import os
import tempfile
import sys
import unittest
from pathlib import Path
from urllib.parse import urlsplit

dsn = os.environ.get("CIME_TEST_POSTGRES_DSN", "")
parsed = urlsplit(dsn)
if parsed.hostname not in {"127.0.0.1", "localhost"} or parsed.path != "/cime_test":
    raise SystemExit("Informe apenas o PostgreSQL local descartável cime_test.")

os.environ["POSTGRES_URL_NON_POOLING"] = dsn
os.environ["CIME_DEPLOYMENT"] = "vercel"
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import cime_persistent_store as store


class PostgresIntegration(unittest.TestCase):
    def test_snapshot_round_trip(self):
        with tempfile.TemporaryDirectory(prefix="cime-integration-") as root:
            root = Path(root)
            store.DATA_DIR = root / "instance_a"
            store.DATA_DIR.mkdir()
            store._LOADED_VERSION = None
            store._DATA_DIR_HYDRATED = False
            store._TABLE_READY = False
            library = [{"titulo": "Obra de teste", "nota": 8.5, "progresso": 4}]
            with store.request_context(write=True) as request:
                self.assertFalse(request.snapshot_exists)
                (store.DATA_DIR / "biblioteca.json").write_text(
                    json.dumps(library), encoding="utf-8"
                )
                (store.DATA_DIR / "capa.bin").write_bytes(b"synthetic-cover")
                self.assertEqual(request.save(), 1)

            with store.request_context(write=True) as request:
                self.assertEqual(request.save(), 1)
                self.assertEqual(request.metrics["upload_count"], 0)

            store.DATA_DIR = root / "instance_b"
            store._LOADED_VERSION = None
            store._DATA_DIR_HYDRATED = False
            store._TABLE_READY = False
            with store.request_context(write=True) as request:
                self.assertEqual(request.version, 1)
                self.assertEqual(request.metrics["download_count"], 1)
                self.assertEqual(json.loads((store.DATA_DIR / "biblioteca.json").read_text(encoding="utf-8")), library)
                self.assertEqual((store.DATA_DIR / "capa.bin").read_bytes(), b"synthetic-cover")
                library[0]["progresso"] = 5
                (store.DATA_DIR / "biblioteca.json").write_text(json.dumps(library), encoding="utf-8")
                self.assertEqual(request.save(), 2)

            store.DATA_DIR = root / "instance_c"
            store._LOADED_VERSION = None
            store._DATA_DIR_HYDRATED = False
            with store.request_context() as request:
                self.assertEqual(request.version, 2)
                self.assertEqual(json.loads((store.DATA_DIR / "biblioteca.json").read_text(encoding="utf-8")), library)
            self.assertTrue(store.check_persistence_status()["snapshot_exists"])


if __name__ == "__main__":
    unittest.main()
