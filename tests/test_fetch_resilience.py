"""BDD 스타일 검증: 수집 실패와 결과 없음 구분, 소스별 격리, 메타크리틱 캐시."""
import contextlib
import types
import unittest
from unittest import mock

from _stubs import load_logic, load_scraper

scraper = load_scraper()
logic = load_logic()


def steam_detail(name, initial=1999, final=0, discount=100):
    return {"name": name, "type": "game", "is_free": False,
            "price_overview": {"initial": initial, "final": final, "discount_percent": discount}}


class 소스별_격리(unittest.TestCase):
    def test_한_소스가_예외를_던져도_나머지_소스는_수집된다(self):
        # Given: Epic 수집이 예외로 실패하고 GOG는 정상
        gog_item = {"external_id": "gog_1", "title": "G", "metacritic_score": 1}
        patches = {name: mock.patch.object(scraper, name, return_value=[]) for name in (
            "fetch_steam_free", "fetch_cheapshark_deals", "fetch_indiegala_deals",
            "fetch_indiegala_free", "fetch_stove_free")}
        with contextlib.ExitStack() as stack:
            for p in patches.values():
                stack.enter_context(p)
            stack.enter_context(mock.patch.object(scraper, "fetch_epic_free", side_effect=RuntimeError("boom")))
            stack.enter_context(mock.patch.object(scraper, "fetch_gog_free", return_value=[gog_item]))
            # When
            data = scraper.fetch_all()
        # Then: Epic은 실패(None)로 표시되고 GOG 결과는 남는다
        self.assertIsNone(data["epic"])
        self.assertEqual(data["gog"], [gog_item])
        self.assertEqual(data["steam"], [])

    def test_Steam_후보_하나가_예외를_던져도_다른_후보는_결과에_남는다(self):
        # Given: 첫 후보는 가격 정보가 깨져 있어(None) 계산 중 예외가 난다
        details = {1: steam_detail("Broken", initial=None), 2: steam_detail("Good")}
        with mock.patch.object(scraper, "_fetch_steam_search_appids", return_value=[1, 2]), \
                mock.patch.object(scraper, "_fetch_steam_featured_appids", return_value=[]), \
                mock.patch.object(scraper, "_steam_appdetails", side_effect=lambda aid: details[aid]), \
                mock.patch.object(scraper, "_cheapshark_metacritic_lookup", return_value=(0, "")):
            # When
            games = scraper.fetch_steam_free()
        # Then
        self.assertEqual([g["title"] for g in games], ["Good"])


class 수집_실패는_예외로_알린다(unittest.TestCase):
    def test_GOG_요청이_실패하면_빈_목록이_아니라_실패로_알린다(self):
        with mock.patch.object(scraper, "_get", side_effect=OSError("timeout")):
            with self.assertRaises(scraper.FetchError):
                scraper.fetch_gog_free()

    def test_Epic_요청이_실패하면_실패로_알린다(self):
        with mock.patch.object(scraper, "_get", side_effect=OSError("timeout")):
            with self.assertRaises(scraper.FetchError):
                scraper.fetch_epic_free()

    def test_CheapShark_요청이_실패하면_실패로_알린다(self):
        with mock.patch.object(scraper, "_get", side_effect=OSError("timeout")):
            with self.assertRaises(scraper.FetchError):
                scraper.fetch_cheapshark_deals()
            with self.assertRaises(scraper.FetchError):
                scraper.fetch_indiegala_deals()


class _Query:
    def __init__(self, rows=None):
        self.rows = rows or []

    def filter_by(self, **kwargs):
        return self

    def all(self):
        return self.rows


class _Items:
    external_id = notified = is_free_period = None

    def __init__(self):
        self.replaced = {}
        self.marked = []

    def replace_source_items(self, source, items):
        self.replaced[source] = list(items)

    def ensure_schema(self):
        pass

    def delete_not_in_sources(self, sources):
        pass

    def mark_notified(self, items):
        self.marked.extend(items)


class _Settings:
    def __init__(self):
        self.values = {f"source_{s}_enabled": "True" for s in logic.SOURCE_LABELS}
        self.values["notify_enabled"] = "False"

    def get(self, key):
        return self.values.get(key, "")

    def set(self, key, value):
        self.values[key] = value


class _FetchLog:
    saved = []

    def __init__(self, source, status, message="", count=0):
        self.args = (source, status, message, count)

    def save(self):
        _FetchLog.saved.append(self.args)


class 실패한_소스의_기존_데이터는_유지된다(unittest.TestCase):
    def test_수집에_실패한_소스는_DB를_비우지_않고_성공한_소스만_갱신한다(self):
        # Given: Epic 수집은 실패(None), GOG는 무료 게임 1개
        gog_item = {"external_id": "gog_1", "platform": "gog", "title": "G",
                    "is_free_period": True, "current_price": 0.0}
        results = {"epic": None, "steam": [], "cheapshark": [], "gog": [gog_item],
                   "indiegala": [], "indiegala_free": [], "stove": []}
        items = _Items()
        fake_F = types.SimpleNamespace(
            app=types.SimpleNamespace(app_context=contextlib.nullcontext),
            db=types.SimpleNamespace(session=types.SimpleNamespace(query=lambda *a: _Query())),
        )
        _FetchLog.saved = []
        with mock.patch.object(logic, "F", fake_F), \
                mock.patch.object(logic, "ModelFreeGameItem", items), \
                mock.patch.object(logic, "ModelSetting", _Settings()), \
                mock.patch.object(logic, "ModelFetchLog", _FetchLog), \
                mock.patch.object(logic.scraper, "fetch_all", lambda: results, create=True):
            # When
            logic.Logic.scheduler_function(None)
        # Then: Epic은 건드리지 않고, GOG와 결과가 비어 있던 정상 소스는 갱신된다
        self.assertNotIn("epic", items.replaced)
        self.assertEqual([i["external_id"] for i in items.replaced["gog"]], ["gog_1"])
        self.assertEqual(items.replaced["steam"], [])
        self.assertIn(("epic", "error"), [(s, st) for s, st, _, _ in _FetchLog.saved])

    def test_IndieGala는_두_수집원_중_하나라도_실패하면_유지된다(self):
        self.assertEqual(logic._failed_sources({"indiegala_free": None, "indiegala": []}), {"indiegala"})
        self.assertEqual(logic._failed_sources({"epic": [], "gog": []}), set())


class 메타크리틱_캐시(unittest.TestCase):
    def setUp(self):
        scraper._MC_CACHE.clear()

    def test_조회가_예외로_실패하면_캐시하지_않고_다음에_다시_조회한다(self):
        # Given: 첫 조회는 네트워크 오류, 두 번째는 점수 있는 응답
        deal = {"metacriticScore": "88", "metacriticLink": "/game/x"}
        responses = [OSError("timeout"), types.SimpleNamespace(json=lambda: [deal])]

        def fake_get(url, **kwargs):
            r = responses.pop(0)
            if isinstance(r, Exception):
                raise r
            return r

        with mock.patch.object(scraper, "_get", side_effect=fake_get):
            first = scraper._cheapshark_metacritic_lookup("X", steam_appid=10)
            second = scraper._cheapshark_metacritic_lookup("X", steam_appid=10)
        # Then
        self.assertEqual(first[0], 0)
        self.assertEqual(second[0], 88)

    def test_캐시는_상한을_넘지_않는다(self):
        with mock.patch.object(scraper, "_MC_CACHE_MAX", 3), \
                mock.patch.object(scraper, "_get", return_value=types.SimpleNamespace(json=lambda: [])):
            for i in range(10):
                scraper._cheapshark_metacritic_lookup(f"T{i}", steam_appid=i + 1)
        self.assertLessEqual(len(scraper._MC_CACHE), 3)


if __name__ == "__main__":
    unittest.main(verbosity=2)
