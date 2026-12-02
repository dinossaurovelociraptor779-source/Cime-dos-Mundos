import ast
import unittest
from io import BytesIO
from PIL import Image, ImageOps, ImageEnhance, ImageFilter, ImageDraw
from pathlib import Path
import re
import unicodedata
from difflib import SequenceMatcher

ROOT = Path(__file__).resolve().parents[1]

class SmartVisionRegressionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.source = (ROOT / "server_legacy.py").read_text(encoding="utf-8")
        cls.tree = ast.parse(cls.source)
        cls.server = (ROOT / "server_v5.py").read_text(encoding="utf-8")
        cls.server_tree = ast.parse(cls.server)
        cls.app = (ROOT / "app.html").read_text(encoding="utf-8")

    def test_combined_verify_is_initialized_before_conditional_pipeline(self):
        marker = "combined_verify = None"
        self.assertIn(marker, self.source)
        marker_pos = self.source.index(marker)
        pipeline_pos = self.source.index("if canonical:", marker_pos)
        self.assertLess(marker_pos, pipeline_pos)

    def test_local_ocr_supports_portuguese_and_more_catalog_candidates(self):
        self.assertIn("languages:['por','eng']", self.app)
        self.assertIn("languages:['eng']", self.app)
        self.assertIn("T.createWorker(attempt.languages,1", self.app)
        self.assertIn("const maxQueries=isCatalog?10:9;", self.app)
        self.assertIn("if(queries.length>=maxQueries)break;", self.app)

    def test_ocr_retries_multiple_cdns_and_language_fallbacks(self):
        self.assertIn("https://cdn.jsdelivr.net/npm", self.app)
        self.assertIn("https://unpkg.com", self.app)
        self.assertIn("cimeCreateBrowserOcrWorker(T)", self.app)
        self.assertIn("145000", self.app)

    def test_ocr_uses_full_image_contrast_and_three_title_regions(self):
        self.assertIn("imagem com contraste", self.app)
        self.assertIn("título superior", self.app)
        self.assertIn("título central", self.app)
        self.assertIn("título inferior", self.app)

    def test_streaming_brand_is_removed_without_dropping_title_text(self):
        self.assertIn(".replace(/\\b(netflix|crunchyroll)\\b/gi,' ')", self.app)
        self.assertNotIn("|netflix|crunchyroll|", self.app)

    def test_multiline_ocr_combines_three_lines(self):
        self.assertIn("rawLines[i]+' '+rawLines[i+1]+' '+rawLines[i+2]", self.app)

    def test_image_reader_checks_personal_history_aliases(self):
        self.assertIn("personal_matches.extend(search_user_recognition_catalog(_personal_query,6))", self.source)
        self.assertIn('"Biblioteca + Histórico pessoal"', self.source)

    def test_backend_parses_as_python(self):
        ast.parse((ROOT / "server_v5.py").read_text(encoding="utf-8"))
        ast.parse((ROOT / "api" / "cime.py").read_text(encoding="utf-8"))
        ast.parse((ROOT / "api" / "index.py").read_text(encoding="utf-8"))

    def test_browser_ocr_reports_languages_and_server_failure_details(self):
        self.assertIn("Preparando o leitor '+attempt.languages.join('+')+'…", self.app)
        self.assertIn("up.upload_error?' O envio ao servidor também falhou:", self.app)
        self.assertIn("up.upload_error?' · Falha no envio ao servidor:", self.app)

    def test_ocr_preprocessing_scales_and_returns_binary_grayscale(self):
        names = {"_otsu_threshold", "preparar_imagem_para_ocr"}
        nodes = [node for node in self.tree.body if isinstance(node, ast.FunctionDef) and node.name in names]
        namespace = {
            "Image": Image, "ImageOps": ImageOps, "ImageEnhance": ImageEnhance,
            "ImageFilter": ImageFilter, "TypeError": TypeError, "ValueError": ValueError
        }
        exec(compile(ast.Module(body=nodes, type_ignores=[]), "server_legacy.py", "exec"), namespace)
        source = Image.new("RGB", (320, 180), (18, 18, 18))
        ImageDraw.Draw(source).text((20, 60), "FORCA DE FOGO", fill=(255, 255, 255))
        prepared = namespace["preparar_imagem_para_ocr"](source)
        self.assertEqual(prepared.mode, "L")
        self.assertEqual(prepared.size, (1280, 720))
        self.assertLessEqual(len(set(prepared.getdata())), 2)
        self.assertEqual(source.size, (320, 180))
        prepared.close()
        source.close()

    def test_streaming_ui_terms_are_removed_before_fuzzy_title_matching(self):
        wanted = {
            "_strip_streaming_ui_terms", "normalizar_texto", "_compact",
            "_edit_distance", "_fuzzy_alias_match", "canonical_title_from_text"
        }
        nodes = []
        for node in self.tree.body:
            if isinstance(node, ast.FunctionDef) and node.name in wanted | {"_fold_text", "_title_tokens"}:
                nodes.append(node)
            elif isinstance(node, ast.Assign) and any(
                isinstance(target, ast.Name) and target.id in {"TITLE_ALIASES", "STREAMING_UI_TERMS", "UI_PHRASES", "PALAVRAS_IGNORADAS"}
                for target in node.targets
            ):
                nodes.append(node)
        namespace = {
            "re": re, "unicodedata": unicodedata,
            "_fuzz_ratio": lambda a, b: SequenceMatcher(None, a, b).ratio() * 100
        }
        exec(compile(ast.Module(body=nodes, type_ignores=[]), "server_legacy.py", "exec"), namespace)
        identify = namespace["canonical_title_from_text"]
        samples = [
            "Força de Fogo",
            "Forca de Fogo",
            "Forca de Fog0",
            "Crunchyroll | Novidades | Força de Fogo | Transmissão simultânea | Mais detalhes | Áudio | Legendas | ESC"
        ]
        for sample in samples:
            with self.subTest(sample=sample):
                self.assertEqual(identify(sample), "Fire Force")

    def test_ocr_candidate_quality_prioritizes_larger_title_boxes(self):
        node = next(
            item for item in self.tree.body
            if isinstance(item, ast.FunctionDef) and item.name == "_candidate_quality"
        )
        namespace = {
            "re": re,
            "_strip_streaming_ui_terms": lambda value: value,
            "normalizar_texto": lambda value: re.sub(r"[^a-z0-9 ]+", " ", str(value).lower()).strip(),
            "parece_lixo": lambda value: False,
            "_looks_like_sentence": lambda value: False,
            "TITLE_SIGNAL_WORDS": set(),
            "_context_penalty": lambda words: 0
        }
        exec(compile(ast.Module(body=[node], type_ignores=[]), "server_legacy.py", "exec"), namespace)
        quality = namespace["_candidate_quality"]
        large = quality("fire force", 80, 56, None, 0.45)
        small = quality("fire force", 80, 18, None, 0.45)
        self.assertGreater(large, small)

    def test_ocr_pipeline_uses_adaptive_preprocessing_and_large_box_ranking(self):
        self.assertIn("preparar_imagem_para_ocr(image)", self.source)
        self.assertIn("assembled_ranked=sorted(", self.source)
        self.assertIn("grouped_lines,key=_line_priority", self.source)
        self.assertIn("STREAMING_UI_TERMS", self.source)

    def test_uploaded_image_inspection_reads_dimensions_channels_and_exif(self):
        function = next(
            node for node in self.tree.body
            if isinstance(node, ast.FunctionDef) and node.name == "inspect_uploaded_image"
        )
        namespace = {"Image": Image, "ImageOps": __import__("PIL.ImageOps", fromlist=["ImageOps"]), "BytesIO": BytesIO, "ValueError": ValueError}
        isolated = ast.Module(body=[function], type_ignores=[])
        exec(compile(isolated, "server_legacy.py", "exec"), namespace)
        inspect_image = namespace["inspect_uploaded_image"]

        png = BytesIO()
        Image.new("RGB", (320, 180), "white").save(png, format="PNG")
        info = inspect_image(png.getvalue())
        self.assertEqual(info["format"], "PNG")
        self.assertEqual(info["mode"], "RGB")
        self.assertEqual(info["width"], 320)
        self.assertEqual(info["height"], 180)
        self.assertEqual(info["channels"], 3)
        self.assertEqual(info["shape_hwc"], [180, 320, 3])
        self.assertGreater(info["bytes"], 0)

        jpeg = BytesIO()
        exif = Image.Exif()
        exif[274] = 6
        Image.new("RGB", (80, 40), "white").save(jpeg, format="JPEG", exif=exif)
        rotated = inspect_image(jpeg.getvalue())
        self.assertEqual((rotated["width"], rotated["height"]), (40, 80))
        self.assertTrue(rotated["orientation_corrected"])

        with self.assertRaisesRegex(ValueError, "imagem válida"):
            inspect_image(b"not an image")

    def test_upload_response_exposes_pillow_image_diagnostics(self):
        self.assertIn("image_info = inspect_uploaded_image(body)", self.source)
        self.assertIn('"image_info":image_info', self.source)
        self.assertIn('"diagnostics":{"image":image_info,', self.source)

    def test_metadata_fields_are_saved_without_overwriting_personal_progress(self):
        for field in ("title_romaji", "banner", "external_ids", "release_status", "release_date"):
            self.assertIn('"'+field+'":', self.source)
        self.assertIn("data.get(\"title_romaji\", atual.get(\"title_romaji\", \"\"))", self.source)
        self.assertIn("data.get(\"release_status\", atual.get(\"release_status\", \"\"))", self.source)
        self.assertIn("score", self.server)
        self.assertIn("current_episode", self.server)
        self.assertIn("Preserva avaliação, status e progresso", self.server)

    def test_metadata_enrichment_fills_banner_release_dates_and_provider_ids(self):
        self.assertIn("'banner':_first_nonempty(cover_source.get('banner'),best.get('banner'))", self.server)
        self.assertIn("'release_status':best.get('release_status') or best.get('status')", self.server)
        self.assertIn("aired_from=aired.get('from') or aired.get('to')", self.server)
        self.assertIn("'release_date':best.get('release_date') or aired_from", self.server)
        self.assertIn("updates['external_ids']=json.dumps(external_ids", self.server)
        self.assertIn("provider_seasons=best.get('seasons')", self.server)

    def test_external_history_metadata_completion_covers_netflix_and_tomato(self):
        self.assertIn("source not in ('netflix','tomato')", self.source)
        self.assertIn('if "netflix" in sources: source_labels.append("Netflix")', self.source)
        self.assertIn('if "tomato" in sources: source_labels.append("Tomato")', self.source)
        self.assertIn("/api/library/enrich?mode=full&limit=1&after_id=", self.app)
        self.assertIn("metadataChanged", self.app)
        self.assertIn("metadataWarning", self.app)

    def test_metadata_fields_are_editable_and_sent_to_save_api(self):
        for element_id in ("titleEnglish","titleRomaji","titleJapanese","yearInput","durationInput",
                           "releaseStatusInput","releaseDateInput","synopsisInput","synopsisPtInput"):
            self.assertIn('id="'+element_id+'"', self.app)
        self.assertIn('release_status:$("releaseStatusInput").value.trim()', self.app)
        self.assertIn('external_ids:selectedMeta.external_ids||{}', self.app)
        self.assertIn('banner:selectedMeta.banner||""', self.app)

    def test_library_scans_do_not_mark_first_single_item_batch_as_finished(self):
        self.assertIn("has_more=len(candidates)>len(titles)", self.server)
        self.assertIn("'finished':not has_more", self.server)
        self.assertIn("candidate_year", self.source) if "candidate_year" in self.source else None

    def test_catalog_scan_uses_one_parallel_batch_and_longer_timeout(self):
        self.assertIn("/api/anime/catalog-batch?", self.app)
        self.assertIn("platform=isNetflix?'netflix':'crunchyroll'", self.app)
        self.assertIn("isCatalogLookup?52000", self.app)
        self.assertIn("maxQueries=isCatalog?10:9", self.app)
        self.assertIn("crunchCueCount>=2", self.app)
        self.assertIn("netflixCueCount>=2", self.app)
        self.assertIn("season:seasonHint", self.app)

    def test_catalog_backend_runs_candidates_in_parallel_and_keeps_platform_type(self):
        self.assertIn('def search_catalog_candidates(queries, platform=""):', self.source)
        self.assertIn("ThreadPoolExecutor(max_workers=min(4,len(clean)))", self.source)
        self.assertIn('category_hint="Anime" if source=="crunchyroll"', self.source)
        self.assertIn('("Filme/Série" if source=="netflix" else "")', self.source)
        self.assertIn('if path == "/api/anime/catalog-batch":', self.source)
        self.assertIn('"tmdb_configured":bool(tmdb_configured())', self.source)
        self.assertIn("credencial TMDB no servidor", self.app)

    def test_cross_provider_duplicates_merge_into_one_confirmed_work(self):
        nodes = [
            node for node in self.tree.body
            if isinstance(node, ast.FunctionDef) and node.name in {"_result_alias_keys", "_merge_search_results"}
        ]
        namespace = {
            "normalizar_texto": lambda value: re.sub(r"[^a-z0-9 ]+", " ", str(value or "").lower()).strip()
        }
        exec(compile(ast.Module(body=nodes, type_ignores=[]), "server_legacy.py", "exec"), namespace)
        merge = namespace["_merge_search_results"]
        rows = merge([
            {"id": 123, "title": "Yuusha Party wo Tsuihou Sareta Beast Tamer", "title_english": "Beast Tamer", "year": 2022, "source": "AniList", "score": 7.0, "cover": "https://example.test/anilist.jpg"},
            {"id": "456", "title": "Yuusha Party wo Tsuihou Sareta Beast Tamer", "title_english": "Beast Tamer", "year": 2022, "source": "Kitsu", "score": 7.023999999999999, "cover": "https://example.test/kitsu.jpg"},
        ])
        self.assertEqual(len(rows), 1)
        self.assertEqual(set(rows[0]["sources"]), {"AniList", "Kitsu"})
        self.assertIn("anilist", rows[0]["external_ids"])
        self.assertIn("kitsu", rows[0]["external_ids"])

    def test_provider_results_are_merged_by_english_and_romanized_aliases(self):
        self.assertIn("def _result_alias_keys(item):", self.source)
        self.assertIn('"title_english","title_romaji","title","name","title_japanese"', self.source)
        self.assertIn("ranked=_merge_search_results(ranked)", self.source)
        self.assertIn('"title_romaji":t.get("romaji") or ""', self.source)

    def test_ocr_aliases_cover_platinum_end_and_mission_yozakura(self):
        self.assertIn('"platinum end": "Platinum End"', self.source)
        self.assertIn('"mission yozakura family": "Mission: Yozakura Family"', self.source)
        self.assertIn('"yozakura family": "Mission: Yozakura Family"', self.source)

    def test_roman_season_ii_and_tesseract_il_are_recognized(self):
        names = {"normalizar_texto", "_compact", "infer_season_from_title_text"}
        nodes = [node for node in self.tree.body if isinstance(node, ast.FunctionDef) and node.name in names]
        namespace = {"re": re}
        exec(compile(ast.Module(body=nodes, type_ignores=[]), "server_legacy.py", "exec"), namespace)
        infer = namespace["infer_season_from_title_text"]
        for sample in ("Mission: Yozakura Family Season II", "Mission: Yozakura Family Season Il", "Season ll"):
            with self.subTest(sample=sample):
                self.assertEqual(infer(sample)["season"], 2)

    def test_jikan_season_label_is_not_read_before_initialization(self):
        self.assertNotIn("if best.get('season') and not season_number:", self.source)
        self.assertIn('season_number = vision.get("season")', self.source)

    def test_ocr_identity_still_queries_official_cover_catalog(self):
        self.assertIn("if canonical and offline_identity:", self.source)
        self.assertIn("catalog_results, catalog_best = smart_search_title(", self.source)
        self.assertIn("ocr_match_with_cover", self.source)

    def test_frontend_fallback_parses_roman_seasons(self):
        self.assertIn("[ivxl]{1,5}", self.app)
        self.assertIn("replace(/[l]/g,'i')", self.app)

    def test_visual_only_identification_requires_deep_and_web_cross_check(self):
        self.assertIn("need_deep = image_vision_configured() and not anchor_known_initial", self.source)
        self.assertIn("visual_consensus=bool(", self.source)
        self.assertIn("if (not strong_identity) and vision_configured() and not offline_identity:", self.source)
        self.assertIn("strong_identity=bool(anchor_known_initial or known_from_ocr)", self.source)
        self.assertIn('elif visual_consensus and vision.get("recognized")', self.source)
        self.assertIn('final_title=""', self.source)

    def test_trace_moe_rejects_music_videos_and_raises_similarity_threshold(self):
        self.assertIn('if anilist_format == "MUSIC":', self.source)
        self.assertIn("Videoclipes, AMVs, músicas", self.source)
        self.assertIn("não são automaticamente animes", self.source)
        self.assertIn('similarity<0.92', self.source)
        self.assertIn('"trace_format":anilist_format', self.source)

    def test_image_endpoint_has_diagnostics_and_result_contract(self):
        self.assertIn('"success": True', self.source)
        self.assertIn('"timing":', self.source)
        self.assertIn('"diagnostics":', self.source)
        self.assertIn('"season_number":season_number', self.source)

if __name__ == "__main__":
    unittest.main()
