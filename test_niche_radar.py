"""No-network tests for the standalone niche radar."""
import json
import unittest
from datetime import date
from urllib.parse import parse_qs, urlparse
from unittest.mock import patch

import niche_radar as radar


def search_item(video_id: str, title: str = "Achadinho &amp; organização") -> dict:
    return {
        "id": {"kind": "youtube#video", "videoId": video_id},
        "snippet": {
            "title": title,
            "channelId": "channel-test",
            "channelTitle": "Canal de teste",
            "publishedAt": "2026-12-01T10:00:00Z",
            "description": "Demonstração",
            "thumbnails": {"medium": {"url": "https://i.ytimg.com/vi/test/mqdefault.jpg"}},
        },
    }


class NicheRadarTests(unittest.TestCase):
    def test_canonical_profiles(self):
        self.assertEqual(
            [p["id"] for p in radar.get_niche_profiles()],
            ["masculino", "feminino", "achadinhos"],
        )
        self.assertEqual(radar.build_search_plan("FEMININOS")["niche"], "feminino")

    def test_december_plan_is_hypothesis_and_links_are_manual(self):
        plan = radar.build_search_plan("achadinhos", today=date(2026, 12, 21))
        self.assertEqual(plan["date"], "2026-12-21")
        self.assertEqual(len(plan["terms"]), 4)
        self.assertIn("Volta às aulas", plan["seasonal_context"])
        self.assertIn("Natal e Réveillon", plan["seasonal_context"])
        self.assertIn("evergreen", [x["kind"] for x in plan["term_details"]])
        self.assertIn("seasonal", [x["kind"] for x in plan["term_details"]])
        self.assertEqual({x["status"] for x in plan["trend_links"]}, {"manual_review_required"})
        params = parse_qs(urlparse(plan["trend_links"][0]["url"]).query)
        self.assertEqual(params["geo"], ["BR"])
        self.assertEqual(params["q"], [",".join(plan["terms"])])

    def test_month_affects_seasonal_terms(self):
        jan = radar.build_search_plan("masculino", today=date(2027, 1, 1))
        july = radar.build_search_plan("masculino", today=date(2027, 7, 1))
        self.assertNotEqual(jan["terms"], july["terms"])
        self.assertIn("Dia dos Pais", july["seasonal_context"])

    def test_invalid_options(self):
        with self.assertRaises(ValueError):
            radar.build_search_plan("outro")
        with self.assertRaises(ValueError):
            radar.build_search_plan("masculino", max_terms=7)
        with self.assertRaises(ValueError):
            radar.search_youtube_candidates("feminino", "fake", max_results_per_term=0)

    def test_missing_key_skips_network(self):
        def no_network(*_):
            self.fail("Should not use network without a key")

        result = radar.search_youtube_candidates("achadinhos", "  ", http_get=no_network)
        self.assertEqual(result["status"], "missing_api_key")
        self.assertEqual(result["candidates"], [])
        self.assertEqual(result["search_requests"], 0)
        self.assertTrue(result["plan"]["trend_links"])

    def test_dedup_enrichment_and_reuse_guard(self):
        calls = []

        def mock(resource, params, key):
            calls.append((resource, params.copy()))
            self.assertEqual(key, "private-test-key")
            self.assertNotIn("key", params)
            if resource == "search":
                self.assertEqual(params["regionCode"], "BR")
                self.assertEqual(params["relevanceLanguage"], "pt")
                self.assertEqual(params["type"], "video")
                self.assertEqual(params["publishedAfter"], "2026-09-22T00:00:00Z")
                return {
                    "items": [
                        search_item("12345678901"),
                        search_item("abcdefghijk"),
                        {"id": {"channelId": "not-video"}},
                        search_item("invalid-id"),
                    ]
                }
            return {
                "items": [
                    {
                        "id": "12345678901",
                        "statistics": {"viewCount": "1000", "likeCount": "0"},
                        "contentDetails": {"duration": "PT39S"},
                        "status": {"license": "creativeCommon"},
                    },
                    {
                        "id": "abcdefghijk",
                        "statistics": {"commentCount": "10"},
                        "status": {"license": "youtube"},
                    },
                ]
            }

        result = radar.search_youtube_candidates(
            "feminino", "private-test-key", max_terms=2, today=date(2026, 12, 21), http_get=mock
        )
        self.assertEqual(result["status"], "ok")
        self.assertEqual([x[0] for x in calls], ["search", "search", "videos"])
        self.assertEqual(len(result["candidates"]), 2)
        first, second = result["candidates"]
        self.assertEqual(first["title"], "Achadinho & organização")
        self.assertEqual(first["niche"], "feminino")
        self.assertEqual(first["view_count"], 1000)
        self.assertEqual(first["like_count"], 0)
        self.assertIsNone(first["comment_count"])
        self.assertIsNone(second["view_count"])
        self.assertEqual(first["duration_iso"], "PT39S")
        self.assertEqual(first["reported_license"], "creativeCommon")
        self.assertEqual(first["matched_terms"], result["plan"]["terms"])
        self.assertEqual(first["reuse_rights"], "unverified")
        self.assertTrue(first["research_only"])
        self.assertFalse(first["can_download"])
        self.assertFalse(second["can_download"])
        self.assertNotIn("private-test-key", json.dumps(result))

    def test_quota_failure_stops_search(self):
        calls = []

        def mock(resource, params, key):
            calls.append(resource)
            return {"error": {"code": 403, "errors": [{"reason": "quotaExceeded"}], "message": key}}

        result = radar.search_youtube_candidates("masculino", "secret-key", http_get=mock)
        self.assertEqual(calls, ["search"])
        self.assertEqual(result["status"], "unavailable")
        self.assertIn("cota", result["warnings"][0])
        self.assertNotIn("secret-key", json.dumps(result))

    def test_partial_failure_keeps_successful_candidates(self):
        calls = []

        def mock(resource, params, key):
            calls.append(resource)
            if resource == "videos":
                raise RuntimeError(f"network error containing {key}")
            if len(calls) == 1:
                return {"items": [search_item("12345678901")]}
            return {"error": {"code": 500, "message": key}}

        result = radar.search_youtube_candidates("achadinhos", "private-key", max_terms=2, http_get=mock)
        self.assertEqual(result["status"], "partial")
        self.assertEqual(result["successful_search_requests"], 1)
        self.assertEqual(len(result["candidates"]), 1)
        self.assertFalse(result["candidates"][0]["metadata_enriched"])
        self.assertFalse(result["candidates"][0]["can_download"])
        self.assertNotIn("private-key", json.dumps(result))

    def test_empty_valid_query_is_not_an_api_error(self):
        def mock(resource, params, key):
            return {"items": []}

        result = radar.search_youtube_candidates("masculino", "key", max_terms=1, http_get=mock)
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["candidates"], [])
        self.assertIn("não comprova", result["warnings"][0])

    def test_actual_request_uses_official_api_and_key_header(self):
        class DummyResponse:
            def __enter__(self):
                return self

            def __exit__(self, *_):
                pass

            def read(self):
                return b'{"items": []}'

        with patch("niche_radar.urlopen", return_value=DummyResponse()) as mocked:
            radar._http_get("search", {"q": "teste"}, "secret")
            request = mocked.call_args.args[0]
            self.assertTrue(request.full_url.startswith("https://www.googleapis.com/youtube/v3/search?"))
            self.assertNotIn("secret", request.full_url)
            self.assertEqual(request.get_header("X-goog-api-key"), "secret")

    def test_malformed_error_has_no_crash_or_leak(self):
        def mock(resource, params, key):
            return {"error": {"code": 500, "errors": 42, "message": key}}

        result = radar.search_youtube_candidates("feminino", "secret", max_terms=1, http_get=mock)
        self.assertEqual(result["status"], "unavailable")
        self.assertNotIn("secret", json.dumps(result))

    def test_malformed_response_is_sanitized(self):
        def mock(resource, params, key):
            return {"items": "not-a-list"}

        result = radar.search_youtube_candidates("feminino", "secret", max_terms=1, http_get=mock)
        self.assertEqual(result["status"], "unavailable")
        self.assertIn("formato inesperado", result["warnings"][0])


if __name__ == "__main__":
    unittest.main()
