"""BDD 스타일 검증: STOVE 수집 동작(리팩토링 전후 동일), 가격 변환 공통 헬퍼, 시간 변환 공통 유틸."""
import importlib.util
import types
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

from _stubs import load_model, load_scraper

scraper = load_scraper()

HAS_BS4 = importlib.util.find_spec("bs4") is not None

DETAIL_FREE = "<html><body><div>-100% ₩15,000 ₩0</div></body></html>"
JSON_PAGE = (
    '<html><script type="application/json">'
    '{"list": [{"productNo": 123, "productName": "Free Game", "originPrice": 15000, "salePrice": 0},'
    ' {"productNo": 123, "productName": "Free Game", "originPrice": 15000, "salePrice": 0},'
    ' {"productNo": 7, "productName": "Paid Game", "originPrice": 15000, "salePrice": 5000}]}'
    "</script></html>"
)
FALLBACK_PAGE = (
    '<html><body><a href="/ko/games/456"><h3>Fallback Game</h3>'
    "<span>-100%</span><span>₩20,000</span><span>₩0</span></a></body></html>"
)


class _Session:
    def __init__(self, pages):
        self.pages = pages
        self.requested = []

    def get(self, url, **kwargs):
        self.requested.append(url)
        if url not in self.pages:
            raise OSError(f"not found: {url}")
        return types.SimpleNamespace(text=self.pages[url], raise_for_status=lambda: None)


def run_stove(pages):
    session = _Session(pages)
    with mock.patch.object(scraper.requests, "Session", lambda: session, create=True):
        return scraper.fetch_stove_free(), session


@unittest.skipUnless(HAS_BS4, "beautifulsoup4 필요")
class STOVE_수집(unittest.TestCase):
    def test_페이지에_내장된_JSON에서_상세_페이지로_확인된_무료_게임만_한_번씩_가져온다(self):
        # Given: 첫 페이지에 같은 무료 게임 2번, 유료 게임 1개가 있고 상세 페이지가 -100%를 보여 준다
        games, _ = run_stove({
            "https://store.onstove.com/": "",
            "https://store.onstove.com/ko/store/Discount_Mall": JSON_PAGE,
            "https://store.onstove.com/ko/games/123": DETAIL_FREE,
        })
        # Then
        self.assertEqual([(g["external_id"], g["title"], g["original_price"], g["discount_pct"]) for g in games],
                         [("stove_123", "Free Game", 15000.0, 100)])

    def test_내장_JSON이_없으면_HTML_링크에서_찾는다(self):
        games, _ = run_stove({
            "https://store.onstove.com/ko/store/Discount_Mall": FALLBACK_PAGE,
            "https://store.onstove.com/ko/games/456": DETAIL_FREE.replace("15,000", "20,000"),
        })
        self.assertEqual([(g["external_id"], g["title"], g["store_url"]) for g in games],
                         [("stove_456", "Fallback Game", "https://store.onstove.com/ko/games/456")])

    def test_상세_페이지가_무료가_아니면_제외한다(self):
        games, _ = run_stove({
            "https://store.onstove.com/ko/store/Discount_Mall": JSON_PAGE,
            "https://store.onstove.com/ko/games/123": "<div>-50% ₩15,000 ₩7,500</div>",
        })
        self.assertEqual(games, [])

    def test_NUXT_참조_해석이_실패해도_HTML_링크에서_찾는다(self):
        # Given: 해석에 실패하는 __NUXT_DATA__와 유효한 게임 링크가 함께 있는 페이지
        page = '<script id="__NUXT_DATA__" type="application/json">[{"a": 1}, 2]</script>' + FALLBACK_PAGE
        with mock.patch.object(scraper, "_resolve_nuxt_refs", side_effect=RecursionError("too deep")):
            # When
            games, _ = run_stove({
                "https://store.onstove.com/ko/store/Discount_Mall": page,
                "https://store.onstove.com/ko/games/456": DETAIL_FREE.replace("15,000", "20,000"),
            })
        # Then
        self.assertEqual([g["external_id"] for g in games], ["stove_456"])

    def test_모든_페이지_요청이_실패하면_실패로_알린다(self):
        with self.assertRaises(scraper.FetchError):
            run_stove({})


class STOVE_파서(unittest.TestCase):
    def test_가격_문자열에서_숫자만_읽는다(self):
        self.assertEqual(scraper._parse_price_text("₩15,000"), 15000.0)
        self.assertEqual(scraper._parse_price_text(None), 0.0)
        self.assertEqual(scraper._stove_price_values("-100% ₩15,000 USD 3.5 ₩0"), [15000.0, 3.5, 0.0])

    def test_상품_데이터를_게임_항목으로_바꾼다(self):
        game = scraper._stove_build_game({"product": {"productNo": 9, "productName": " A  B ",
                                                      "originPrice": "₩1,000", "salePrice": 0,
                                                      "imageUrl": "//img.example/a.png"}})
        self.assertEqual((game["external_id"], game["title"], game["image_url"], game["store_url"]),
                         ("stove_9", "A B", "https://img.example/a.png", "https://store.onstove.com/ko/games/9"))
        self.assertIsNone(scraper._stove_build_game({"productNo": 9, "productName": "Demo", "originPrice": 1,
                                                     "salePrice": 0}))

    def test_NUXT_참조를_풀어_쓴다(self):
        data = [{"product": 1}, {"name": 2}, "Game"]
        self.assertEqual(scraper._resolve_nuxt_refs(data, data[0]), {"product": {"name": "Game"}})


class 가격_변환_공통_헬퍼(unittest.TestCase):
    def test_숫자로_못_바꾸는_값은_0이다(self):
        self.assertEqual(scraper._as_float("12.99"), 12.99)
        self.assertEqual(scraper._as_float(None), 0.0)
        self.assertEqual(scraper._as_float("abc"), 0.0)
        self.assertEqual(scraper._as_int("87.5"), 87)
        self.assertEqual(scraper._as_int(""), 0)

    def test_유한하지_않은_숫자도_0이다(self):
        for value in ("nan", "inf", "-inf"):
            with self.subTest(value=value):
                self.assertEqual(scraper._as_int(value), 0)
                self.assertEqual(scraper._as_float(value), 0.0)


class 시간_변환_공통_유틸(unittest.TestCase):
    def setUp(self):
        self.timeutil = importlib.import_module("ffscr.timeutil")

    def test_Z로_끝나는_ISO_문자열은_UTC_시각이다(self):
        self.assertEqual(self.timeutil.parse_iso("2026-12-25T16:00:00.000Z"),
                         datetime(2026, 12, 25, 16, 0, tzinfo=timezone.utc))
        self.assertIsNone(self.timeutil.parse_iso("not a date"))
        self.assertIsNone(self.timeutil.parse_iso(""))

    def test_로컬_비교용은_tz를_떼고_값은_그대로_둔다(self):
        self.assertEqual(self.timeutil.parse_local("2026-12-01T10:00:00"), datetime(2026, 12, 1, 10, 0))
        self.assertEqual(self.timeutil.parse_local(datetime(2026, 12, 1, 10, 0, tzinfo=timezone.utc)),
                         datetime(2026, 12, 1, 10, 0))

    def test_저장_형식은_UTC_Z_표기로_통일한다(self):
        kst = timezone(timedelta(hours=9))
        self.assertEqual(self.timeutil.format_utc_iso(datetime(2026, 12, 26, 1, 0, tzinfo=kst)), "2026-12-25T16:00:00Z")
        self.assertEqual(self.timeutil.format_utc_iso(None), "")
        self.assertEqual(self.timeutil.format_utc_iso(""), "")

    def test_Epic_종료_시각은_저장할_때_UTC_Z_형식이_된다(self):
        # Given: Epic이 "...000Z" 형식으로 종료 시각을 준다
        element = {"id": "e1", "title": "Free Epic", "price": {"totalPrice": {"originalPrice": 1999}},
                   "promotions": {"promotionalOffers": [{"promotionalOffers": [{
                       "startDate": "2026-12-18T16:00:00.000Z", "endDate": "2026-12-25T16:00:00.000Z",
                       "discountSetting": {"discountType": "PERCENTAGE", "discountPercentage": 0}}]}]}}
        resp = types.SimpleNamespace(json=lambda: {"data": {"Catalog": {"searchStore": {"elements": [element]}}}})
        with mock.patch.object(scraper, "_get", return_value=resp), \
                mock.patch.object(scraper, "_fetch_epic_kr_catalog", return_value=None):
            # When: 수집한 값을 upsert와 같은 방식으로 저장 형식으로 바꾼다
            games = scraper.fetch_epic_free()
        # Then
        self.assertEqual(self.timeutil.format_utc_iso(games[0]["free_end"]), "2026-12-25T16:00:00Z")

    def test_upsert는_free_end를_UTC_Z_형식으로_저장한다(self):
        # Given: Epic 수집처럼 tz가 있는 종료 시각을 가진 항목
        model, session = load_model()
        data = {"external_id": "e1", "platform": "epic", "title": "Free Epic",
                "free_end": self.timeutil.parse_iso("2026-12-25T16:00:00.000Z")}
        # When
        row = model.ModelFreeGameItem.upsert(data)
        # Then
        self.assertEqual(row.free_end, "2026-12-25T16:00:00Z")
        self.assertEqual(session.added, [row])
        self.assertEqual(model.ModelFreeGameItem.upsert(dict(data, free_end=None)).free_end, "")

if __name__ == "__main__":
    unittest.main(verbosity=2)
