"""BDD 스타일 검증: 지금 무료인 게임만 알림 대상이고, Epic 예정 게임은 수집하지 않는다."""
import contextlib
import types
import unittest
from unittest import mock

from _stubs import load_logic, load_scraper

# 실행: python -m unittest discover -s tests  (저장소 루트에서)


logic = load_logic()


def epic(title, free_now, price=0.0, ext="e1"):
    return {"external_id": ext, "platform": "epic", "title": title,
            "is_free_period": free_now, "current_price": price}


class 무료_게임_필터(unittest.TestCase):
    def test_지금_무료인_Epic_게임은_대상이다(self):
        grouped = logic._split_source_payload({"epic": [epic("Sandrock", free_now=True)]})
        self.assertEqual([g["title"] for g in grouped["epic"]], ["Sandrock"])

    def test_다른_스토어의_가격_0_항목은_기존처럼_대상이다(self):
        item = {"external_id": "s1", "platform": "steam", "title": "X", "is_free_period": False, "current_price": 0.0}
        grouped = logic._split_source_payload({"steam": [item]})
        self.assertEqual(len(grouped["steam"]), 1)


def element(ext, key, discount=0):
    offer = {"startDate": "2026-12-18T16:00:00.000Z", "endDate": "2026-12-25T16:00:00.000Z",
             "discountSetting": {"discountType": "PERCENTAGE", "discountPercentage": discount}}
    return {"id": ext, "title": ext, "price": {"totalPrice": {"originalPrice": 1999, "discountPrice": 0}},
            "promotions": {key: [{"promotionalOffers": [offer]}]}}


class Epic_예정_게임은_수집하지_않는다(unittest.TestCase):
    def test_예정_게임은_빼고_지금_무료인_게임만_가져온다(self):
        # Given: 지금 무료인 게임과 다음 주에 무료가 될 게임이 함께 온다
        scraper = load_scraper()
        elements = [element("now", "promotionalOffers"), element("soon", "upcomingPromotionalOffers")]
        resp = types.SimpleNamespace(json=lambda: {"data": {"Catalog": {"searchStore": {"elements": elements}}}})
        with mock.patch.object(scraper, "_get", return_value=resp), \
                mock.patch.object(scraper, "_fetch_epic_kr_catalog", return_value=None):
            # When
            games = scraper.fetch_epic_free()
        # Then
        self.assertEqual([(g["external_id"], g["is_free_period"], g["current_price"], g["discount_pct"])
                          for g in games], [("now", True, 0.0, 100)])


class 알림_대상_판정(unittest.TestCase):
    def test_처음_보거나_아직_알리지_않은_게임만_알림_대상이다(self):
        # Given: 이미 알린 게임, 저장만 되고 알리지 못한 게임, 처음 보는 게임이 함께 수집된다
        saved = {}

        class _Query:
            def filter_by(self, **kwargs):
                return self

            def all(self):
                return [("done", True), ("pending", False)]

        results = {"gog": [{"external_id": ext, "platform": "gog", "title": ext, "is_free_period": True,
                            "current_price": 0.0} for ext in ("done", "pending", "new")]}
        fake_F = types.SimpleNamespace(
            app=types.SimpleNamespace(app_context=contextlib.nullcontext),
            db=types.SimpleNamespace(session=types.SimpleNamespace(query=lambda *a: _Query())))
        settings = types.SimpleNamespace(get=lambda key: "True" if key == "source_gog_enabled" else "",
                                         set=lambda key, value: None)
        log = types.SimpleNamespace(save=lambda: None)
        items = types.SimpleNamespace(
            external_id=None, notified=None, ensure_schema=lambda: None, delete_not_in_sources=lambda sources: 0,
            replace_source_items=lambda source, rows, **kw: saved.update(
                {row["external_id"]: row["is_new"] for row in rows}))
        with mock.patch.object(logic, "F", fake_F), \
                mock.patch.object(logic, "ModelFreeGameItem", items), \
                mock.patch.object(logic, "ModelSetting", settings), \
                mock.patch.object(logic, "ModelFetchLog", lambda *a: log), \
                mock.patch.object(logic.scraper, "fetch_all", lambda *a: results, create=True), \
                mock.patch.object(logic.Logic, "_notify", create=True):
            # When
            logic.Logic.scheduler_function(mock.Mock())
        # Then
        self.assertEqual(saved, {"done": False, "pending": True, "new": True})


if __name__ == "__main__":
    unittest.main(verbosity=2)
