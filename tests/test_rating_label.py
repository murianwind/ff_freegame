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
                self.assertNotIn("ffg-steam-rating", render_card({"platform": platform, "title": "G", "rating": 0}))


if __name__ == "__main__":
    unittest.main(verbosity=2)
