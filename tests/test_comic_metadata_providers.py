"""Прямые unit-тесты провайдеров метаданных комиксов и манги (core/comic_metadata_providers.py)."""

from __future__ import annotations

import threading
import unittest
from unittest.mock import patch

from core.comic_metadata_providers import (
    AniListProvider,
    ComicVineProvider,
    MangaDexProvider,
    MetronProvider,
    _extract_comicvine_covers,
    _pick_credit_person,
    _pick_localized_text,
)
from core.metadata_models import _https_url


def _mock_url(path: str, scheme: str = "https") -> str:
    return f"{scheme}://localhost{path}"


class TestComicMetadataProviders(unittest.TestCase):
    def test_helper_functions(self):
        self.assertEqual(_pick_localized_text({"en": "Berserk", "ru": "Берсерк"}), "Берсерк")
        self.assertEqual(_pick_localized_text({"fr": "Astérix"}), "Astérix")
        self.assertEqual(_pick_localized_text(None), "")

        covers = _extract_comicvine_covers({
            "super_url": _mock_url("/super.jpg", scheme="http"),
            "medium_url": _https_url("localhost", "/med.jpg"),
        })
        self.assertEqual(covers, [_mock_url("/super.jpg"), _mock_url("/med.jpg")])

        self.assertEqual(
            _pick_credit_person([
                {"name": "Inker One", "role": "inker"},
                {"name": "Artist Two", "role": "penciler"},
                {"name": "Alan Moore", "role": "writer"},
            ]),
            "Alan Moore",
        )

    def test_mangadex_search_and_volume_cover_enrichment(self):
        manga_resp = {
            "data": [
                {
                    "id": "m-1",
                    "attributes": {
                        "title": {"en": "Blame!"},
                        "altTitles": [{"ru": "Блейм!"}],
                        "description": {"ru": "Киберпанк-манга."},
                        "originalLanguage": "ja",
                        "year": 1998,
                        "tags": [{"attributes": {"name": {"en": "Sci-Fi"}}}],
                    },
                    "relationships": [
                        {"type": "author", "attributes": {"name": "Tsutomu Nihei"}},
                        {"type": "cover_art", "attributes": {"fileName": "base.jpg"}},
                    ],
                }
            ]
        }
        cover_resp = {
            "data": [
                {"attributes": {"volume": "1", "fileName": "vol1.jpg"}},
                {"attributes": {"volume": "2", "fileName": "vol2.jpg"}},
            ]
        }

        def _fake_get(url, **_kwargs):
            if "/cover" in url:
                return cover_resp
            return manga_resp

        with patch("core.comic_metadata_providers._call_http_get_json", side_effect=_fake_get):
            cands = MangaDexProvider().search(title="Blame! Vol. 2", limit=3)

        self.assertEqual(len(cands), 1)
        c = cands[0]
        self.assertEqual(c.provider, "mangadex")
        self.assertEqual(c.series, "Блейм!")
        self.assertEqual(c.num, "2")
        self.assertEqual(c.manga, "YesAndRightToLeft")
        self.assertEqual(c.year, "1998")
        self.assertTrue(c.cover_urls[0].endswith("vol2.jpg.512.jpg"))
        self.assertEqual(MangaDexProvider().search(title=""), [])

    def test_anilist_search_and_cancel(self):
        resp = {
            "data": {
                "Page": {
                    "media": [
                        {
                            "id": 30002,
                            "siteUrl": _mock_url("/manga/30002"),
                            "title": {"english": "Berserk", "romaji": "Berserk"},
                            "description": "Dark fantasy epic.",
                            "startDate": {"year": 1989},
                            "genres": ["Action", "Fantasy"],
                            "countryOfOrigin": "JP",
                            "coverImage": {"extraLarge": _mock_url("/xl.jpg")},
                            "staff": {
                                "edges": [
                                    {"role": "Story & Art", "node": {"name": {"full": "Kentaro Miura"}}}
                                ]
                            },
                        }
                    ]
                }
            }
        }
        with patch("core.comic_metadata_providers._call_http_post_json", return_value=resp):
            cands = AniListProvider().search(series="Berserk", num="1")
        self.assertEqual(len(cands), 1)
        self.assertEqual(cands[0].title, "Berserk (Vol. 1)")
        self.assertEqual(cands[0].lang, "ja")
        self.assertEqual(cands[0].manga, "YesAndRightToLeft")
        self.assertEqual(cands[0].last, "Miura")

        ev = threading.Event()
        ev.set()
        with patch("core.comic_metadata_providers._call_http_post_json", return_value=resp):
            self.assertEqual(AniListProvider().search(series="Berserk", cancel_event=ev), [])

    def test_comicvine_search_enrichment_and_error(self):
        self.assertEqual(ComicVineProvider(api_key="").search(title="Saga #1"), [])

        vol_resp = {
            "status_code": 1,
            "results": [
                {
                    "id": 46588,
                    "name": "Saga",
                    "start_year": "2012",
                    "publisher": {"name": "Image"},
                    "deck": "Space opera.",
                    "image": {"super_url": _mock_url("/vol.jpg")},
                    "site_detail_url": _mock_url("/saga/4050-46588/"),
                }
            ],
        }
        issue_resp = {
            "status_code": 1,
            "results": [
                {
                    "id": 324001,
                    "name": "Chapter One",
                    "issue_number": "1",
                    "cover_date": "2012-03-14",
                    "deck": "Issue 1 synopsis.",
                    "image": {"super_url": _mock_url("/issue1.jpg")},
                    "site_detail_url": _mock_url("/saga-1/4000-324001/"),
                    "person_credits": [{"name": "Brian K. Vaughan", "role": "writer"}],
                }
            ],
        }

        def _fake_cv(url, **_kwargs):
            if "/api/issues/" in url:
                return issue_resp
            return vol_resp

        with patch("core.comic_metadata_providers._call_http_get_json", side_effect=_fake_cv):
            cands = ComicVineProvider(api_key="secret-key").search(series="Saga", num="1")
        self.assertEqual(len(cands), 1)
        self.assertEqual(cands[0].title, "Saga #1: Chapter One")
        self.assertEqual(cands[0].publisher, "Image")
        self.assertEqual(cands[0].last, "Vaughan")
        self.assertEqual(cands[0].cover_urls[0], _mock_url("/issue1.jpg"))

        with (
            patch(
                "core.comic_metadata_providers._call_http_get_json",
                return_value={"status_code": 100, "error": "Invalid API Key"},
            ),
            self.assertRaises(RuntimeError),
        ):
            ComicVineProvider(api_key="bad").search(series="Saga")

    def test_metron_issue_and_series_fallback(self):
        self.assertEqual(MetronProvider("", "").search(title="Batman #1"), [])

        issue_list = {
            "results": [
                {
                    "id": 77,
                    "series": {"name": "Batman"},
                    "number": "1",
                    "issue": "Batman #1",
                    "cover_date": "2016-06-15",
                    "image": _mock_url("/i77.jpg"),
                }
            ]
        }
        issue_detail = {
            "desc": "I Am Gotham.",
            "publisher": {"name": "DC Comics"},
            "isbn": "9781401267773",
            "credits": [{"creator": "Tom King", "role": [{"name": "Writer"}]}],
            "genres": [{"name": "Superhero"}],
        }

        def _fake_metron(url, **kwargs):
            self.assertIn("Authorization", kwargs.get("headers") or {})
            if "/api/issue/77/" in url:
                return issue_detail
            return issue_list

        with patch("core.comic_metadata_providers._call_http_get_json", side_effect=_fake_metron):
            cands = MetronProvider("user", "pass").search(series="Batman", num="1")
        self.assertEqual(len(cands), 1)
        self.assertEqual(cands[0].publisher, "DC Comics")
        self.assertEqual(cands[0].isbn, "9781401267773")
        self.assertEqual(cands[0].last, "King")

        series_resp = {
            "results": [
                {"id": 9, "series": "Sandman", "publisher": {"name": "Vertigo"}, "year_began": 1989}
            ]
        }

        def _fake_series(url, **_kwargs):
            if "/api/issue/" in url:
                return {"results": []}
            return series_resp

        with patch("core.comic_metadata_providers._call_http_get_json", side_effect=_fake_series):
            scands = MetronProvider("user", "pass").search(series="Sandman", num="3")
        self.assertEqual(len(scands), 1)
        self.assertEqual(scands[0].title, "Sandman #3")
        self.assertEqual(scands[0].year, "1989")


if __name__ == "__main__":
    unittest.main()
