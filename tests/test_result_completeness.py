"""BDD 스타일 검증: 일부만 확인한 수집 결과가 기존 행을 지우지 않게 한다(Steam 후보 자르기)."""
import unittest
from unittest import mock

from _stubs import load_scraper

scraper = load_scraper()


class Steam_후보_자르기(unittest.TestCase):
    def test_확인_한도를_넘어_잘린_후보의_기존_행은_지우지_않는다(self):
        # Given: 후보 3개 중 2개만 상세 조회한다
        detail = {"name": "G", "type": "game", "is_free": False,
                  "price_overview": {"initial": 1999, "final": 0, "discount_percent": 100}}
        with mock.patch.object(scraper, "_fetch_steam_search_appids", return_value=[1, 2]), \
                mock.patch.object(scraper, "_fetch_steam_featured_appids", return_value=[3]), \
                mock.patch.object(scraper, "_steam_appdetails", return_value=detail) as appdetails, \
                mock.patch.object(scraper, "_cheapshark_metacritic_lookup", return_value=(0, "")):
            # When
            games = scraper.fetch_steam_free(max_detail_calls=2)
        # Then: 잘린 후보 3은 보존 대상이다
        self.assertEqual(appdetails.call_count, 2)
        self.assertEqual(sorted(g["external_id"] for g in games), ["steam_1", "steam_2"])
        self.assertEqual(games.keep_ids, {"steam_3"})


if __name__ == "__main__":
    unittest.main(verbosity=2)
