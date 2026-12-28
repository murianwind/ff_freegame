"""BDD 스타일 검증: 켜 둔 출처만 수집한다."""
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
    """query(Model) 은 행 객체를, query(열, 열) 은 (external_id, notified) 튜플을 준다."""

    def __init__(self, rows, columns):
        self.rows, self.columns, self.platform = rows, columns, None

    def filter_by(self, platform=None, **kwargs):
        self.platform = platform
        return self

    def all(self):
        rows = [row for row in self.rows if row.platform == self.platform]
        if self.columns:
            return [(row.external_id, row.notified) for row in rows]
        return rows


class _Items:
    external_id = notified = is_free_period = None

    def __init__(self):
        self.replaced, self.options, self.marked = {}, {}, []

    def replace_source_items(self, source, items, keep_ids=(), delete_missing=True):
        self.replaced[source] = list(items)
        self.options[source] = {"delete_missing": delete_missing}

    def ensure_schema(self):
        pass

    def delete_not_in_sources(self, sources):
        pass

    def mark_notified(self, items):
        self.marked.extend(item["external_id"] for item in items)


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
    def run_scheduler(self, results, rows=(), disabled=(), settings=None):
        self.items = _Items()
        self.settings = _Settings(disabled)
        self.settings.values.update(settings or {})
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
                mock.patch.object(logic, "ModelSetting", self.settings), \
                mock.patch.object(logic, "ModelFetchLog", _FetchLog), \
                mock.patch.object(logic.scraper, "fetch_all", fetch_all, create=True):
            logic.Logic.scheduler_function(types.SimpleNamespace(_notify=lambda games: None))

    @staticmethod
    def results(**overrides):
        data = {"epic": [], "steam": [], "cheapshark": [], "gog": [], "indiegala": [], "indiegala_free": []}
        data.update(overrides)
        return data


class IndieGala_꺼짐(수집_환경):
    def test_IndieGala가_꺼져_있으면_수집_결과를_저장하지_않는다(self):
        self.run_scheduler(self.results(indiegala=[ig("a")]), disabled={"indiegala"})
        self.assertNotIn("indiegala", self.items.replaced)


class 켜_둔_출처만_수집(unittest.TestCase):
    def run_fetch_all(self, enabled):
        called = []
        names = ("fetch_epic_free", "fetch_steam_free", "fetch_cheapshark_deals", "fetch_gog_free",
                 "fetch_indiegala_deals", "fetch_indiegala_free")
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
        env.run_scheduler(env.results(), disabled={"steam", "gog"})
        self.assertEqual(env.fetch_args, [set(logic.SOURCE_LABELS) - {"steam", "gog"}])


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
