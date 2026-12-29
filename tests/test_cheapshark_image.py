"""BDD 스타일 검증: CheapShark 항목의 이미지는 Steam 연결 항목이면 Steam 헤더 이미지를 쓴다(작은 캡슐은 쓰지 않는다)."""
import types
import unittest
from unittest import mock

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
    def setUp(self):
        scraper._IMAGE_EXISTS_CACHE.clear()
        patcher = mock.patch.object(scraper, "_image_exists", return_value=True)
        self.exists = patcher.start()
        self.addCleanup(patcher.stop)

    def test_Steam_앱_번호가_있으면_작은_캡슐_대신_헤더_이미지를_쓴다(self):
        self.assertEqual(scraper._cs_deal(deal(steamAppID="897450"))["image_url"], HEADER)

    def test_헤더_이미지가_없으면_받은_이미지를_그대로_쓴다(self):
        # 실제 응답에서 앱 번호 798034, 3813570은 header.jpg가 404였다
        self.exists.return_value = False
        self.assertEqual(scraper._cs_deal(deal(steamAppID="798034"))["image_url"], CAPSULE)
        self.exists.assert_called_once_with("https://shared.fastly.steamstatic.com/store_item_assets/steam/apps/798034/header.jpg")

    def test_존재_확인이_실패해도_받은_이미지를_그대로_쓴다(self):
        self.exists.return_value = None
        self.assertEqual(scraper._cs_deal(deal(steamAppID="897450"))["image_url"], CAPSULE)

    def test_앱_번호가_없으면_존재_확인을_하지_않는다(self):
        scraper._cs_deal(deal(steamAppID=None, thumb=EPIC_CDN))
        self.exists.assert_not_called()

    def test_Steam_앱_번호가_없으면_받은_이미지를_그대로_쓴다(self):
        self.assertEqual(scraper._cs_deal(deal(steamAppID=None, thumb=EPIC_CDN))["image_url"], EPIC_CDN)
        self.assertEqual(scraper._cs_deal(deal(steamAppID="0", thumb=EPIC_CDN))["image_url"], EPIC_CDN)

    def test_앱_번호가_숫자가_아니면_헤더_주소를_만들지_않는다(self):
        self.assertEqual(scraper._cs_deal(deal(steamAppID="../x", thumb=EPIC_CDN))["image_url"], EPIC_CDN)

    def test_이미지가_없으면_빈_값이다(self):
        self.assertEqual(scraper._cs_deal(deal(thumb=""))["image_url"], "")


class 이미지_존재_확인(unittest.TestCase):
    def setUp(self):
        scraper._IMAGE_EXISTS_CACHE.clear()

    def head(self, status=None, error=None):
        calls = []

        def head(url, **kwargs):
            calls.append(url)
            if error:
                raise error
            return types.SimpleNamespace(status_code=status)

        scraper.requests.head = head
        self.addCleanup(lambda: scraper.requests.__dict__.pop("head", None))
        return calls

    def test_200이면_있고_404면_없다(self):
        self.head(200)
        self.assertIs(scraper._image_exists("https://a/h.jpg"), True)
        self.head(404)
        self.assertIs(scraper._image_exists("https://a/missing.jpg"), False)

    def test_요청이_실패하거나_그_밖의_상태면_판단_불가다(self):
        self.head(error=ConnectionError("down"))
        self.assertIsNone(scraper._image_exists("https://a/x.jpg"))
        self.head(503)
        self.assertIsNone(scraper._image_exists("https://a/y.jpg"))

    def test_확인한_주소는_다시_요청하지_않는다(self):
        calls = self.head(200)
        scraper._image_exists("https://a/h.jpg")
        scraper._image_exists("https://a/h.jpg")
        self.assertEqual(len(calls), 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
