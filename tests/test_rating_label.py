"""BDD 스타일 검증: 목록 카드의 평점은 그 점수를 준 곳의 이름으로 보인다. 화면 스크립트를 node로 실행한다."""
import json
import os
import shutil
import subprocess
import unittest

from _stubs import PLUGIN_DIR

TEMPLATE = os.path.join(PLUGIN_DIR, "templates", "ff_freegame_main_list.html")


def render_card(item):
    with open(TEMPLATE, encoding="utf-8") as f:
        source = f.read()
    functions = source[source.index("function escapeHtml"):source.index("let currentPage")]
    script = f"{functions}\nprocess.stdout.write(gameCard({json.dumps(item)}));"
    return subprocess.run(["node", "-"], input=script, capture_output=True, text=True, check=True).stdout


@unittest.skipUnless(shutil.which("node"), "node 필요")
class 평점_라벨(unittest.TestCase):
    def test_GOG_평점은_Steam이_아니라_GOG_5점_만점으로_보인다(self):
        html = render_card({"platform": "gog", "title": "G", "rating": 43})
        self.assertNotIn("Steam", html)
        self.assertIn("GOG 4.3/5", html)

    def test_CheapShark와_IndieGala의_평점은_Steam으로_보인다(self):
        for platform in ("cheapshark", "indiegala"):
            with self.subTest(platform=platform):
                self.assertIn("Steam 87", render_card({"platform": platform, "title": "G", "rating": 87}))

    def test_평점이_없으면_표시하지_않는다(self):
        for platform in ("gog", "cheapshark", "epic"):
            with self.subTest(platform=platform):
                self.assertNotIn("ffg-score-", render_card({"platform": platform, "title": "G", "rating": 0}))


@unittest.skipUnless(shutil.which("node"), "node 필요")
class 평점_배지_형식(unittest.TestCase):
    """MC, Steam, GOG 점수는 같은 모양의 배지로 보이고 출처마다 색만 다르다."""

    def template(self):
        with open(TEMPLATE, encoding="utf-8") as f:
            return f.read()

    def test_MC_Steam_GOG는_같은_배지_클래스를_쓴다(self):
        cases = [
            ({"platform": "cheapshark", "title": "G", "rating": 75, "metacritic_score": 69}, ["ffg-score ffg-score-mc", "ffg-score ffg-score-steam"]),
            ({"platform": "gog", "title": "G", "rating": 43}, ["ffg-score ffg-score-gog"]),
        ]
        for item, expected in cases:
            html = render_card(item)
            for cls in expected:
                with self.subTest(platform=item["platform"], cls=cls):
                    self.assertIn(cls, html)

    def test_Steam_배지는_글자가_굵은_MC_배지와_같은_위치에_나온다(self):
        html = render_card({"platform": "cheapshark", "title": "G", "rating": 75, "metacritic_score": 69})
        self.assertIn("MC 69", html)
        self.assertIn("Steam 75", html)
        self.assertLess(html.index("MC 69"), html.index("Steam 75"))
        self.assertNotIn("ffg-steam-rating", html)

    def test_배지_모양은_공통이고_색만_출처별로_다르다(self):
        source = self.template()
        common = source[source.index(".ffg-score {"):]
        common = common[:common.index("}")]
        for rule in ("border-radius: 8px", "font-weight: 800", "padding: 3px 7px", "white-space: nowrap"):
            with self.subTest(rule=rule):
                self.assertIn(rule, common)
        for cls in (".ffg-score-mc", ".ffg-score-steam", ".ffg-score-gog"):
            with self.subTest(cls=cls):
                self.assertIn(cls + " {", source)

    def test_평점_영역은_내용에_맞춰_넓어진다(self):
        source = self.template()
        rating = source[source.index(".ffg-rating {"):]
        rating = rating[:rating.index("}")]
        self.assertIn("min-width: 74px", rating)
        self.assertNotIn("max-width", rating)
        self.assertNotIn("overflow: hidden", rating)


if __name__ == "__main__":
    unittest.main(verbosity=2)
