"""BDD 스타일 검증: HTTP 200이지만 해석할 수 없는 응답은 "무료 게임 없음"이 아니라 실패(또는 일부만 읽음)다."""
import importlib.util
import types
import unittest
from unittest import mock

from _stubs import load_scraper

scraper = load_scraper()

HAS_BS4 = importlib.util.find_spec("bs4") is not None
BASE = "https://store.onstove.com"
PAGE1, PAGE2, PAGE3 = (f"{BASE}/ko/store/Discount_Mall", f"{BASE}/ko/store/stoveindie",
                       f"{BASE}/ko/games?priceFilter=FREE")


def response(payload=None, text=""):
    def json():
        if payload is None:
            raise ValueError("not json")
        return payload
    return types.SimpleNamespace(json=json, text=text)


def get_returns(payload=None, text=""):
    return mock.patch.object(scraper, "_get", return_value=response(payload, text))


def epic_payload(elements):
    return {"data": {"Catalog": {"searchStore": {"elements": elements}}}}


class Epic_응답_구조(unittest.TestCase):
    def test_elements가_없는_응답은_실패다(self):
        for payload in ({}, {"data": {}}, {"errors": ["blocked"]}, {"data": {"Catalog": None}}, []):
            with self.subTest(payload=payload), get_returns(payload):
                with self.assertRaises(scraper.FetchError):
                    scraper.fetch_epic_free()

    def test_elements가_빈_목록이면_무료_게임이_없는_것이다(self):
        with get_returns(epic_payload([])):
            self.assertEqual(scraper.fetch_epic_free(), [])

    def test_KR_목록_응답을_해석하지_못하면_전부_이용_가능으로_본다(self):
        with get_returns({"errors": ["blocked"]}):
            self.assertIsNone(scraper._fetch_epic_kr_catalog())


class GOG_응답_구조(unittest.TestCase):
    def test_products가_없는_응답은_실패다(self):
        for payload in ({}, {"message": "rate limited"}, []):
            with self.subTest(payload=payload), get_returns(payload):
                with self.assertRaises(scraper.FetchError):
                    scraper.fetch_gog_free()

    def test_products가_빈_목록이면_무료_게임이_없는_것이다(self):
        with get_returns({"products": []}):
            self.assertEqual(scraper.fetch_gog_free(), [])


class CheapShark_응답_구조(unittest.TestCase):
    def test_목록이_아닌_응답은_실패다(self):
        for fetch in (scraper.fetch_cheapshark_deals, scraper.fetch_indiegala_deals):
            for payload in ({}, {"error": "rate limited"}):
                with self.subTest(fetch=fetch.__name__, payload=payload), get_returns(payload):
                    with self.assertRaises(scraper.FetchError):
                        fetch()

    def test_빈_목록이면_무료_게임이_없는_것이다(self):
        with get_returns([]):
            self.assertEqual(scraper.fetch_cheapshark_deals(), [])
            self.assertEqual(scraper.fetch_indiegala_deals(), [])


@unittest.skipUnless(HAS_BS4, "beautifulsoup4 필요")
class Steam_응답_구조(unittest.TestCase):
    def test_results_html이_없는_검색_응답은_실패다(self):
        for payload in ({}, {"success": 2}, []):
            with self.subTest(payload=payload), get_returns(payload):
                with self.assertRaises(scraper.FetchError):
                    scraper._fetch_steam_search_appids()

    def test_JSON도_게임_목록도_아닌_검색_응답은_실패다(self):
        with get_returns(text="<html><body>Access Denied</body></html>"):
            with self.assertRaises(scraper.FetchError):
                scraper._fetch_steam_search_appids()

    def test_검색_결과가_비어_있으면_무료_게임이_없는_것이다(self):
        with get_returns({"success": 1, "results_html": "", "total_count": 0}):
            self.assertEqual(scraper._fetch_steam_search_appids(), [])

    def test_JSON이_아니어도_게임_링크가_있으면_읽는다(self):
        with get_returns(text='<a data-ds-appid="10">G</a>'):
            self.assertEqual(scraper._fetch_steam_search_appids(), [10])

    def test_분류별_목록이_없는_featured_응답은_실패다(self):
        for payload in ({}, {"status": 1}, []):
            with self.subTest(payload=payload), get_returns(payload):
                with self.assertRaises(scraper.FetchError):
                    scraper._fetch_steam_featured_appids()

    def test_featured_목록이_비어_있으면_후보가_없는_것이다(self):
        with get_returns({"specials": {"items": []}, "status": 1}):
            self.assertEqual(scraper._fetch_steam_featured_appids(), [])

    def test_해당_게임이_빠진_appdetails_응답은_확인_실패로_보고_기존_행을_남긴다(self):
        with mock.patch.object(scraper, "_fetch_steam_search_appids", return_value=[7]), \
                mock.patch.object(scraper, "_fetch_steam_featured_appids", return_value=[]), \
                get_returns({}):
            games = scraper.fetch_steam_free()
        self.assertEqual(games.keep_ids, {"steam_7"})


def ig_card(title="Free One", img=True):
    image = '<img src="https://img.example/aaaaaaaa-1111/x.png">' if img else ""
    return (f'<div class="products-col-inner">{image}<div class="product-title">{title}</div>'
            f'<a class="fit-click" href="/g/{title}"></a></div>')


@unittest.skipUnless(HAS_BS4, "beautifulsoup4 필요")
class IndieGala_freebies_응답_구조(unittest.TestCase):
    def test_상품_카드가_없는_페이지는_실패다(self):
        for text in ("", "<html><body>Checking your browser</body></html>", '<div class="new-layout">G</div>'):
            with self.subTest(text=text), get_returns(text=text):
                with self.assertRaises(scraper.FetchError):
                    scraper.fetch_indiegala_free()

    def test_카드는_있는데_하나도_읽지_못하면_실패다(self):
        with get_returns(text=ig_card(img=False)):
            with self.assertRaises(scraper.FetchError):
                scraper.fetch_indiegala_free()

    def test_카드를_모두_읽으면_완전한_결과다(self):
        with get_returns(text=ig_card("A")):
            games = scraper.fetch_indiegala_free()
        self.assertEqual([g["title"] for g in games], ["A"])
        self.assertTrue(games.complete)

    def test_카드_하나를_읽다_예외가_나면_기록하고_일부만_읽은_결과다(self):
        real_search = scraper.re.search

        def search(pattern, value, *args):
            if "bad" in str(value):
                raise RuntimeError("broken card")
            return real_search(pattern, value, *args)

        broken = ig_card("B").replace("img.example", "bad.example")
        with get_returns(text=ig_card("A") + broken), mock.patch.object(scraper.re, "search", search), \
                self.assertLogs(scraper.log, "WARNING"):
            games = scraper.fetch_indiegala_free()
        self.assertEqual([g["title"] for g in games], ["A"])
        self.assertFalse(games.complete)


class _Session:
    def __init__(self, pages):
        self.pages = pages

    def get(self, url, **kwargs):
        if url not in self.pages:
            raise OSError(f"not found: {url}")
        return types.SimpleNamespace(text=self.pages[url], raise_for_status=lambda: None)


def run_stove(pages):
    with mock.patch.object(scraper.requests, "Session", lambda: _Session(pages), create=True):
        return scraper.fetch_stove_free()


PAID_JSON = ('<script type="application/json">{"list": [{"productNo": 5, "productName": "Paid",'
             ' "originPrice": 15000, "salePrice": 9000}]}</script>')
PAID_LINK = '<a href="/ko/games/6"><h3>Paid</h3><span>₩9,000</span></a>'
NO_PRODUCTS = '<html><script type="application/json">{"menu": [{"name": "home"}]}</script><div>점검 중</div></html>'


@unittest.skipUnless(HAS_BS4, "beautifulsoup4 필요")
class STOVE_응답_구조(unittest.TestCase):
    def test_세_페이지_모두_상품이_없으면_실패다(self):
        with self.assertRaises(scraper.FetchError):
            run_stove({PAGE1: NO_PRODUCTS, PAGE2: "<div></div>", PAGE3: ""})

    def test_한_페이지만_상품이_없으면_일부만_읽은_결과다(self):
        with self.assertLogs(scraper.log, "WARNING") as logs:
            games = run_stove({PAGE1: NO_PRODUCTS, PAGE2: PAID_JSON, PAGE3: PAID_LINK})
        self.assertEqual(list(games), [])
        self.assertFalse(games.complete)
        self.assertIn(PAGE1, "\n".join(logs.output))

    def test_상품은_있는데_무료가_없으면_완전한_결과다(self):
        games = run_stove({PAGE1: PAID_JSON, PAGE2: PAID_JSON, PAGE3: PAID_LINK})
        self.assertEqual(list(games), [])
        self.assertTrue(games.complete)


if __name__ == "__main__":
    unittest.main(verbosity=2)
