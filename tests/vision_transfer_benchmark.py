"""Compare snapshot payloads for a synthetic image recognition. No Neon connection."""
import json
import random
import shutil
import sqlite3
import tempfile
import sys
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import cime_persistent_store as store
from cime_recognition_media import prepare_recognition_media


class RecordingCursor:
    def __init__(self):
        self.payloads = []

    def execute(self, sql, params=None):
        if "INSERT INTO" in sql:
            self.payloads.append(params[0])

    def fetchone(self):
        return (2,)


def main():
    with tempfile.TemporaryDirectory() as root:
        root = Path(root)
        baseline = root / "baseline"
        baseline.mkdir()
        with sqlite3.connect(baseline / "library.db") as db:
            db.execute("CREATE TABLE titles (id INTEGER PRIMARY KEY, name TEXT, rating REAL)")
            db.executemany("INSERT INTO titles VALUES (?, ?, ?)",
                           [(i, f"Título sintético {i}", 8.4) for i in range(750)])
        db.close()
        media = baseline / "users_media"
        media.mkdir()
        rng = random.Random(42)
        (media / "existing.bin").write_bytes(rng.randbytes(128 * 1024))
        image = rng.randbytes(256 * 1024)
        results = {}
        for label, persist in [("upload_antigo", True), ("identificacao_nova", False)]:
            directory = root / label
            shutil.copytree(baseline, directory)
            cursor = RecordingCursor()
            with patch.object(store, "DATA_DIR", directory):
                request = store.RequestStore(None, cursor, True, 1, True)
                prepare_recognition_media(image, ".jpg", directory / "users_media", persist)
                request.save()
                results[label] = {
                    "snapshot_uploads": len(cursor.payloads),
                    "snapshot_payload_bytes": sum(map(len, cursor.payloads)),
                }
        assert results["upload_antigo"]["snapshot_uploads"] == 1
        assert results["identificacao_nova"]["snapshot_uploads"] == 0
        print(json.dumps(results, ensure_ascii=False))


if __name__ == "__main__":
    main()
