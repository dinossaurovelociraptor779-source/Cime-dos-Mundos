import io
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from cime_recognition_media import prepare_recognition_media
from cime_request_policy import is_write_request


class RecognitionMediaTests(unittest.TestCase):
    def test_transient_identification_does_not_write_media(self):
        with tempfile.TemporaryDirectory() as directory:
            self.assertIsNone(prepare_recognition_media(b"image", ".jpg", directory, False))
            self.assertEqual(list(Path(directory).iterdir()), [])
            name = prepare_recognition_media(b"image", ".jpg", directory, True)
            self.assertEqual((Path(directory) / name).read_bytes(), b"image")

    def test_request_policy_distinguishes_recognition_and_upload(self):
        self.assertFalse(is_write_request("do_POST", "/api/vision/identify"))
        self.assertTrue(is_write_request("do_POST", "/api/upload"))
        self.assertTrue(is_write_request("do_POST", "/api/titles"))

    def test_handler_keeps_old_upload_but_not_identification(self):
        import server_legacy as legacy
        with tempfile.TemporaryDirectory() as directory, \
             patch.object(legacy, "MEDIA", directory), \
             patch.object(legacy, "inspect_uploaded_image", return_value={}), \
             patch.object(legacy, "read_image_anchor_text", side_effect=RuntimeError("stop")):
            for route, expected_files in [("/api/vision/identify", 0), ("/api/upload", 1)]:
                handler = legacy.Handler.__new__(legacy.Handler)
                handler.path = route
                handler.headers = {}
                handler.read_body = lambda: b"image"
                handler.send_json = Mock()
                handler.do_POST()
                self.assertEqual(len(list(Path(directory).iterdir())), expected_files)
                handler.send_json.assert_called()


if __name__ == "__main__":
    unittest.main()
