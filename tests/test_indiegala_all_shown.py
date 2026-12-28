"""BDD 스타일 검증: IndieGala는 체험판/프롤로그를 빼고, 페이지에 있는 게임은 기간과 상관없이 모두 보여 준다."""
import importlib.util
import types
import unittest
from unittest import mock

from _stubs import load_logic, load_scraper
from test_indiegala_scope import ig, row, 수집_환경

scraper = load_scraper()
logic = load_logic()

HAS_BS4 = importlib.util.find_spec("bs4") is not None


def _card(title, slug):
    return (f'<div class="products-col-inner"><a class="fit-click" href="https://freebies.indiegala.com/{slug}"></a>'
            f'<img data-img-src="https://img.example/{slug}.jpg" alt="{title}">'
            f'<div class="product-title">{title}</div></div>')


@unittest.skipUnless(HAS_BS4, "beautifulsoup4 필요")
class IndieGala_체험판_제외(unittest.TestCase):
    def fetch(self, *titles):
        html = "".join(_card(title, f"slug{i}") for i, title in enumerate(titles))
        with mock.patch.object(scraper, "_get", return_value=types.SimpleNamespace(text=html)):
            return scraper.fetch_indiegala_free()

    def test_제목에_체험판_프롤로그가_들어간_게임은_뺀다(self):
        # Given: 정식 게임 1개와 프롤로그, 데모, 체험(Trial) 표시가 있는 게임이 걸려 있다
        games = self.fetch("Last Room", "Die Young: Prologue", "Cool Game Demo", "Space Trial")
        # Then
        self.assertEqual([g["title"] for g in games], ["Last Room"])

    def test_체험판만_있어도_페이지를_읽지_못한_것으로_보지_않는다(self):
        games = self.fetch("Die Young: Prologue")
        self.assertEqual(list(games), [])
        self.assertTrue(games.complete)


class IndieGala_기간_제한_없음(수집_환경):
    def test_20일_전에_저장한_게임도_페이지에_있으면_계속_보여_준다(self):
        # Given: 20일 전에 저장하고 알린 게임이 아직 페이지에 걸려 있고, 새 게임도 하나 있다
        old_row = row("old", days_ago=20, notified=True)
        # When
        self.run_scheduler(self.results(indiegala_free=[ig("old"), ig("new")]), rows=[old_row])
        # Then: 둘 다 저장 대상이고, 이미 알린 게임만 신규가 아니다
        saved = {i["external_id"]: i for i in self.items.replaced["indiegala"]}
        self.assertEqual(set(saved), {"old", "new"})
        self.assertFalse(saved["old"]["is_new"])
        self.assertTrue(saved["new"]["is_new"])

    def test_표시_기간용_코드는_남아_있지_않다(self):
        for name in ("INDIEGALA_MAX_DISPLAY_DAYS", "INDIEGALA_SEEN_SETTING_KEY", "_filter_indiegala_items",
                     "_load_indiegala_seen", "_save_indiegala_seen", "_remember_notified_indiegala_rows"):
            with self.subTest(name=name):
                self.assertFalse(hasattr(logic, name))


if __name__ == "__main__":
    unittest.main(verbosity=2)
