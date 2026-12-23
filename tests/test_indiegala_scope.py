"""BDD 스타일 검증: 켜 둔 출처만 수집, IndieGala 표시 기록(처음 본 시각·마지막으로 본 시각)."""
import contextlib
from datetime import datetime, timedelta
import types
import unittest
from unittest import mock

from _stubs import load_logic, load_scraper

scraper = load_scraper()
logic = load_logic()


class _Settings:
    def __init__(self, disabled=()):
        self.values = {f"source_{s}_enabled": "False" if s in disabled else "True" for s in logic.SOURCE_LABELS}
        self.values["notify_enabled"] = "False"

    def get(self, key):
        return self.values.get(key, "")

    def set(self, key, value):
        self.values[key] = value


class _Query:
    """query(Model) 은 행 객체를, query(열, 열, 열) 은 (external_id, notified, is_free_period) 튜플을 준다."""

    def __init__(self, rows, columns):
        self.rows, self.columns, self.platform = rows, columns, None

    def filter_by(self, platform=None, **kwargs):
        self.platform = platform
        return self

    def all(self):
        rows = [row for row in self.rows if row.platform == self.platform]
        if self.columns:
            return [(row.external_id, row.notified, row.is_free_period) for row in rows]
        return rows


class _Items:
    external_id = notified = is_free_period = None

    def __init__(self):
        self.replaced, self.options = {}, {}

    def replace_source_items(self, source, items, keep_ids=(), delete_missing=True, expired_ids=()):
        self.replaced[source] = list(items)
        self.options[source] = {"delete_missing": delete_missing, "expired_ids": set(expired_ids)}

    def ensure_schema(self):
        pass

    def delete_not_in_sources(self, sources):
        pass

    def mark_notified(self, items):
        pass


class _FetchLog:
    def __init__(self, *args):
        pass

    def save(self):
        pass


def ig(ext):
    return {"external_id": ext, "platform": "indiegala", "title": ext, "is_free_period": True, "current_price": 0.0}


def row(ext, platform="indiegala", days_ago=1, notified=True):
    when = datetime.now() - timedelta(days=days_ago)
    return types.SimpleNamespace(external_id=ext, platform=platform, created_time=when, updated_time=when,
                                 notified=notified, is_free_period=True)


class 수집_환경(unittest.TestCase):
    def run_scheduler(self, results, rows=(), seen=None, disabled=()):
        self.items = _Items()
        self.saved_seen = []
        self.fetch_args = []
        rows = list(rows)
        fake_F = types.SimpleNamespace(
            app=types.SimpleNamespace(app_context=contextlib.nullcontext),
            db=types.SimpleNamespace(session=types.SimpleNamespace(
                query=lambda *a: _Query(rows, columns=len(a) > 1))))

        def fetch_all(enabled_sources=None):
            self.fetch_args.append(set(enabled_sources))
            return results

        with mock.patch.object(logic, "F", fake_F), \
                mock.patch.object(logic, "ModelFreeGameItem", self.items), \
                mock.patch.object(logic, "ModelSetting", _Settings(disabled)), \
                mock.patch.object(logic, "ModelFetchLog", _FetchLog), \
                mock.patch.object(logic, "_load_indiegala_seen", lambda: dict(seen or {})), \
                mock.patch.object(logic, "_save_indiegala_seen", self.saved_seen.append), \
                mock.patch.object(logic.scraper, "fetch_all", fetch_all, create=True):
            logic.Logic.scheduler_function(types.SimpleNamespace(_notify=lambda games: None))

    @staticmethod
    def results(**overrides):
        data = {"epic": [], "steam": [], "cheapshark": [], "gog": [], "indiegala": [], "indiegala_free": [], "stove": []}
        data.update(overrides)
        return data


class IndieGala_꺼짐_켜짐(수집_환경):
    def test_IndieGala가_꺼져_있으면_표시_기록을_남기지_않는다(self):
        # When: IndieGala를 꺼 둔 채 수집한다
        self.run_scheduler(self.results(indiegala=[ig("a")]), disabled={"indiegala"})
        # Then
        self.assertEqual(self.saved_seen, [])
        self.assertNotIn("indiegala", self.items.replaced)

    def test_꺼져_있던_동안_예전_코드가_남긴_기록만_있는_게임도_켜면_저장하고_알린다(self):
        # Given: 예전 코드가 남긴 표시 기록(문자열)만 있고 DB 행은 없다
        seen = {"a": (datetime.now() - timedelta(days=2)).isoformat()}
        # When
        self.run_scheduler(self.results(indiegala=[ig("a")]), seen=seen)
        # Then
        saved = self.items.replaced["indiegala"]
        self.assertEqual([i["external_id"] for i in saved], ["a"])
        self.assertTrue(saved[0]["is_new"])
        self.assertFalse(saved[0].get("notified_before"))

    def test_저장했던_게임이_한_번_빠졌다가_14일_안에_다시_나오면_다시_저장하되_다시_알리지는_않는다(self):
        # Given: 3일 전에 저장했고, 지난 수집에서 빠져 DB 행이 지워졌다
        first = (datetime.now() - timedelta(days=3)).isoformat()
        seen = {"a": {"first": first, "last": first, "notified": True}}
        # When
        self.run_scheduler(self.results(indiegala=[ig("a")]), seen=seen)
        # Then
        saved = self.items.replaced["indiegala"]
        self.assertEqual([i["external_id"] for i in saved], ["a"])
        self.assertFalse(saved[0]["is_new"])
        self.assertTrue(saved[0]["notified_before"])

    def test_알림이_끝난_게임만_표시_기록에_알림_완료로_남긴다(self):
        # Given: 알림이 끝난 게임 a와 아직 보내지 못한 게임 b가 저장돼 있다
        rows = [row("a", notified=True), row("b", notified=False)]
        # When
        self.run_scheduler(self.results(indiegala=[ig("a"), ig("b")]), rows=rows)
        # Then
        self.assertTrue(self.saved_seen[-1]["a"]["notified"])
        self.assertFalse(self.saved_seen[-1]["b"]["notified"])

    def test_예전_형식_기록이_있는_저장된_게임이_빠졌다가_다시_나와도_다시_알리지_않는다(self):
        # Given: 예전 코드가 남긴 문자열 기록과 알림이 끝난 DB 행이 있다
        seen = {"a": (datetime.now() - timedelta(days=2)).isoformat()}
        # When: 업그레이드 후 첫 수집에서 빠지고(행 삭제), 다음 수집에 다시 나온다
        self.run_scheduler(self.results(), rows=[row("a", notified=True)], seen=seen)
        self.run_scheduler(self.results(indiegala=[ig("a")]), seen=self.saved_seen[-1])
        # Then
        saved = self.items.replaced["indiegala"]
        self.assertTrue(saved[0]["notified_before"])
        self.assertFalse(saved[0]["is_new"])

    def test_출처를_껐다가_14일_안에_다시_켜면_다시_저장하되_알리지_않는다(self):
        # Given: 알린 게임이 저장돼 있다
        self.run_scheduler(self.results(indiegala=[ig("a")]), rows=[row("a", notified=True)])
        seen = self.saved_seen[-1]
        # When: 출처를 꺼서 행이 지워진 뒤 다시 켠다
        self.run_scheduler(self.results(), disabled={"indiegala"}, seen=seen)
        self.run_scheduler(self.results(indiegala=[ig("a")]), seen=seen)
        # Then
        saved = self.items.replaced["indiegala"]
        self.assertTrue(saved[0]["notified_before"])
        self.assertFalse(saved[0]["is_new"])

    def test_출처를_끄는_수집에서_지워지는_행의_알림_완료를_기록에_옮긴다(self):
        # Given: 알림 처리된 행이 있지만 기록은 아직 notified=False다(재시도로 뒤늦게 성공 등)
        first = (datetime.now() - timedelta(days=2)).isoformat()
        seen = {"a": {"first": first, "last": first, "notified": False}}
        # When: 출처를 끄고 수집해 행이 지워진다
        self.run_scheduler(self.results(), rows=[row("a", notified=True)], seen=seen, disabled={"indiegala"})
        # Then: 지우기 전에 알림 완료가 기록에 남고, 14일 안에 다시 켜면 알리지 않는다
        self.assertTrue(self.saved_seen[-1]["a"]["notified"])
        self.run_scheduler(self.results(indiegala=[ig("a")]), seen=self.saved_seen[-1])
        saved = self.items.replaced["indiegala"]
        self.assertTrue(saved[0]["notified_before"])
        self.assertFalse(saved[0]["is_new"])

    def test_출처를_끈_수집에서_옮길_알림_완료가_없으면_기록을_저장하지_않는다(self):
        self.run_scheduler(self.results(), rows=[row("b", notified=False)], disabled={"indiegala"})
        self.assertEqual(self.saved_seen, [])

    def test_DB_저장이_실패하면_표시_기록을_저장하지_않는다(self):
        def broken(*args, **kwargs):
            raise RuntimeError("database is locked")

        with mock.patch.object(_Items, "replace_source_items", broken):
            self.run_scheduler(self.results(indiegala=[ig("a")]))
        self.assertEqual(self.saved_seen, [])


class IndieGala_표시_기록_정리(unittest.TestCase):
    def save(self, seen):
        stored = {}
        with mock.patch.object(logic, "ModelSetting", types.SimpleNamespace(set=lambda k, v: stored.update({k: v}))):
            logic._save_indiegala_seen(seen)
        return logic.json.loads(stored[logic.INDIEGALA_SEEN_SETTING_KEY])

    def test_처음_본_지_180일이_지나도_최근에_본_게임의_기록은_남긴다(self):
        now = datetime.now()
        seen = {
            "still": {"first": (now - timedelta(days=200)).isoformat(), "last": now.isoformat()},
            "gone": {"first": (now - timedelta(days=300)).isoformat(), "last": (now - timedelta(days=200)).isoformat()},
        }
        self.assertEqual(set(self.save(seen)), {"still"})

    def test_계속_게시_중인_게임은_수집할_때마다_마지막으로_본_시각을_갱신한다(self):
        # Given: 200일 전에 처음 본 게임(예전 형식 기록)이 아직 수집된다
        old = (datetime.now() - timedelta(days=200)).isoformat()
        fake_F = types.SimpleNamespace(db=types.SimpleNamespace(session=types.SimpleNamespace(
            query=lambda *a: _Query([], columns=False))))
        with mock.patch.object(logic, "F", fake_F), \
                mock.patch.object(logic, "_load_indiegala_seen", lambda: {"a": old}):
            filtered, expired, seen = logic._filter_indiegala_items([ig("a")])
        # Then: 표시 기간이 지나 목록에는 없지만, 기록은 처음 본 시각을 지키고 마지막으로 본 시각이 지금이다
        self.assertEqual(filtered, [])
        self.assertEqual(seen["a"]["first"], old)
        self.assertGreater(logic.parse_local(seen["a"]["last"]), datetime.now() - timedelta(minutes=1))
        self.assertEqual(set(self.save(seen)), {"a"})


class 켜_둔_출처만_수집(unittest.TestCase):
    def run_fetch_all(self, enabled):
        called = []
        names = ("fetch_epic_free", "fetch_steam_free", "fetch_cheapshark_deals", "fetch_gog_free",
                 "fetch_indiegala_deals", "fetch_indiegala_free", "fetch_stove_free")
        with contextlib.ExitStack() as stack:
            for name in names:
                stack.enter_context(mock.patch.object(
                    scraper, name, side_effect=lambda n=name: called.append(n) or []))
            data = scraper.fetch_all(enabled)
        return called, data

    def test_꺼_둔_출처에는_요청을_보내지_않는다(self):
        called, data = self.run_fetch_all({"gog", "epic"})
        self.assertEqual(sorted(called), ["fetch_epic_free", "fetch_gog_free"])
        self.assertEqual(set(data), {"gog", "epic"})

    def test_IndieGala를_켜면_두_수집원을_함께_실행한다(self):
        called, data = self.run_fetch_all({"indiegala"})
        self.assertEqual(sorted(called), ["fetch_indiegala_deals", "fetch_indiegala_free"])
        self.assertEqual(set(data), {"indiegala", "indiegala_free"})

    def test_수집은_켜_둔_출처_목록으로_부른다(self):
        env = 수집_환경()
        env.run_scheduler(env.results(), disabled={"steam", "stove"})
        self.assertEqual(env.fetch_args, [set(logic.SOURCE_LABELS) - {"steam", "stove"}])


class IndieGala_CheapShark_수집(unittest.TestCase):
    def test_유료_할인_항목은_돌려주지_않아_메타크리틱도_조회하지_않는다(self):
        # Given: CheapShark가 IndieGala 무료 1개와 50% 할인 1개를 준다
        deals = [
            {"gameID": "1", "storeID": "30", "title": "Free", "savings": "100", "normalPrice": "9.99", "salePrice": "0.00"},
            {"gameID": "2", "storeID": "30", "title": "Half", "savings": "50", "normalPrice": "9.99", "salePrice": "4.99"},
        ]
        pages = [deals, []]
        lookups = []
        with mock.patch.object(scraper, "_get", side_effect=lambda *a, **k: types.SimpleNamespace(json=lambda: pages.pop(0))), \
                mock.patch.object(scraper, "fetch_indiegala_free", return_value=[]), \
                mock.patch.object(scraper, "_cheapshark_metacritic_lookup",
                                  side_effect=lambda title="", **k: lookups.append(title) or (0, "")):
            # When
            data = scraper.fetch_all({"indiegala"})
        # Then
        self.assertEqual([g["title"] for g in data["indiegala"]], ["Free"])
        self.assertEqual(data["indiegala"][0]["platform"], "indiegala")
        self.assertNotIn("Half", lookups)


if __name__ == "__main__":
    unittest.main(verbosity=2)
