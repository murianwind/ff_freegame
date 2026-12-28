"""BDD 스타일 검증: 가격 변환 공통 헬퍼, 시간 변환 공통 유틸."""
import importlib
import types
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

from _stubs import load_model, load_scraper

scraper = load_scraper()


class 가격_변환_공통_헬퍼(unittest.TestCase):
    def test_숫자로_못_바꾸는_값은_0이다(self):
        self.assertEqual(scraper._as_float("12.99"), 12.99)
        self.assertEqual(scraper._as_float(None), 0.0)
        self.assertEqual(scraper._as_float("abc"), 0.0)
        self.assertEqual(scraper._as_int("87.5"), 87)
        self.assertEqual(scraper._as_int(""), 0)

    def test_유한하지_않은_숫자도_0이다(self):
        for value in ("nan", "inf", "-inf"):
            with self.subTest(value=value):
                self.assertEqual(scraper._as_int(value), 0)
                self.assertEqual(scraper._as_float(value), 0.0)


class 시간_변환_공통_유틸(unittest.TestCase):
    def setUp(self):
        self.timeutil = importlib.import_module("ffscr.timeutil")

    def test_Z로_끝나는_ISO_문자열은_UTC_시각이다(self):
        self.assertEqual(self.timeutil.parse_iso("2026-12-25T16:00:00.000Z"),
                         datetime(2026, 12, 25, 16, 0, tzinfo=timezone.utc))
        self.assertIsNone(self.timeutil.parse_iso("not a date"))
        self.assertIsNone(self.timeutil.parse_iso(""))

    def test_로컬_비교용은_tz를_떼고_값은_그대로_둔다(self):
        self.assertEqual(self.timeutil.parse_local("2026-12-01T10:00:00"), datetime(2026, 12, 1, 10, 0))
        self.assertEqual(self.timeutil.parse_local(datetime(2026, 12, 1, 10, 0, tzinfo=timezone.utc)),
                         datetime(2026, 12, 1, 10, 0))

    def test_저장_형식은_UTC_Z_표기로_통일한다(self):
        kst = timezone(timedelta(hours=9))
        self.assertEqual(self.timeutil.format_utc_iso(datetime(2026, 12, 26, 1, 0, tzinfo=kst)), "2026-12-25T16:00:00Z")
        self.assertEqual(self.timeutil.format_utc_iso(None), "")
        self.assertEqual(self.timeutil.format_utc_iso(""), "")

    def test_Epic_종료_시각은_저장할_때_UTC_Z_형식이_된다(self):
        # Given: Epic이 "...000Z" 형식으로 종료 시각을 준다
        element = {"id": "e1", "title": "Free Epic", "price": {"totalPrice": {"originalPrice": 1999}},
                   "promotions": {"promotionalOffers": [{"promotionalOffers": [{
                       "startDate": "2026-12-18T16:00:00.000Z", "endDate": "2026-12-25T16:00:00.000Z",
                       "discountSetting": {"discountType": "PERCENTAGE", "discountPercentage": 0}}]}]}}
        resp = types.SimpleNamespace(json=lambda: {"data": {"Catalog": {"searchStore": {"elements": [element]}}}})
        with mock.patch.object(scraper, "_get", return_value=resp), \
                mock.patch.object(scraper, "_fetch_epic_kr_catalog", return_value=None):
            # When: 수집한 값을 upsert와 같은 방식으로 저장 형식으로 바꾼다
            games = scraper.fetch_epic_free()
        # Then
        self.assertEqual(self.timeutil.format_utc_iso(games[0]["free_end"]), "2026-12-25T16:00:00Z")

    def test_upsert는_free_end를_UTC_Z_형식으로_저장한다(self):
        # Given: Epic 수집처럼 tz가 있는 종료 시각을 가진 항목
        model, session = load_model()
        data = {"external_id": "e1", "platform": "epic", "title": "Free Epic",
                "free_end": self.timeutil.parse_iso("2026-12-25T16:00:00.000Z")}
        # When
        row = model.ModelFreeGameItem.upsert(data)
        # Then
        self.assertEqual(row.free_end, "2026-12-25T16:00:00Z")
        self.assertEqual(session.added, [row])
        self.assertEqual(model.ModelFreeGameItem.upsert(dict(data, free_end=None)).free_end, "")

if __name__ == "__main__":
    unittest.main(verbosity=2)
