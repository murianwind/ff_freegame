"""BDD 스타일 검증: 수집 실패와 결과 없음 구분, 소스별 격리, 메타크리틱 캐시."""
import contextlib
from datetime import datetime, timedelta
import importlib.util
import sys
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
    def __init__(self, rows=None, platform=None):
        self.rows = rows or []
        self.platform = platform
        self.matched = True

    def filter_by(self, **kwargs):
        self.matched = self.platform is None or kwargs.get("platform") == self.platform
        return self

    def all(self):
        return self.rows if self.matched else []


class _Items:
    external_id = notified = is_free_period = None

    def __init__(self):
        self.replaced = {}
        self.options = {}
        self.marked = []

    def replace_source_items(self, source, items, keep_ids=(), delete_missing=True, expired_ids=()):
        self.replaced[source] = list(items)
        self.options[source] = {"keep_ids": set(keep_ids), "delete_missing": delete_missing}
        if expired_ids:
            self.options[source]["expired_ids"] = set(expired_ids)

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


class _TrackingLock:
    """잡혀 있는 동안 held가 True인 잠금."""

    def __init__(self):
        self.held = False

    def __enter__(self):
        self.held = True

    def __exit__(self, *exc):
        self.held = False
        return False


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

    def run_scheduler(self, results):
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
                mock.patch.object(logic, "_load_indiegala_seen", lambda: {}), \
                mock.patch.object(logic, "_save_indiegala_seen", lambda seen: None), \
                mock.patch.object(logic.scraper, "fetch_all", lambda: results, create=True):
            logic.Logic.scheduler_function(None)
        return items

    @staticmethod
    def empty_results(**overrides):
        results = {"epic": [], "steam": [], "cheapshark": [], "gog": [],
                   "indiegala": [], "indiegala_free": [], "stove": []}
        results.update(overrides)
        return results

    def test_예정으로_알린_Epic_게임이_무료로_열리면_채널_기록을_지우고_다시_알린다(self):
        # Given: 예정 상태로 이미 알림이 나간 Epic 게임(notified=True, was_free=False)
        epic = {"external_id": "e1", "platform": "epic", "title": "E", "is_free_period": True, "current_price": 0.0}
        items = _Items()
        fake_F = types.SimpleNamespace(
            app=types.SimpleNamespace(app_context=contextlib.nullcontext),
            db=types.SimpleNamespace(session=types.SimpleNamespace(query=lambda *a: _Query([("e1", True, False)], platform="epic"))),
        )
        with mock.patch.object(logic, "F", fake_F), \
                mock.patch.object(logic, "ModelFreeGameItem", items), \
                mock.patch.object(logic, "ModelSetting", _Settings()), \
                mock.patch.object(logic, "ModelFetchLog", _FetchLog), \
                mock.patch.object(logic, "_load_indiegala_seen", lambda: {}), \
                mock.patch.object(logic, "_save_indiegala_seen", lambda seen: None), \
                mock.patch.object(logic.scraper, "fetch_all", lambda: self.empty_results(epic=[epic]), create=True):
            # When
            logic.Logic.scheduler_function(None)
        # Then
        saved = items.replaced["epic"][0]
        self.assertTrue(saved["is_new"])
        self.assertTrue(saved["reset_notify"])

    def test_예정_알림이_일부_채널만_나간_Epic_게임이_무료로_열려도_채널_기록을_지우고_재시도를_취소한다(self):
        # Given: 예정 알림이 한 채널만 성공해 notified=False로 남은 Epic 게임
        epic = {"external_id": "e1", "platform": "epic", "title": "E", "is_free_period": True, "current_price": 0.0}
        items = _Items()
        cancelled = []
        fake_F = types.SimpleNamespace(
            app=types.SimpleNamespace(app_context=contextlib.nullcontext),
            db=types.SimpleNamespace(session=types.SimpleNamespace(
                query=lambda *a: _Query([("e1", False, False)], platform="epic"))),
        )
        lock = _TrackingLock()
        queue = types.SimpleNamespace(cancel=lambda game: cancelled.append((game["external_id"], lock.held)))
        replaced_under_lock = []
        original_replace = items.replace_source_items

        def replace(source, rows, **kwargs):
            replaced_under_lock.append((source, lock.held))
            original_replace(source, rows, **kwargs)

        items.replace_source_items = replace
        with mock.patch.object(logic, "F", fake_F), \
                mock.patch.object(logic, "ModelFreeGameItem", items), \
                mock.patch.object(logic, "ModelSetting", _Settings()), \
                mock.patch.object(logic, "ModelFetchLog", _FetchLog), \
                mock.patch.object(logic, "_retry_queue", queue), \
                mock.patch.object(logic, "_notify_lock", lock), \
                mock.patch.object(logic, "_load_indiegala_seen", lambda: {}), \
                mock.patch.object(logic, "_save_indiegala_seen", lambda seen: None), \
                mock.patch.object(logic.scraper, "fetch_all", lambda *a: self.empty_results(epic=[epic]), create=True):
            logic.Logic.scheduler_function(None)
        saved = items.replaced["epic"][0]
        self.assertTrue(saved["is_new"])
        self.assertTrue(saved["reset_notify"])
        # Then: 재시도 취소와 채널 기록 초기화가 모두 수집 쪽 잠금 안에서 일어난다
        self.assertEqual(cancelled, [("e1", True)])
        self.assertIn(("epic", True), replaced_under_lock)

    def test_IndieGala_한쪽_수집원만_실패하면_성공한_쪽은_저장하고_삭제는_하지_않는다(self):
        # Given: CheapShark 경유 IndieGala는 성공(무료 1개), freebies 페이지는 실패
        ig = {"external_id": "cs_1_30", "platform": "indiegala", "title": "I",
              "is_free_period": True, "current_price": 0.0}
        # When
        items = self.run_scheduler(self.empty_results(indiegala=[ig], indiegala_free=None))
        # Then
        self.assertEqual([i["external_id"] for i in items.replaced["indiegala"]], ["cs_1_30"])
        self.assertFalse(items.options["indiegala"]["delete_missing"])
        self.assertTrue(items.options["gog"]["delete_missing"])

    def test_IndieGala_두_수집원이_모두_실패하면_건드리지_않는다(self):
        items = self.run_scheduler(self.empty_results(indiegala=None, indiegala_free=None))
        self.assertNotIn("indiegala", items.replaced)

    def test_상태를_확인하지_못한_게임의_기존_행은_지우지_않는다(self):
        # Given: Steam 결과는 비었지만 두 후보의 상세 조회가 실패했다
        steam = scraper.FetchResult([], keep_ids={"steam_1", "steam_3"})
        # When
        items = self.run_scheduler(self.empty_results(steam=steam))
        # Then
        self.assertEqual(items.replaced["steam"], [])
        self.assertEqual(items.options["steam"], {"keep_ids": {"steam_1", "steam_3"}, "delete_missing": True})

    def test_일부만_읽은_소스는_저장만_하고_삭제는_하지_않는다(self):
        stove = scraper.FetchResult([], complete=False)
        items = self.run_scheduler(self.empty_results(stove=stove))
        self.assertFalse(items.options["stove"]["delete_missing"])
        self.assertIn(("stove", "partial"), [(s, st) for s, st, _, _ in _FetchLog.saved])


class Steam_상세_조회_실패(unittest.TestCase):
    def test_요청_예외는_삼키지_않고_올린다(self):
        with mock.patch.object(scraper, "_get", side_effect=OSError("429")):
            with self.assertRaises(OSError):
                scraper._steam_appdetails(1)

    def test_Steam이_success_false로_답하면_무료_아님으로_본다(self):
        resp = types.SimpleNamespace(json=lambda: {"1": {"success": False}})
        with mock.patch.object(scraper, "_get", return_value=resp):
            self.assertIsNone(scraper._steam_appdetails(1))

    def test_상세_조회에_실패한_후보는_결과에서_빠지고_기존_행_보존_대상이_된다(self):
        # Given: 후보 1은 요청 실패, 2는 무료, 3은 가격 정보가 깨져 있다
        def detail(aid):
            if aid == 1:
                raise OSError("429 Too Many Requests")
            return steam_detail("Good") if aid == 2 else steam_detail("Broken", initial=None)

        with mock.patch.object(scraper, "_fetch_steam_search_appids", return_value=[1, 2, 3]), \
                mock.patch.object(scraper, "_fetch_steam_featured_appids", return_value=[]), \
                mock.patch.object(scraper, "_steam_appdetails", side_effect=detail), \
                mock.patch.object(scraper, "_cheapshark_metacritic_lookup", return_value=(0, "")):
            # When
            games = scraper.fetch_steam_free()
        # Then
        self.assertEqual([g["external_id"] for g in games], ["steam_2"])
        self.assertEqual(games.keep_ids, {"steam_1", "steam_3"})
        self.assertTrue(games.complete)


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


HAS_BS4 = importlib.util.find_spec("bs4") is not None
STOVE_JSON = ('<script type="application/json">{"list": [{"productNo": 123, "productName": "Free Game",'
              ' "originPrice": 15000, "salePrice": 0}]}</script>')


class _StoveSession:
    def __init__(self, pages):
        self.pages = pages

    def get(self, url, **kwargs):
        if url not in self.pages:
            raise OSError(f"failed: {url}")
        return types.SimpleNamespace(text=self.pages[url], raise_for_status=lambda: None)


@unittest.skipUnless(HAS_BS4, "beautifulsoup4 필요")
class STOVE_부분_실패(unittest.TestCase):
    def run_stove(self, pages):
        with mock.patch.object(scraper.requests, "Session", lambda: _StoveSession(pages), create=True):
            return scraper.fetch_stove_free()

    def test_상세_페이지_조회가_실패한_게임은_기존_행_보존_대상이_된다(self):
        games = self.run_stove({"https://store.onstove.com/ko/store/Discount_Mall": STOVE_JSON})
        self.assertEqual(list(games), [])
        self.assertEqual(games.keep_ids, {"stove_123"})

    def test_앞_목록_페이지가_실패하고_뒤_페이지에서_찾으면_일부만_읽은_결과다(self):
        games = self.run_stove({
            "https://store.onstove.com/ko/store/stoveindie": STOVE_JSON,
            "https://store.onstove.com/ko/games/123": "<div>-100% ₩15,000 ₩0</div>",
        })
        self.assertEqual([g["external_id"] for g in games], ["stove_123"])
        self.assertFalse(games.complete)

    def test_BeautifulSoup이_없으면_결과_없음이_아니라_실패다(self):
        with mock.patch.dict(sys.modules, {"bs4": None}):
            with self.assertRaises(scraper.FetchError):
                scraper.fetch_stove_free()


class Steam_검색_의존성(unittest.TestCase):
    def test_BeautifulSoup이_없으면_Steam_검색은_결과_없음이_아니라_실패다(self):
        with mock.patch.dict(sys.modules, {"bs4": None}):
            with self.assertRaises(scraper.FetchError):
                scraper._fetch_steam_search_appids()


class IndieGala_표시_기간(unittest.TestCase):
    def test_처음_본_지_14일이_지난_기존_행은_결과에서_빼고_만료_대상으로_알린다(self):
        # Given: 15일 전에 처음 본 게임과 3일 전에 처음 본 게임이 저장돼 있고 둘 다 다시 수집됐다
        now = datetime.now()
        rows = [types.SimpleNamespace(external_id="ig_old", created_time=now, updated_time=now),
                types.SimpleNamespace(external_id="ig_new", created_time=now, updated_time=now)]
        seen = {"ig_old": (now - timedelta(days=15)).isoformat(), "ig_new": (now - timedelta(days=3)).isoformat()}
        fake_F = types.SimpleNamespace(db=types.SimpleNamespace(
            session=types.SimpleNamespace(query=lambda *a: _Query(rows))))
        items = [{"external_id": "ig_old"}, {"external_id": "ig_new"}]
        with mock.patch.object(logic, "F", fake_F), \
                mock.patch.object(logic, "ModelFreeGameItem", _Items()), \
                mock.patch.object(logic, "_load_indiegala_seen", lambda: dict(seen)), \
                mock.patch.object(logic, "_save_indiegala_seen", lambda value: None):
            # When
            filtered, expired = logic._filter_indiegala_items(items)
        # Then
        self.assertEqual([i["external_id"] for i in filtered], ["ig_new"])
        self.assertEqual(expired, {"ig_old"})

    def test_일부만_읽은_IndieGala도_만료_대상은_지우도록_넘긴다(self):
        runner = 실패한_소스의_기존_데이터는_유지된다()
        with mock.patch.object(logic, "_filter_indiegala_items", lambda items: (items, {"ig_old"})):
            items = runner.run_scheduler(runner.empty_results(indiegala=[], indiegala_free=None))
        self.assertEqual(items.options["indiegala"]["expired_ids"], {"ig_old"})
        self.assertFalse(items.options["indiegala"]["delete_missing"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
