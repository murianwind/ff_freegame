"""BDD 스타일 검증: 일부만 확인한 수집 결과가 기존 행을 지우지 않게 한다(Steam 후보 자르기, STOVE 여러 페이지)."""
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


def json_page(*products):
    items = ", ".join(f'{{"productNo": {no}, "productName": "Game {no}", "originPrice": 15000, "salePrice": 0}}'
                      for no in products)
    return f'<script type="application/json">{{"list": [{items}]}}</script>'


DETAIL_FREE = "<div>-100% ₩15,000 ₩0</div>"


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


@unittest.skipUnless(HAS_BS4, "beautifulsoup4 필요")
class STOVE_모든_페이지(unittest.TestCase):
    def test_세_목록_페이지를_모두_읽어_뒤_페이지에만_있는_게임도_가져온다(self):
        # Given: 첫 페이지와 세 번째 페이지에 서로 다른 무료 게임이 있고, 같은 게임이 두 페이지에 겹친다
        games = run_stove({
            f"{BASE}/": "",
            PAGE1: json_page(1, 2), PAGE2: json_page(2), PAGE3: json_page(3),
            f"{BASE}/ko/games/1": DETAIL_FREE, f"{BASE}/ko/games/2": DETAIL_FREE, f"{BASE}/ko/games/3": DETAIL_FREE,
        })
        # Then: 겹친 게임은 한 번만, 세 페이지를 다 읽었으니 완전한 결과다
        self.assertEqual(sorted(g["external_id"] for g in games), ["stove_1", "stove_2", "stove_3"])
        self.assertTrue(games.complete)

    def test_가운데_페이지가_실패하면_읽은_페이지의_게임은_담고_일부만_읽은_결과다(self):
        games = run_stove({
            PAGE1: json_page(1), PAGE3: json_page(3),
            f"{BASE}/ko/games/1": DETAIL_FREE, f"{BASE}/ko/games/3": DETAIL_FREE,
        })
        self.assertEqual(sorted(g["external_id"] for g in games), ["stove_1", "stove_3"])
        self.assertFalse(games.complete)

    def test_무료_게임이_없는_페이지만_있어도_다_읽었으면_완전한_결과다(self):
        paid = ('<script type="application/json">{"list": [{"productNo": 5, "productName": "Paid",'
                ' "originPrice": 15000, "salePrice": 9000}]}</script>')
        games = run_stove({PAGE1: paid, PAGE2: paid, PAGE3: paid})
        self.assertEqual(list(games), [])
        self.assertTrue(games.complete)


@unittest.skipUnless(HAS_BS4, "beautifulsoup4 필요")
class STOVE_가격_블록_찾기(unittest.TestCase):
    def test_올라갈_수_있는_단계_안에서_무료_가격을_못_찾으면_다른_카드의_제목을_가져오지_않는다(self):
        # Given: 링크가 여덟 겹 안에 있어, 올라갈 수 있는 단계 밖(아홉 번째 상위 요소)에만 무료 가격이 있다
        from bs4 import BeautifulSoup
        html = ('<div id="list"><div><h3>Other Game</h3><span>-100%</span><span>₩10,000</span><span>₩0</span></div>'
                + "<div>" * 8 + '<a href="/ko/games/456">상세</a>' + "</div>" * 8 + '</div>')
        anchor = BeautifulSoup(html, "html.parser").find("a")
        collector = scraper._StoveCollector(None, lambda h: BeautifulSoup(h, "html.parser"))
        # When / Then
        self.assertIsNone(scraper._StoveCollector._free_block(anchor, "456"))
        self.assertIsNone(collector._game_from_anchor(anchor))

    def collect(self, html):
        from bs4 import BeautifulSoup
        anchor = BeautifulSoup(html, "html.parser").find("a", href="/ko/games/456")
        collector = scraper._StoveCollector(None, lambda h: BeautifulSoup(h, "html.parser"))
        return collector._game_from_anchor(anchor)

    def test_얕은_목록에서도_다른_게임_카드의_제목을_가져오지_않는다(self):
        # Given: 두 단계 위가 목록이고, 그 안에 다른 게임의 무료 카드가 있다
        html = ('<div id="list"><div><a href="/ko/games/789"><h3>Other Game</h3></a>'
                '<span>-100%</span><span>₩10,000</span><span>₩0</span></div>'
                '<div><a href="/ko/games/456">상세</a></div></div>')
        self.assertIsNone(self.collect(html))

    def test_한_카드에_같은_게임_링크가_둘이어도_수집한다(self):
        html = ('<div class="card"><a href="/ko/games/456"><img src="/a.png"></a>'
                '<a href="/ko/games/456?tab=info"><h3>My Game</h3></a>'
                '<span>-100%</span><span>₩20,000</span><span>₩0</span></div>')
        game = self.collect(html)
        self.assertEqual((game["external_id"], game["title"]), ("stove_456", "My Game"))

    def test_가격이_다섯_단계보다_위에_있는_카드도_다른_게임이_섞이지_않으면_수집한다(self):
        # Given: 링크가 여섯 겹 안에 있고 같은 카드의 맨 위에 가격이 있다
        html = ('<div class="card"><h3>Deep Game</h3><span>-100%</span><span>₩20,000</span><span>₩0</span>'
                '<div><div><div><div><div><div><a href="/ko/games/456">상세</a></div></div></div></div></div></div></div>')
        game = self.collect(html)
        self.assertEqual((game["external_id"], game["title"]), ("stove_456", "Deep Game"))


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
