"""BDD 스타일 검증: 같은 Epic 게임은 Epic과 CheapShark(Epic 상점) 목록에서 같은 가로 이미지로 보이고,
세로 이미지는 목록 카드에서 잘리지 않는다."""
import os
import unittest
from unittest import mock

from _stubs import PLUGIN_DIR, load_scraper

scraper = load_scraper()
TEMPLATE = os.path.join(PLUGIN_DIR, "templates", "ff_freegame_main_list.html")
WIDE = "https://cdn1.epicgames.com/offer/x/wide.jpg"
TALL = "https://cdn1.epicgames.com/offer/x/tall.jpg"
STEAM = "https://shared.fastly.steamstatic.com/store_item_assets/steam/apps/1/header.jpg"


def epic(title="The Survivalists", image=WIDE):
    return {"external_id": "e1", "platform": "epic", "title": title, "image_url": image}


def cs(title="The Survivalists", image=STEAM, store="25"):
    return {"external_id": f"cs_1_{store}", "platform": "cheapshark", "title": title, "image_url": image}


class Epic_이미지를_CheapShark_Epic_상점_항목에_쓴다(unittest.TestCase):
    def test_같은_제목이면_Epic의_가로_이미지로_바꾼다(self):
        data = {"epic": [epic()], "cheapshark": [cs()]}
        scraper._copy_epic_image_to_cheapshark(data)
        self.assertEqual(data["cheapshark"][0]["image_url"], WIDE)

    def test_제목_표기가_조금_달라도_같은_게임으로_본다(self):
        data = {"epic": [epic("The Survivalists™")], "cheapshark": [cs("the survivalists")]}
        scraper._copy_epic_image_to_cheapshark(data)
        self.assertEqual(data["cheapshark"][0]["image_url"], WIDE)

    def test_Epic_상점이_아닌_항목은_바꾸지_않는다(self):
        data = {"epic": [epic()], "cheapshark": [cs(store="7")]}
        scraper._copy_epic_image_to_cheapshark(data)
        self.assertEqual(data["cheapshark"][0]["image_url"], STEAM)

    def test_제목이_다르거나_Epic_수집이_없으면_그대로_둔다(self):
        for epic_list in ([epic("Other")], None, []):
            with self.subTest(epic=epic_list):
                data = {"epic": epic_list, "cheapshark": [cs()]}
                scraper._copy_epic_image_to_cheapshark(data)
                self.assertEqual(data["cheapshark"][0]["image_url"], STEAM)

    def test_Epic_이미지가_비어_있으면_원래_이미지를_지우지_않는다(self):
        data = {"epic": [epic(image="")], "cheapshark": [cs()]}
        scraper._copy_epic_image_to_cheapshark(data)
        self.assertEqual(data["cheapshark"][0]["image_url"], STEAM)


class 수집_전체_흐름(unittest.TestCase):
    def collect(self, epic_items, cs_items):
        with mock.patch.object(scraper, "_SOURCE_FETCHERS", {
                "epic": {"epic": "fetch_epic_free"}, "cheapshark": {"cheapshark": "fetch_cheapshark_deals"}}), \
                mock.patch.object(scraper, "fetch_epic_free", return_value=epic_items), \
                mock.patch.object(scraper, "fetch_cheapshark_deals", return_value=cs_items), \
                mock.patch.object(scraper, "_enrich_metacritic", side_effect=lambda items: items):
            return scraper.fetch_all()

    def test_fetch_all을_거쳐도_Epic_상점_항목이_Epic_이미지를_쓴다(self):
        data = self.collect([epic()], [cs()])
        self.assertEqual(data["cheapshark"][0]["image_url"], WIDE)


class 세로_이미지는_잘리지_않는다(unittest.TestCase):
    def template(self):
        with open(TEMPLATE, encoding="utf-8") as f:
            return f.read()

    def test_불러온_이미지가_세로형이면_전체가_보이게_표시한다(self):
        source = self.template()
        self.assertIn("naturalHeight > this.naturalWidth", source)
        self.assertIn("ffg-thumb-tall", source)
        rule = source[source.index(".ffg-thumb-tall {"):]
        self.assertIn("object-fit: contain", rule[:rule.index("}")])

    def test_가로_이미지는_기존처럼_채워서_보여_준다(self):
        source = self.template()
        rule = source[source.index(".ffg-thumb {"):]
        self.assertIn("object-fit: cover", rule[:rule.index("}")])


if __name__ == "__main__":
    unittest.main(verbosity=2)
