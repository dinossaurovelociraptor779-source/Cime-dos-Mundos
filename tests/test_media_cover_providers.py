import io
import json
import unittest
import tempfile
from pathlib import Path
from unittest.mock import patch

from PIL import Image

import server_legacy as legacy
import server_v5


class FakeResponse:
    def __init__(self, payload, status_code=200):
        self.payload = payload
        self.status_code = status_code
        self.ok = 200 <= status_code < 400

    def json(self):
        return self.payload


def image_bytes(size, color=(30, 50, 80)):
    image = Image.new("RGB", size, color)
    output = io.BytesIO()
    image.save(output, format="PNG")
    return output.getvalue()


class ImageRouteRegressionTests(unittest.TestCase):
    def test_trace_moe_is_reserved_for_landscape_screenshots(self):
        self.assertTrue(legacy.is_trace_moe_screenshot_candidate(image_bytes((1280, 720))))
        self.assertTrue(legacy.is_trace_moe_screenshot_candidate(image_bytes((800, 600))))
        self.assertFalse(legacy.is_trace_moe_screenshot_candidate(image_bytes((600, 900))))
        self.assertFalse(legacy.is_trace_moe_screenshot_candidate(image_bytes((800, 800))))
        self.assertFalse(legacy.is_trace_moe_screenshot_candidate(image_bytes((200, 120))))

    def test_invalid_image_is_not_sent_to_scene_search(self):
        self.assertFalse(legacy.is_trace_moe_screenshot_candidate(b"not-an-image"))


class StreamingHistoryImportRegressionTests(unittest.TestCase):
    def test_netflix_and_tomato_import_two_seasons_into_one_title(self):
        old_db,old_media=legacy.DB,legacy.MEDIA
        with tempfile.TemporaryDirectory() as temp:
            try:
                legacy.DB=Path(temp)/"streaming-test.db"
                legacy.MEDIA=Path(temp)/"media"
                legacy.MEDIA.mkdir(parents=True,exist_ok=True)
                legacy.init_db()
                for source in ("netflix","tomato"):
                    entries=[
                        {"title":"Arcane: Season 1","watched_at":"2024-01-02T20:00:00","profile":"Miguel"},
                        {"title":"Arcane: Season 2","watched_at":"2025-11-10T20:00:00","profile":"Miguel"},
                    ]
                    result=legacy.import_external_history(source,entries)
                    self.assertEqual(result["imported"],2)
                    self.assertEqual(result["created"],1)
                    rows=legacy.all_titles()
                    row=next(x for x in rows if x["name"]=="Arcane")
                    seasons=json.loads(row["seasons_json"])
                    self.assertEqual([int(x["season"]) for x in seasons],[1,2])
                    history=legacy.search_user_recognition_catalog("Arcane",8)
                    self.assertTrue(history)
                    self.assertIn("Histórico "+source.capitalize(),history[0]["source"])
                    conn=legacy.db()
                    count=conn.execute("SELECT COUNT(*) FROM imported_history WHERE source=?",(source,)).fetchone()[0]
                    conn.close()
                    self.assertEqual(count,2)
                    # Isola cada origem para que a segunda rodada prove seu próprio vínculo.
                    conn=legacy.db()
                    conn.execute("DELETE FROM imported_history WHERE source=?",(source,))
                    conn.execute("DELETE FROM titles")
                    conn.execute("DELETE FROM watch_history")
                    conn.commit()
                    conn.close()
                    legacy.invalidate_library_cache()
                    legacy.init_db()
            finally:
                legacy.DB,legacy.MEDIA=old_db,old_media


class PublicCoverProviderTests(unittest.TestCase):
    def setUp(self):
        self.old_tmdb_token = legacy.TMDB_TOKEN

    def tearDown(self):
        legacy.TMDB_TOKEN = self.old_tmdb_token

    @patch.object(legacy, "translate_synopsis", side_effect=lambda value: value)
    @patch.object(legacy.requests, "get")
    def test_kitsu_returns_anime_poster_without_api_key(self, mocked_get, _translate):
        mocked_get.return_value = FakeResponse({
            "data": [{
                "id": "cowboy-bebop",
                "attributes": {
                    "titles": {"canonical": "Cowboy Bebop", "en": "Cowboy Bebop"},
                    "posterImage": {"large": "https://media.kitsu.io/covers/cowboy-bebop.jpg"},
                    "startDate": "1998-04-03",
                    "episodeCount": 26,
                    "averageRating": "85.5",
                    "episodeLength": 24,
                },
            }]
        })
        result = legacy.kitsu_search("Cowboy Bebop")
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]["source"], "Kitsu")
        self.assertEqual(result[0]["cover"], "https://media.kitsu.io/covers/cowboy-bebop.jpg")
        self.assertEqual(result[0]["episodes"], 26)

    @patch.object(legacy.requests, "post")
    def test_anilist_returns_anime_poster(self, mocked_post):
        mocked_post.return_value = FakeResponse({
            "data": {"Page": {"media": [{
                "id": 1,
                "title": {"romaji": "Cowboy Bebop", "english": "Cowboy Bebop", "native": "カウボーイビバップ"},
                "coverImage": {"large": "https://s4.anilist.co/file/anilistcdn/media/anime/cover/large/test.jpg"},
                "episodes": 26,
                "format": "TV",
                "averageScore": 86,
                "genres": ["Action", "Sci-Fi"],
            }]}}
        })
        result = legacy.anilist_search("Cowboy Bebop", translate=False)
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]["source"], "AniList")
        self.assertTrue(result[0]["cover"].endswith("/test.jpg"))

    @patch.object(legacy, "translate_synopsis", side_effect=lambda value: value)
    @patch.object(legacy.requests, "get")
    def test_tvmaze_returns_series_poster(self, mocked_get, _translate):
        mocked_get.return_value = FakeResponse([{
            "show": {
                "id": 169,
                "name": "Breaking Bad",
                "image": {"original": "https://static.tvmaze.com/uploads/images/original/test.jpg"},
                "premiered": "2008-01-20",
                "status": "Ended",
                "rating": {"average": 9.2},
                "genres": ["Drama"],
            }
        }])
        result = legacy.tvmaze_search("Breaking Bad")
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]["source"], "TVMaze")
        self.assertTrue(result[0]["cover"].endswith("/test.jpg"))

    @patch.object(legacy.requests, "get")
    def test_tmdb_returns_movie_poster_when_token_is_configured(self, mocked_get):
        legacy.TMDB_TOKEN = "test-token"
        mocked_get.return_value = FakeResponse({"results": [{
            "id": 42,
            "title": "Your Name.",
            "original_title": "Kimi no Na wa.",
            "release_date": "2016-08-26",
            "poster_path": "/your-name.jpg",
            "vote_average": 8.4,
            "overview": "A body-swapping story.",
        }]})
        result = legacy.tmdb_search("Your Name", "movie")
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]["source"], "TMDB")
        self.assertEqual(result[0]["cover"], "https://image.tmdb.org/t/p/w780/your-name.jpg")

    @patch.object(legacy, "anilist_search", return_value=[])
    @patch.object(legacy, "kitsu_search", return_value=[])
    @patch.object(legacy, "cache_put")
    @patch.object(legacy, "cache_get", return_value=None)
    @patch.object(legacy, "jikan_request")
    def test_jikan_search_returns_anime_poster(self, mocked_jikan, _cache_get, _cache_put, _kitsu, _anilist):
        mocked_jikan.return_value = {"data": [{
            "mal_id": 32281,
            "title": "Kimi no Na wa.",
            "title_english": "Your Name.",
            "title_japanese": "君の名は。",
            "images": {"jpg": {"large_image_url": "https://cdn.myanimelist.net/images/anime/5/87048l.jpg"}},
            "episodes": 1,
            "score": 8.8,
            "year": 2016,
            "type": "Movie",
        }]}
        results, best = legacy.smart_search_title("Your Name.", category_hint="Anime", fast_mode=False)
        self.assertTrue(results)
        self.assertEqual(best["source"], "Jikan")
        self.assertTrue(best["cover"].endswith("87048l.jpg"))


class CatalogMetadataPersistenceTests(unittest.TestCase):
    def test_enrichment_fills_release_data_seasons_and_ids_but_preserves_user_fields(self):
        old_db,old_media=legacy.DB,legacy.MEDIA
        with tempfile.TemporaryDirectory() as temp:
            try:
                legacy.DB=Path(temp)/"metadata-test.db"
                legacy.MEDIA=Path(temp)/"media"
                legacy.MEDIA.mkdir(parents=True,exist_ok=True)
                legacy.invalidate_library_cache()
                legacy.init_db()
                row=legacy.add_title({
                    "name":"Arcane","category":"Série","status":"Assistindo",
                    "rating":9.1,"notes":"Minha avaliação pessoal","favorite":1,
                    "current_episode":3,"current_season":1,"total_seasons":1,
                    "episodes":9,
                    "seasons_json":[{"season":1,"name":"Arcane","episodes":9,"status":"Assistindo","current_episode":3}],
                })
                metadata={
                    "id":"tmdb:42","title":"Arcane","title_english":"Arcane",
                    "title_romaji":"Arcane","title_japanese":"",
                    "source":"TMDB","category":"Série","_match_score":99,
                    "cover":"https://image.tmdb.org/t/p/w780/arcane.jpg",
                    "banner":"https://image.tmdb.org/t/p/w1280/arcane-banner.jpg",
                    "year":2021,"duration":"40 min por episódio",
                    "release_status":"Ended","release_date":"2021-11-06",
                    "synopsis":"Official synopsis","synopsis_pt":"Sinopse oficial",
                    "genres":["Drama","Animação"],"episodes":9,"total_seasons":2,
                    "external_ids":{"tmdb":"42","imdb_id":"tt111"},
                    "seasons":[
                        {"season":1,"name":"Season 1","episodes":9,"cover":"https://image.tmdb.org/t/p/w780/arcane-s1.jpg"},
                        {"season":2,"name":"Season 2","episodes":9,"cover":"https://image.tmdb.org/t/p/w780/arcane-s2.jpg"},
                    ],
                }
                with patch.object(legacy,"smart_search_title",return_value=([metadata],metadata)), \
                     patch.object(server_v5,"_deep_verify_candidate",side_effect=lambda item,diag:item), \
                     patch.object(server_v5,"_refresh_season_covers",return_value=([],False)):
                    result=server_v5._safe_enrich_title(row)

                saved=legacy.get_title(row["id"])
                self.assertTrue(result["changed"])
                self.assertEqual(saved["title_english"],"Arcane")
                self.assertEqual(saved["year"],2021)
                self.assertEqual(saved["duration"],"40 min por episódio")
                self.assertEqual(saved["release_status"],"Ended")
                self.assertEqual(saved["release_date"],"2021-11-06")
                self.assertTrue(saved["banner"].endswith("arcane-banner.jpg"))
                self.assertEqual(json.loads(saved["external_ids"])["imdb_id"],"tt111")
                seasons=json.loads(saved["seasons_json"])
                self.assertEqual([int(x["season"]) for x in seasons],[1,2])
                self.assertEqual(seasons[0]["current_episode"],3)
                self.assertEqual(seasons[0]["status"],"Assistindo")
                self.assertEqual(saved["rating"],9.1)
                self.assertEqual(saved["notes"],"Minha avaliação pessoal")
                self.assertEqual(saved["favorite"],1)
                self.assertEqual(saved["current_episode"],3)
            finally:
                legacy.DB,legacy.MEDIA=old_db,old_media
                legacy.invalidate_library_cache()


class StreamingCatalogBatchTests(unittest.TestCase):
    def test_crunchyroll_catalog_queries_run_as_anime_and_keep_multiple_matches(self):
        calls=[]
        def fake_search(title, aliases=None, category_hint="", diagnostics=None, fast_mode=False):
            calls.append((title,category_hint,fast_mode))
            if title=="broken title":
                raise RuntimeError("provider temporarily unavailable")
            item={"id":title.lower().replace(" ","-"),"title":title,"title_english":title,
                  "category":"Anime","source":"AniList","_match_score":91,"cover":"https://example.test/"+title.replace(" ","-")+".jpg"}
            return [item],item
        with patch.object(legacy,"smart_search_title",side_effect=fake_search):
            result=legacy.search_catalog_candidates(
                ["Demon Slayer","One Piece","broken title","Demon Slayer"],"crunchyroll"
            )
        self.assertEqual(result["processed"],3)
        self.assertEqual(set(result["matched_queries"]),{"Demon Slayer","One Piece"})
        self.assertEqual({x["title"] for x in result["results"]},{"Demon Slayer","One Piece"})
        self.assertEqual(len(result["errors"]),1)
        self.assertTrue(all(category=="Anime" and fast for _,category,fast in calls))

    def test_catalog_batch_never_confirms_local_placeholder_only(self):
        def fake_search(title, aliases=None, category_hint="", diagnostics=None, fast_mode=False):
            item={"id":"local:unmatched","title":title,"category":"Anime",
                  "source":"Reconhecimento local","_match_score":100}
            return [item],item
        with patch.object(legacy,"smart_search_title",side_effect=fake_search):
            result=legacy.search_catalog_candidates(["Unmatched New Title"],"crunchyroll")
        self.assertEqual(result["results"],[])
        self.assertEqual(result["matched_queries"],[])
        self.assertEqual(result["unmatched_queries"],["Unmatched New Title"])

    def test_netflix_catalog_uses_mixed_movie_and_series_hint(self):
        calls=[]
        def fake_search(title, aliases=None, category_hint="", diagnostics=None, fast_mode=False):
            calls.append((category_hint,fast_mode))
            item={"id":"tmdb:1","title":title,"category":"Série","source":"TVMaze","_match_score":90}
            return [item],item
        with patch.object(legacy,"smart_search_title",side_effect=fake_search):
            result=legacy.search_catalog_candidates(["Arcane"],"netflix")
        self.assertEqual(result["matched_queries"],["Arcane"])
        self.assertEqual(calls,[("Filme/Série",True)])

    def test_kitsu_fast_lookup_skips_synopsis_translation(self):
        response=FakeResponse({"data":[{
            "id":"fast-anime","attributes":{
                "titles":{"canonical":"Fast Anime","en":"Fast Anime"},
                "posterImage":{"large":"https://example.test/fast.jpg"},
                "synopsis":"Original synopsis"
            }
        }]})
        with patch.object(legacy.requests,"get",return_value=response), \
             patch.object(legacy,"translate_synopsis",side_effect=AssertionError("must not translate in fast scan")):
            result=legacy.kitsu_search("Fast Anime",translate=False)
        self.assertEqual(result[0]["synopsis_pt"],"Original synopsis")


class SeasonCoverRegressionTests(unittest.TestCase):
    @patch.object(legacy, "cache_put")
    @patch.object(legacy, "cache_get", return_value=None)
    @patch.object(legacy, "jikan_request")
    @patch.object(legacy, "anilist_search")
    @patch.object(legacy, "kitsu_search")
    def test_smart_search_falls_back_to_anilist_and_kitsu_when_jikan_has_no_poster(
        self, mocked_kitsu, mocked_anilist, mocked_jikan, _cache_get, _cache_put
    ):
        mocked_jikan.return_value = {
            "data": [{
                "mal_id": 1,
                "title": "Cowboy Bebop",
                "title_english": "Cowboy Bebop",
                "title_japanese": "カウボーイビバップ",
                "images": {},
                "episodes": 26,
                "score": 8.7,
                "year": 1998,
                "type": "TV",
            }]
        }
        mocked_anilist.return_value = [{
            "id": 2,
            "title": "Cowboy Bebop",
            "title_english": "Cowboy Bebop",
            "cover": "https://s4.anilist.co/cowboy-bebop.jpg",
            "category": "Anime",
            "source": "AniList",
        }]
        mocked_kitsu.return_value = [{
            "id": "cowboy-bebop",
            "title": "Cowboy Bebop",
            "title_english": "Cowboy Bebop",
            "cover": "https://media.kitsu.io/cowboy-bebop.jpg",
            "category": "Anime",
            "source": "Kitsu",
        }]

        results, best = legacy.smart_search_title(
            "Cowboy Bebop", category_hint="Anime", fast_mode=True
        )
        self.assertEqual(len(results), 1)
        self.assertIn("AniList", best.get("sources", []))
        self.assertIn("Kitsu", best.get("sources", []))
        self.assertTrue(best.get("cover"))
        mocked_anilist.assert_called_once()
        mocked_kitsu.assert_called_once()

    def test_missing_covers_are_requested_for_each_known_season(self):
        row = {
            "name": "Cime Test Anime",
            "category": "Anime",
            "seasons_json": json.dumps([
                {"season": 1, "name": "Cime Test Anime", "cover": ""},
                {"season": 2, "name": "Cime Test Anime", "cover": ""},
            ]),
        }

        def fake_search(query, aliases=None, category_hint="", diagnostics=None, fast_mode=False):
            season = 2 if "Season 2" in query else 1
            return [], {
                "title": "Cime Test Anime Season " + str(season),
                "source": "Jikan",
                "cover": "https://cdn.myanimelist.net/season-" + str(season) + ".jpg",
                "_match_score": 95,
            }

        with patch.object(legacy, "smart_search_title", side_effect=fake_search):
            seasons, changed = server_v5._refresh_season_covers(
                row,
                {"title": "Cime Test Anime", "source": "Jikan"},
                [],
            )

        self.assertTrue(changed)
        self.assertEqual(seasons[0]["cover"], "https://cdn.myanimelist.net/season-1.jpg")
        self.assertEqual(seasons[1]["cover"], "https://cdn.myanimelist.net/season-2.jpg")


if __name__ == "__main__":
    unittest.main()
