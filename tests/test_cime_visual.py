import os
import tempfile
import unittest
from unittest.mock import patch, Mock

from cime_visual_web import catalog_candidate, web_visual_candidates


class VisualWebTests(unittest.TestCase):
    def test_catalog_urls(self):
        anime = catalog_candidate({"url": "https://myanimelist.net/anime/20/Naruto"})
        self.assertEqual(anime["title"], "Naruto")
        self.assertEqual(anime["category"], "Anime")
        series = catalog_candidate({"url": "https://www.themoviedb.org/tv/1399-game-of-thrones"})
        self.assertEqual(series["title"], "game of thrones")
        self.assertEqual(series["category"], "Série")
        self.assertIsNone(catalog_candidate({"url": "https://example.com/tv/1399-game-of-thrones"}))

    @patch("cime_visual_web.requests.post")
    def test_web_detection_prefers_full_matches(self, post):
        response = Mock()
        response.json.return_value = {"responses": [{"webDetection": {"pagesWithMatchingImages": [
            {"url": "https://myanimelist.net/anime/21/One_Piece", "partialMatchingImages": [{}]},
            {"url": "https://myanimelist.net/anime/20/Naruto", "fullMatchingImages": [{}]},
        ]}}]}
        post.return_value = response
        candidates = web_visual_candidates(b"image", "test-key")
        self.assertEqual(candidates[0]["title"], "Naruto")
        self.assertTrue(candidates[0]["full_match"])
        self.assertFalse(candidates[1]["full_match"])

    @patch("cime_visual_web.requests.post")
    def test_disabled_provider_does_not_call_network(self, post):
        self.assertEqual(web_visual_candidates(b"image", ""), [])
        post.assert_not_called()


class RuntimeCacheTests(unittest.TestCase):
    def test_cache_copies_values_and_expires(self):
        with tempfile.TemporaryDirectory() as directory:
            with patch.dict(os.environ, {"CIME_DATA_DIR": directory}):
                import server_legacy as legacy
            legacy._recognition_cache_put("test-key", {"titles": ["Naruto"]})
            result = legacy._recognition_cache_get("test-key", 60)
            result["titles"].append("Other")
            self.assertEqual(legacy._recognition_cache_get("test-key", 60), {"titles": ["Naruto"]})
            self.assertIsNone(legacy._recognition_cache_get("test-key", 0))

    def test_exact_ocr_identity(self):
        with tempfile.TemporaryDirectory() as directory:
            with patch.dict(os.environ, {"CIME_DATA_DIR": directory}):
                import server_legacy as legacy
            self.assertEqual(legacy.exact_ocr_identity("Naruto"), "Naruto")
            self.assertEqual(legacy.exact_ocr_identity("uma cena com Naruto e outras pessoas"), "")


if __name__ == "__main__":
    unittest.main()
