"""BDD 스타일 검증: 알림 카드의 게임 소개는 스토어의 한국어 소개를 쓰고, 못 받으면 소개 없이 보낸다."""
import types
import unittest
from unittest import mock

from _stubs import load_scraper

scraper = load_scraper()

EPIC_ELEMENT = {
    "id": "e1", "title": "Alien: Isolation", "description": "Alien: Isolation",  # 무료 목록의 description은 제목뿐이다
    "offerMappings": [{"pageSlug": "alien-isolation"}],
    "price": {"totalPrice": {"originalPrice": 1999}},
    "promotions": {"promotionalOffers": [{"promotionalOffers": [{
        "startDate": "2026-12-18T16:00:00.000Z", "endDate": "2026-12-25T16:00:00.000Z",
        "discountSetting": {"discountType": "PERCENTAGE", "discountPercentage": 0}}]}]},
}
CONTENT = {"pages": [
    {"type": "offer", "data": {"about": {"shortDescription": "다른 페이지"}}},
    {"type": "productHome", "data": {"about": {"shortDescription": "공포의 진정한 의미를 체험하세요."}}},
]}


def resp(body):
    return types.SimpleNamespace(json=lambda: body)


def epic_get(content):
    def get(url, **kwargs):
        if "freeGamesPromotions" in url or "graphql" in url.lower():
            return resp({"data": {"Catalog": {"searchStore": {"elements": [EPIC_ELEMENT]}}}})
        if isinstance(content, Exception):
            raise content
        return resp(content)
    return get


class Epic_소개(unittest.TestCase):
    def fetch(self, content):
        with mock.patch.object(scraper, "_get", epic_get(content)), \
                mock.patch.object(scraper, "_fetch_epic_kr_catalog", return_value=None):
            return scraper.fetch_epic_free()[0]

    def test_스토어_콘텐츠의_한국어_소개를_쓴다(self):
        self.assertEqual(self.fetch(CONTENT)["description"], "공포의 진정한 의미를 체험하세요.")

    def test_소개를_받지_못하면_빈_소개로_두고_수집은_성공한다(self):
        game = self.fetch(ConnectionError("down"))
        self.assertEqual((game["title"], game["description"]), ("Alien: Isolation", ""))

    def test_응답_모양이_달라도_빈_소개로_둔다(self):
        self.assertEqual(self.fetch({"pages": "oops"})["description"], "")
        self.assertEqual(self.fetch(["not", "a", "dict"])["description"], "")

    def test_소개는_한국어_콘텐츠_API의_상품_주소로_요청한다(self):
        urls = []

        def get(url, **kwargs):
            urls.append(url)
            return epic_get(CONTENT)(url, **kwargs)

        with mock.patch.object(scraper, "_get", get), mock.patch.object(scraper, "_fetch_epic_kr_catalog", return_value=None):
            scraper.fetch_epic_free()
        self.assertEqual(urls[-1], "https://store-content-ipv4.ak.epicgames.com/api/ko/content/products/alien-isolation")

    def test_소개_페이지나_필드가_없으면_경고를_남기고_수집은_성공한다(self):
        for content in ({"pages": []}, {"pages": [{"type": "productHome", "data": {"about": {}}}]}):
            with self.assertLogs(scraper.log, level="WARNING") as logs:
                self.assertEqual(self.fetch(content)["description"], "")
            self.assertIn("alien-isolation", "\n".join(logs.output))

    def test_조회가_실패하면_경고를_남긴다(self):
        with self.assertLogs(scraper.log, level="WARNING"):
            self.fetch(ConnectionError("down"))

    def test_무료_목록의_description은_제목뿐이라_쓰지_않는다(self):
        self.assertEqual(self.fetch({})["description"], "")

    def test_상품_주소가_없는_게임은_소개를_조회하지_않는다(self):
        element = dict(EPIC_ELEMENT, offerMappings=[], catalogNs={})
        calls = []

        def get(url, **kwargs):
            calls.append(url)
            return resp({"data": {"Catalog": {"searchStore": {"elements": [element]}}}})

        with mock.patch.object(scraper, "_get", get), mock.patch.object(scraper, "_fetch_epic_kr_catalog", return_value=None):
            game = scraper.fetch_epic_free()[0]
        self.assertEqual(game["description"], "")
        self.assertEqual(len(calls), 1)


class Steam_소개(unittest.TestCase):
    def intro(self, get):
        with mock.patch.object(scraper, "_get", get):
            return scraper._steam_intro(620, {"short_description": "The &quot;Perpetual&quot; English"})

    def test_한국어_소개를_쓴다(self):
        def get(url, params=None, **kwargs):
            self.assertEqual(params["l"], "koreana")
            return resp({"620": {"success": True, "data": {"short_description": "'지속적 실험 계획'은 확장되었습니다!"}}})
        self.assertEqual(self.intro(get), "'지속적 실험 계획'은 확장되었습니다!")

    def test_한국어_조회가_실패하면_영어_소개를_쓴다(self):
        def get(url, **kwargs):
            raise ConnectionError("down")
        self.assertEqual(self.intro(get), 'The &quot;Perpetual&quot; English')

    def test_한국어_소개가_비어_있어도_영어_소개를_쓴다(self):
        def get(url, **kwargs):
            return resp({"620": {"success": True, "data": {"short_description": ""}}})
        self.assertEqual(self.intro(get), 'The &quot;Perpetual&quot; English')

    def test_수집한_Steam_항목에_소개가_담긴다(self):
        detail = {"name": "G", "type": "game", "is_free": False, "header_image": "h",
                  "price_overview": {"initial": 1999, "final": 0, "discount_percent": 100}}
        with mock.patch.object(scraper, "_steam_intro", return_value="소개"), \
                mock.patch.object(scraper, "_cheapshark_metacritic_lookup", return_value=(0, "")):
            self.assertEqual(scraper._steam_game_dict(7, detail)["description"], "소개")


if __name__ == "__main__":
    unittest.main(verbosity=2)
