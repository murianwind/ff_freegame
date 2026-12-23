"""BDD 스타일 검증: 목록 더 보기 정보, 예전 스케줄 설정은 한 번만 옮김, 쓰지 않는 free_start 제거."""
import types
import unittest
from unittest import mock

from _stubs import load_logic, load_model, load_scraper

logic = load_logic()
scraper = load_scraper()


class 목록_더_보기(unittest.TestCase):
    def setUp(self):
        self.model, _ = load_model()

    def test_30개를_넘으면_다음_페이지가_있다고_알린다(self):
        info = self.model.list_page_info(count=45, page=1, page_size=30)
        self.assertEqual(info, {"page": 1, "has_more": True, "total": 45})

    def test_마지막_페이지에서는_더_보기가_없다(self):
        self.assertFalse(self.model.list_page_info(count=45, page=2, page_size=30)["has_more"])
        self.assertFalse(self.model.list_page_info(count=30, page=1, page_size=30)["has_more"])

    def test_잘못된_페이지_번호는_1페이지로_본다(self):
        self.assertEqual(self.model.parse_page("0"), 1)
        self.assertEqual(self.model.parse_page("abc"), 1)
        self.assertEqual(self.model.parse_page("3"), 3)


class _ListQuery:
    """web_list가 부르는 query 체인을 흉내 낸다(정렬·필터는 무시하고 순서대로 자른다)."""

    def __init__(self, rows):
        self.rows, self._limit, self._offset = rows, None, 0

    def filter(self, *args):
        return self

    def order_by(self, *args):
        return self

    def count(self):
        return len(self.rows)

    def limit(self, value):
        self._limit = value
        return self

    def offset(self, value):
        self._offset = value
        return self

    def all(self):
        return self.rows[self._offset:self._offset + self._limit]


class 목록_두번째_페이지(unittest.TestCase):
    def test_게임_45개에서_2페이지를_요청하면_31번째부터_15개와_더_보기_없음이_온다(self):
        import contextlib
        model, _ = load_model()
        Item = model.ModelFreeGameItem
        rows = []
        for i in range(45):
            row = Item()
            row.id, row.external_id, row.platform, row.title = i + 1, f"g{i + 1}", "steam", f"G{i + 1}"
            row.notify_failed = ""
            rows.append(row)
        model.F = types.SimpleNamespace(app=types.SimpleNamespace(app_context=contextlib.nullcontext),
                                        db=types.SimpleNamespace(session=types.SimpleNamespace(
                                            query=lambda *a: _ListQuery(rows))))
        req = types.SimpleNamespace(form={"page": "2", "search_word": "", "platform": "all"})
        # When
        ret = Item.web_list(req)
        # Then
        self.assertEqual([item["id"] for item in ret["list"]], list(range(31, 46)))
        self.assertEqual(ret["page_info"], {"page": 2, "has_more": False, "total": 45})


class _Settings:
    def __init__(self, **values):
        self.values = {"main_auto_start": "False", "main_interval": "0 */2 * * *",
                       "auto_start": "False", "auto_interval": "0 */2 * * *"}
        self.values.update(values)

    def get(self, key):
        return self.values.get(key, "")

    def set(self, key, value):
        self.values[key] = value


class 예전_스케줄_설정_이전(unittest.TestCase):
    def migrate(self, settings):
        with mock.patch.object(logic, "ModelSetting", settings):
            logic.Logic._migrate_scheduler_settings(None)

    def test_예전_설정은_한_번만_옮기고_그_뒤에_바꾼_값은_다시_덮어쓰지_않는다(self):
        # Given: 예전 auto_start가 켜져 있고 예전 주기가 남아 있다
        settings = _Settings(auto_start="True", auto_interval="0 * * * *")
        # When: 처음 불러올 때 옮긴다
        self.migrate(settings)
        self.assertEqual((settings.values["main_auto_start"], settings.values["main_interval"]),
                         ("True", "0 * * * *"))
        # When: 사용자가 자동 시작을 끄고 주기를 기본값으로 되돌린 뒤 다시 불러온다
        settings.values.update(main_auto_start="False", main_interval="0 */2 * * *")
        self.migrate(settings)
        # Then
        self.assertEqual((settings.values["main_auto_start"], settings.values["main_interval"]),
                         ("False", "0 */2 * * *"))


class 쓰지_않는_free_start(unittest.TestCase):
    def test_수집_항목에_free_start가_없다(self):
        cs = scraper._cs_deal({"gameID": "1", "storeID": "2", "title": "C", "normalPrice": "9", "salePrice": "0"})
        stove = scraper._stove_game("9", "S", "", "https://store.onstove.com/ko/games/9", 1000.0, 100)
        element = {"id": "e1", "title": "Free Epic", "price": {"totalPrice": {"originalPrice": 1999}},
                   "promotions": {"promotionalOffers": [{"promotionalOffers": [{
                       "startDate": "2026-12-18T16:00:00.000Z", "endDate": "2026-12-25T16:00:00.000Z",
                       "discountSetting": {"discountType": "PERCENTAGE", "discountPercentage": 0}}]}]}}
        resp = types.SimpleNamespace(json=lambda: {"data": {"Catalog": {"searchStore": {"elements": [element]}}}})
        with mock.patch.object(scraper, "_get", return_value=resp), \
                mock.patch.object(scraper, "_fetch_epic_kr_catalog", return_value=None):
            epic = scraper.fetch_epic_free()[0]
        for item in (cs, stove, epic):
            with self.subTest(item=item["external_id"]):
                self.assertNotIn("free_start", item)
        self.assertIsNotNone(epic["free_end"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
