"""BDD 스타일 검증: 한국에서 받을 수 있다고 확인된 게임에는 목록에 KO 배지를 붙인다.
수집 때 한국 판매 여부를 확인해 저장하고(Epic, Steam, GOG, CheapShark), 확인하지 못한 게임에는 아무 표시도 하지 않는다."""
import os
import types
import unittest
from unittest import mock

from _stubs import FakeSession, load_model, load_scraper

scraper = load_scraper()
model, _ = load_model()


def resp(body):
    return types.SimpleNamespace(json=lambda: body)


class 저장과_조회(unittest.TestCase):
    class Session(FakeSession):
        def __init__(self, existing=None):
            super().__init__()
            self.existing = existing

        def first(self):
            return self.existing

    def upsert(self, data, existing=None):
        model.F.db.session = self.Session(existing)
        return model.ModelFreeGameItem.upsert(dict({"external_id": "x", "platform": "epic", "title": "T"}, **data))

    def test_확인한_값을_저장하고_목록_데이터에_담는다(self):
        self.assertIs(self.upsert({"kr_available": True}).kr_available, True)
        self.assertIs(self.upsert({"kr_available": False}).kr_available, False)

    def test_확인하지_못한_게임은_값이_없다(self):
        row = self.upsert({})
        self.assertIsNone(row.kr_available)

    def test_이번에_확인하지_못했으면_이전에_확인한_값을_지우지_않는다(self):
        existing = self.upsert({"kr_available": True})
        row = self.upsert({"kr_available": None}, existing=existing)
        self.assertIs(row.kr_available, True)
        row = self.upsert({}, existing=existing)
        self.assertIs(row.kr_available, True)

    def test_새로_확인한_값은_이전_값을_바꾼다(self):
        existing = self.upsert({"kr_available": True})
        self.assertIs(self.upsert({"kr_available": False}, existing=existing).kr_available, False)

    def test_목록_데이터에_kr_available이_들어_있다(self):
        row = self.upsert({"kr_available": True})
        row.created_time = row.updated_time = None
        self.assertIs(row.as_dict()["kr_available"], True)
        self.assertIsNone(self.upsert({}).as_dict()["kr_available"])

    def test_기존_DB에는_kr_available_열을_더한다(self):
        executed = []

        class Conn:
            def execute(self, statement):
                executed.append(statement)
                if str(statement).startswith("PRAGMA"):
                    return types.SimpleNamespace(fetchall=lambda: [(0, "id"), (1, "notified"), (2, "notify_sent"),
                                                                    (3, "notify_failed"), (4, "metacritic_score"),
                                                                    (5, "metacritic_url")])

        class Engine:
            def begin(self):
                outer = self

                class Ctx:
                    def __enter__(self_inner):
                        return Conn()

                    def __exit__(self_inner, *a):
                        return False
                return Ctx()

        import contextlib
        fake_F = types.SimpleNamespace(app=types.SimpleNamespace(app_context=contextlib.nullcontext),
                                       db=types.SimpleNamespace(get_engine=lambda app, bind=None: Engine()))
        with mock.patch.object(model, "F", fake_F), mock.patch.object(model, "text", lambda sql: sql):
            model.ModelFreeGameItem.ensure_schema()
        alters = [str(e) for e in executed if "ADD COLUMN" in str(e)]
        self.assertEqual(len(alters), 1)
        self.assertIn("kr_available BOOLEAN", alters[0])
        self.assertNotIn("DEFAULT", alters[0])  # 기존 행은 '모름(NULL)'으로 둔다


class 목록_화면(unittest.TestCase):
    def template(self):
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        with open(os.path.join(root, "templates", "ff_freegame_main_list.html"), encoding="utf-8") as f:
            return f.read()

    def test_한국에서_받을_수_있다고_확인된_게임에만_KO_배지를_붙인다(self):
        html = self.template()
        self.assertIn("item.kr_available === true", html)
        self.assertIn("ffg-ko", html)
        self.assertIn(">KO<", html)

    def test_KO_배지는_제목_옆에_붙고_확인하지_못한_게임에는_표시하지_않는다(self):
        html = self.template()
        title_line = next(line for line in html.splitlines() if 'class="ffg-title"' in line)
        self.assertIn("koHtml", title_line)
        self.assertNotIn("kr_available === false", html)


STEAM_DETAIL = {"name": "Free G", "type": "game", "is_free": False,
                "price_overview": {"initial": 1999, "final": 0, "discount_percent": 100}}


class 수집_때_확인한다(unittest.TestCase):
    def steam(self, kr):
        with mock.patch.object(scraper, "_steam_kr_available", return_value=kr) as check, \
                mock.patch.object(scraper, "_fetch_steam_search_appids", return_value=[7]), \
                mock.patch.object(scraper, "_fetch_steam_featured_appids", return_value=[]), \
                mock.patch.object(scraper, "_steam_appdetails", return_value=STEAM_DETAIL), \
                mock.patch.object(scraper, "_steam_intro", return_value=""), \
                mock.patch.object(scraper, "_cheapshark_metacritic_lookup", return_value=(0, "")):
            game = scraper.fetch_steam_free()[0]
        check.assert_called_once_with(7)
        return game

    def test_Steam은_수집한_게임마다_한국_판매_여부를_담는다(self):
        self.assertIs(self.steam(True)["kr_available"], True)
        self.assertIs(self.steam(False)["kr_available"], False)

    def test_Steam_조회가_실패하면_값을_담지_않는다(self):
        self.assertNotIn("kr_available", self.steam(None))

    def test_Epic_한국_목록을_받지_못하면_이용_가능으로_표시하지_않는다(self):
        # 모르는 게임에 KO를 붙이면 안 된다. 알림은 값이 False일 때만 빼므로 그대로 간다.
        element = {"id": "e1", "title": "Free Epic", "price": {"totalPrice": {"originalPrice": 1999}},
                   "offerMappings": [{"pageSlug": "free-epic"}],
                   "promotions": {"promotionalOffers": [{"promotionalOffers": [{
                       "startDate": "2026-12-18T16:00:00.000Z", "endDate": "2026-12-25T16:00:00.000Z",
                       "discountSetting": {"discountType": "PERCENTAGE", "discountPercentage": 0}}]}]}}
        body = resp({"data": {"Catalog": {"searchStore": {"elements": [element]}}}})
        with mock.patch.object(scraper, "_get", return_value=body), \
                mock.patch.object(scraper, "_fetch_epic_kr_catalog", return_value=None):
            game = scraper.fetch_epic_free()[0]
        self.assertNotIn("kr_available", game)

    def test_Epic_한국_목록이_있으면_판매_여부를_담는다(self):
        element = {"id": "e1", "title": "Free Epic", "price": {"totalPrice": {"originalPrice": 1999}},
                   "offerMappings": [{"pageSlug": "free-epic"}],
                   "promotions": {"promotionalOffers": [{"promotionalOffers": [{
                       "startDate": "2026-12-18T16:00:00.000Z", "endDate": "2026-12-25T16:00:00.000Z",
                       "discountSetting": {"discountType": "PERCENTAGE", "discountPercentage": 0}}]}]}}
        body = resp({"data": {"Catalog": {"searchStore": {"elements": [element]}}}})
        with mock.patch.object(scraper, "_get", return_value=body), \
                mock.patch.object(scraper, "_fetch_epic_kr_catalog", return_value=({"e1"}, {"free epic"})):
            self.assertIs(scraper.fetch_epic_free()[0]["kr_available"], True)
        with mock.patch.object(scraper, "_get", return_value=body), \
                mock.patch.object(scraper, "_fetch_epic_kr_catalog", return_value=(set(), set())):
            self.assertIs(scraper.fetch_epic_free()[0]["kr_available"], False)


def gog_product(pid, title="Game"):
    return {"id": pid, "title": title, "slug": f"g{pid}", "productType": "game",
            "price": {"finalMoney": {"amount": "0.00"}, "baseMoney": {"amount": "9.99"}}}


class GOG는_한국_목록을_한_번만_받는다(unittest.TestCase):
    def fetch(self, us, kr, title_check=None):
        calls = []

        def get(url, params=None, **kwargs):
            calls.append(dict(params))
            body = {"products": us if params["countryCode"] == "US" else kr}
            if isinstance(kr, Exception) and params["countryCode"] == "KR":
                raise kr
            return resp(body)

        with mock.patch.object(scraper, "_get", get), \
                mock.patch.object(scraper, "_gog_kr_available", title_check or mock.Mock(return_value=None)) as title:
            games = scraper.fetch_gog_free()
        return {g["external_id"]: g.get("kr_available", "없음") for g in games}, calls, title

    def test_한국_무료_목록에_있는_게임은_추가_요청_없이_받을_수_있다고_표시한다(self):
        result, calls, title = self.fetch([gog_product("1"), gog_product("2")], [gog_product("1"), gog_product("2")])
        self.assertEqual(result, {"gog_1": True, "gog_2": True})
        self.assertEqual([c["countryCode"] for c in calls], ["US", "KR"])
        title.assert_not_called()

    def test_한국_목록에_없는_게임만_제목_검색으로_확인한다(self):
        title = mock.Mock(return_value=False)
        result, calls, title = self.fetch([gog_product("1", "A"), gog_product("2", "B")], [gog_product("1", "A")], title)
        self.assertEqual(result, {"gog_1": True, "gog_2": False})
        title.assert_called_once_with("2", "B")

    def test_제목_검색으로도_모르면_표시하지_않는다(self):
        result, _, _ = self.fetch([gog_product("2", "B")], [])
        self.assertEqual(result, {"gog_2": "없음"})

    def test_한국_목록을_받지_못하면_추가_검색_없이_표시하지_않는다(self):
        result, calls, title = self.fetch([gog_product("1")], ConnectionError("down"))
        self.assertEqual(result, {"gog_1": "없음"})
        title.assert_not_called()

    def test_한국_목록의_응답_모양이_다르면_표시하지_않는다(self):
        result, calls, title = self.fetch([gog_product("1")], None)
        self.assertEqual(result, {"gog_1": "없음"})
        title.assert_not_called()


def deal(store, steam_app_id=None, title="Game", game_id="1"):
    return {"storeID": store, "gameID": game_id, "dealID": "d" + game_id, "title": title, "thumb": "",
            "steamAppID": steam_app_id, "savings": "100", "normalPrice": "19.99", "salePrice": "0.00"}


class CheapShark_표시(unittest.TestCase):
    def fetch(self, deals, kr=True):
        pages = iter([deals, []])
        with mock.patch.object(scraper, "_get", lambda url, **kw: resp(next(pages))), \
                mock.patch.object(scraper, "_steam_kr_available", return_value=kr) as check:
            return scraper.fetch_cheapshark_deals(), check

    def test_Steam_앱_번호가_있는_항목은_Steam_한국_판매_여부를_담는다(self):
        games, check = self.fetch([deal("2", "897450")], kr=True)
        self.assertIs(games[0]["kr_available"], True)
        check.assert_called_once_with(897450)
        games, _ = self.fetch([deal("2", "897450")], kr=False)
        self.assertIs(games[0]["kr_available"], False)

    def test_Steam_앱_번호가_없는_항목은_표시하지_않는다(self):
        games, check = self.fetch([deal("2", None)])
        self.assertNotIn("kr_available", games[0])
        check.assert_not_called()

    def test_Epic_상점_항목은_Steam이_아니라_Epic_결과를_따르므로_Steam을_조회하지_않는다(self):
        games, check = self.fetch([deal("25", "897450")])
        self.assertNotIn("kr_available", games[0])
        check.assert_not_called()

    def test_조회가_실패하면_표시하지_않는다(self):
        games, _ = self.fetch([deal("2", "897450")], kr=None)
        self.assertNotIn("kr_available", games[0])

    def test_Epic_상점_항목은_같은_제목의_Epic_결과가_받을_수_있으면_받을_수_있다고_표시한다(self):
        data = {"epic": [{"title": "Alien: Isolation™", "kr_available": True},
                         {"title": "Blocked", "kr_available": False}, {"title": "Unknown"}],
                "cheapshark": [{"external_id": "cs_1_25", "title": " ALIEN isolation"},
                               {"external_id": "cs_2_25", "title": "Blocked"},
                               {"external_id": "cs_3_25", "title": "Unknown"},
                               {"external_id": "cs_4_2", "title": "Alien Isolation"}]}
        scraper._copy_epic_kr_to_cheapshark(data)
        self.assertEqual([g.get("kr_available", "없음") for g in data["cheapshark"]], [True, False, "없음", "없음"])


class 수집_때_확인한_값도_기억한다(unittest.TestCase):
    def setUp(self):
        scraper._KR_LAST_KNOWN.clear()

    def test_수집_때_받을_수_없다고_확인한_뒤_조회가_모두_실패해도_계속_받을_수_없다고_본다(self):
        steam = {"platform": "steam", "external_id": "steam_7", "kr_available": False}
        self.assertIs(scraper.kr_available(steam), False)
        # 다음 수집과 알림 직전 조회가 모두 실패해 값이 없다
        retry = {"platform": "steam", "external_id": "steam_7"}
        with mock.patch.object(scraper, "_steam_kr_available", return_value=None):
            self.assertIs(scraper.kr_available(retry), False)

    def test_Epic_항목도_수집_때_확인한_값을_기억한다(self):
        self.assertIs(scraper.kr_available({"platform": "epic", "external_id": "e1", "kr_available": False}), False)
        self.assertIs(scraper.kr_available({"platform": "epic", "external_id": "e1"}), False)

    def test_CheapShark_Steam_연결_항목은_앱_번호로_다시_조회하고_실패하면_기억한_값을_쓴다(self):
        game = {"platform": "cheapshark", "external_id": "cs_1_2", "steam_app_id": 7}
        with mock.patch.object(scraper, "_steam_kr_available", return_value=False) as check:
            self.assertIs(scraper.kr_available(game), False)
        check.assert_called_once_with(7)
        with mock.patch.object(scraper, "_steam_kr_available", return_value=None):
            self.assertIs(scraper.kr_available(dict(game)), False)

    def test_모르는_게임은_계속_모른다(self):
        self.assertIsNone(scraper.kr_available({"platform": "indiegala", "external_id": "ig_1"}))

    def test_Steam_연결_CheapShark_항목에는_알림_제외에_쓰지_않는_표시를_남긴다(self):
        d = deal("2", "897450")
        game = {"external_id": "cs_1_2", "platform": "cheapshark", "title": "Game"}
        with mock.patch.object(scraper, "_steam_kr_available", return_value=False):
            scraper._mark_cs_steam_kr(game, d)
        self.assertEqual((game["kr_available"], game["steam_app_id"], game["kr_indicative"]), (False, 897450, True))


if __name__ == "__main__":
    unittest.main(verbosity=2)
