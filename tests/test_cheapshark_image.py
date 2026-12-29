"""BDD 스타일 검증: CheapShark 항목의 이미지는 Steam 연결 항목이면 Steam 헤더 이미지를 쓴다(작은 캡슐은 쓰지 않는다)."""
import unittest

from _stubs import load_scraper

scraper = load_scraper()

CAPSULE = "https://shared.fastly.steamstatic.com/store_item_assets/steam/apps/897450/capsule_231x87.jpg?t=1"
HEADER = "https://shared.fastly.steamstatic.com/store_item_assets/steam/apps/897450/header.jpg"
EPIC_CDN = "https://cdn1.epicgames.com/spt-assets/4a45/two-skateboards.jpg"


def deal(**fields):
    base = {"storeID": "25", "gameID": "1", "dealID": "d", "title": "The Survivalists", "thumb": CAPSULE,
            "savings": "100", "normalPrice": "19.99", "salePrice": "0.00"}
    base.update(fields)
    return base


class CheapShark_이미지(unittest.TestCase):
    def test_Steam_앱_번호가_있으면_작은_캡슐_대신_헤더_이미지를_쓴다(self):
        self.assertEqual(scraper._cs_deal(deal(steamAppID="897450"))["image_url"], HEADER)

    def test_Steam_앱_번호가_없으면_받은_이미지를_그대로_쓴다(self):
        self.assertEqual(scraper._cs_deal(deal(steamAppID=None, thumb=EPIC_CDN))["image_url"], EPIC_CDN)
        self.assertEqual(scraper._cs_deal(deal(steamAppID="0", thumb=EPIC_CDN))["image_url"], EPIC_CDN)

    def test_앱_번호가_숫자가_아니면_헤더_주소를_만들지_않는다(self):
        self.assertEqual(scraper._cs_deal(deal(steamAppID="../x", thumb=EPIC_CDN))["image_url"], EPIC_CDN)

    def test_이미지가_없으면_빈_값이다(self):
        self.assertEqual(scraper._cs_deal(deal(thumb=""))["image_url"], "")


if __name__ == "__main__":
    unittest.main(verbosity=2)
