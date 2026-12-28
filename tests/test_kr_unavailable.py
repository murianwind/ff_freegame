"""BDD 스타일 검증: 한국에서 받을 수 없는 게임은 목록에는 그대로 두고 알림에서만 뺀다(Epic, Steam, GOG, CheapShark의 Epic 상점 항목)."""
import os
import types
import unittest
from unittest import mock

import test_notify_retry as base
from _stubs import load_logic, load_scraper

scraper = load_scraper()
logic = load_logic()


def steam_response(entries):
    """cc에 따라 appdetails 응답을 돌려주는 가짜 _get. entries: {cc: 응답 본문 또는 예외}"""
    def get(url, params=None, **kwargs):
        value = entries[params["cc"]]
        if isinstance(value, Exception):
            raise value
        return types.SimpleNamespace(json=lambda: value)
    return get


def steam_entry(appid, success):
    return {str(appid): {"success": success, "data": {"name": "G"} if success else None}}


class Steam_한국_판매_여부(unittest.TestCase):
    def check(self, kr):
        with mock.patch.object(scraper, "_get", steam_response({"kr": kr})):
            return scraper._steam_kr_available(7)

    def test_한국_조회가_success_false면_판매하지_않는_게임이다(self):
        self.assertIs(self.check(steam_entry(7, False)), False)

    def test_한국_조회가_success_true면_받을_수_있다(self):
        self.assertIs(self.check(steam_entry(7, True)), True)

    def test_조회가_실패하거나_응답에_항목이_없으면_알_수_없음이다(self):
        self.assertIsNone(self.check(ConnectionError("down")))
        self.assertIsNone(self.check({}))

    def test_한국_기준으로_조회한다(self):
        calls = []

        def get(url, params=None, **kwargs):
            calls.append(params)
            return types.SimpleNamespace(json=lambda: steam_entry(7, True))

        with mock.patch.object(scraper, "_get", get):
            scraper._steam_kr_available(7)
        self.assertEqual((calls[0]["appids"], calls[0]["cc"]), (7, "kr"))


class 수집_때는_조회하지_않는다(unittest.TestCase):
    def test_Steam과_GOG_수집은_한국_조회를_하지_않아_옵션이_꺼져_있어도_요청이_늘지_않는다(self):
        detail = {"name": "Free G", "type": "game", "is_free": False,
                  "price_overview": {"initial": 1999, "final": 0, "discount_percent": 100}}
        product = {"id": "42", "title": "Some Game", "slug": "some_game", "productType": "game",
                   "price": {"finalMoney": {"amount": "0.00"}, "baseMoney": {"amount": "9.99"}}}
        with mock.patch.object(scraper, "_steam_kr_available") as steam_kr, \
                mock.patch.object(scraper, "_gog_kr_available") as gog_kr, \
                mock.patch.object(scraper, "_fetch_steam_search_appids", return_value=[7]), \
                mock.patch.object(scraper, "_fetch_steam_featured_appids", return_value=[]), \
                mock.patch.object(scraper, "_steam_appdetails", return_value=detail), \
                mock.patch.object(scraper, "_cheapshark_metacritic_lookup", return_value=(0, "")), \
                mock.patch.object(scraper, "_get", return_value=types.SimpleNamespace(json=lambda: {"products": [product]})):
            steam = scraper.fetch_steam_free()[0]
            gog = scraper.fetch_gog_free()[0]
        steam_kr.assert_not_called()
        gog_kr.assert_not_called()
        self.assertNotIn("kr_available", steam)
        self.assertNotIn("kr_available", gog)


class 알림_때_한국_판매_여부(unittest.TestCase):
    def setUp(self):
        scraper._KR_LAST_KNOWN.clear()

    def test_수집_때_이미_표시된_값이_있으면_그대로_쓴다(self):
        self.assertIs(scraper.kr_available({"platform": "epic", "external_id": "e", "kr_available": False}), False)
        self.assertIs(scraper.kr_available({"platform": "epic", "external_id": "e", "kr_available": True}), True)

    def test_Steam_게임은_앱_번호로_한국_조회를_한다(self):
        with mock.patch.object(scraper, "_steam_kr_available", return_value=False) as check:
            result = scraper.kr_available({"platform": "steam", "external_id": "steam_7"})
        self.assertIs(result, False)
        check.assert_called_once_with(7)

    def test_GOG_게임은_상품_번호와_제목으로_조회한다(self):
        with mock.patch.object(scraper, "_gog_kr_available", return_value=False) as check:
            result = scraper.kr_available({"platform": "gog", "external_id": "gog_42", "title": "Some Game"})
        self.assertIs(result, False)
        check.assert_called_once_with("42", "Some Game")

    def test_한국_판매_정보가_없는_출처는_판단하지_않는다(self):
        self.assertIsNone(scraper.kr_available({"platform": "indiegala", "external_id": "ig_1"}))
        self.assertIsNone(scraper.kr_available({"platform": "steam", "external_id": "steam_bad"}))

    def test_조회가_한_번_실패해도_이전에_확인한_값을_쓴다(self):
        game = {"platform": "steam", "external_id": "steam_7"}
        with mock.patch.object(scraper, "_steam_kr_available", return_value=False):
            scraper.kr_available(game)
        with mock.patch.object(scraper, "_steam_kr_available", return_value=None):
            self.assertIs(scraper.kr_available(game), False)

    def test_이전_확인값은_7일이_지나면_쓰지_않고_새로_확인한_값으로_바뀐다(self):
        game = {"platform": "steam", "external_id": "steam_7"}
        with mock.patch.object(scraper, "_steam_kr_available", return_value=False):
            scraper.kr_available(game)
        key = ("steam", "steam_7")
        value, _ = scraper._KR_LAST_KNOWN[key]
        scraper._KR_LAST_KNOWN[key] = (value, 0)
        with mock.patch.object(scraper, "_steam_kr_available", return_value=None):
            self.assertIsNone(scraper.kr_available(game))
        with mock.patch.object(scraper, "_steam_kr_available", return_value=True):
            self.assertIs(scraper.kr_available(game), True)
        with mock.patch.object(scraper, "_steam_kr_available", return_value=None):
            self.assertIs(scraper.kr_available(game), True)


def gog_search(us_ids, kr_ids, fail=None):
    """country에 따라 GOG 제목 검색 결과를 돌려주는 가짜 _get."""
    def get(url, params=None, **kwargs):
        if fail == params["countryCode"]:
            raise ConnectionError("down")
        ids = {"US": us_ids, "KR": kr_ids}[params["countryCode"]]
        return types.SimpleNamespace(json=lambda: {"products": [{"id": i, "title": "x"} for i in ids]})
    return get


class GOG_한국_판매_여부(unittest.TestCase):
    def check(self, **kwargs):
        with mock.patch.object(scraper, "_get", gog_search(**kwargs)):
            return scraper._gog_kr_available("42", "Some Game")

    def test_미국_검색에는_있는데_한국_검색에는_없으면_판매하지_않는다(self):
        self.assertIs(self.check(us_ids=["42", "1"], kr_ids=["1", "2"]), False)

    def test_두_검색에_모두_있으면_받을_수_있다(self):
        self.assertIs(self.check(us_ids=["42"], kr_ids=["42"]), True)

    def test_미국_검색에서도_못_찾으면_검색을_믿을_수_없어_알_수_없음이다(self):
        self.assertIsNone(self.check(us_ids=["1"], kr_ids=["1"]))

    def test_조회가_실패하면_알_수_없음이다(self):
        self.assertIsNone(self.check(us_ids=["42"], kr_ids=["42"], fail="KR"))
        self.assertIsNone(self.check(us_ids=["42"], kr_ids=["42"], fail="US"))

    def test_응답_모양이_다르면_알_수_없음이다(self):
        get = lambda url, params=None, **kwargs: types.SimpleNamespace(json=lambda: {"unexpected": 1})
        with mock.patch.object(scraper, "_get", get):
            self.assertIsNone(scraper._gog_kr_available("42", "Some Game"))


def cs(ext, title):
    return {"external_id": ext, "platform": "cheapshark", "title": title}


class CheapShark_Epic_상점_항목(unittest.TestCase):
    def collect(self, epic, cheapshark):
        data = {"epic": epic, "cheapshark": cheapshark}
        with mock.patch.object(scraper, "_SOURCE_FETCHERS", {
                "epic": {"epic": "fetch_epic_free"}, "cheapshark": {"cheapshark": "fetch_cheapshark_deals"}}), \
                mock.patch.object(scraper, "fetch_epic_free", return_value=data["epic"]), \
                mock.patch.object(scraper, "fetch_cheapshark_deals", return_value=data["cheapshark"]), \
                mock.patch.object(scraper, "_enrich_metacritic", side_effect=lambda items: items):
            return scraper.fetch_all()["cheapshark"]

    def test_Epic이_한국_미출시로_판정한_제목은_Epic_상점_항목에도_같이_표시한다(self):
        epic = [{"external_id": "e1", "title": "Foo Game", "kr_available": False},
                {"external_id": "e2", "title": "Bar", "kr_available": True}]
        items = self.collect(epic, [cs("cs_1_25", "foo game"), cs("cs_2_25", "Bar"), cs("cs_3_25", "Other")])
        self.assertEqual([i.get("kr_available") for i in items], [False, None, None])

    def test_Epic_상점이_아닌_항목은_제목이_같아도_건드리지_않는다(self):
        epic = [{"external_id": "e1", "title": "Foo Game", "kr_available": False}]
        items = self.collect(epic, [cs("cs_1_7", "Foo Game")])
        self.assertNotIn("kr_available", items[0])

    def test_Epic_수집이_실패하면_표시하지_않는다(self):
        items = self.collect(None, [cs("cs_1_25", "Foo Game")])
        self.assertNotIn("kr_available", items[0])


class 알림에서_한국_미출시_게임_제외(base.알림_환경):
    def setUp(self):
        super().setUp()
        self.settings.values["notify_telegram_bot_token"] = ""
        # logic 테스트는 빈 가짜 scraper 모듈을 쓰므로 실제 판정 함수를 연결한다.
        patcher = mock.patch.object(base.logic.scraper, "kr_available", scraper.kr_available, create=True)
        patcher.start()
        self.addCleanup(patcher.stop)

    def titles(self):
        return [e["title"] for body in (b for ch, b in self.poster.posts if ch == "discord") for e in body["embeds"]]

    def games(self):
        items = [base.game("s", title="Steam Blocked", platform="steam"),
                 base.game("g", title="Gog Blocked", platform="gog"),
                 base.game("c", title="Cs Blocked", platform="cheapshark"),
                 base.game("ok", title="Fine", platform="steam"),
                 base.game("unknown", title="Unknown", platform="gog")]
        for item in items[:3]:
            item["kr_available"] = False
        items[3]["kr_available"] = True
        return items

    def test_옵션을_켜면_플랫폼과_상관없이_한국에서_받을_수_없는_게임은_알리지_않는다(self):
        self.settings.values["notify_exclude_epic_kr_unavailable"] = "True"
        self.notify(self.games())
        self.assertEqual(sorted(self.titles()), ["🆕 Fine", "🆕 Unknown"])

    def test_옵션을_끄면_모두_알린다(self):
        self.notify(self.games())
        self.assertEqual(len(self.titles()), 5)

    def test_표시가_없는_Steam_GOG_게임은_옵션이_켜져_있을_때만_알림_직전에_조회한다(self):
        lookups = []

        def check(game):
            lookups.append(game["external_id"])
            return False if game["external_id"].startswith("s") else None

        def items(suffix=""):
            return [base.game("s" + suffix, title="Steam Blocked", platform="steam"),
                    base.game("ok" + suffix, title="Fine", platform="steam")]

        # 옵션이 꺼져 있으면 조회하지 않고 모두 알린다
        with mock.patch.object(base.logic.scraper, "kr_available", side_effect=check, create=True):
            self.notify(items())
        self.assertEqual((lookups, len(self.titles())), ([], 2))
        # 옵션을 켜면 알릴 게임만 조회하고, 확인된 게임만 뺀다
        self.settings.values["notify_exclude_epic_kr_unavailable"] = "True"
        self.poster.posts.clear()
        with mock.patch.object(base.logic.scraper, "kr_available", side_effect=check, create=True):
            self.notify(items("2"))
        self.assertEqual(lookups, ["s2", "ok2"])
        self.assertEqual(self.titles(), ["🆕 Fine"])

    def test_Epic_전용_함수는_남아_있지_않다(self):
        self.assertFalse(hasattr(logic, "_is_epic_kr_unavailable"))


class 설정_화면_문구(unittest.TestCase):
    def setting_line(self):
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        with open(os.path.join(root, "templates", "ff_freegame_main_setting.html"), encoding="utf-8") as f:
            return next(line for line in f if "notify_exclude_epic_kr_unavailable" in line)

    def test_설정_이름은_그대로_두고_문구는_Epic_Steam_GOG를_모두_안내한다(self):
        # 저장된 설정값이 이어지도록 키는 바꾸지 않는다.
        line = self.setting_line()
        for store in ("Epic", "Steam", "GOG"):
            self.assertIn(store, line)
        self.assertIn("목록에는 그대로 표시되며 알림만 제외됩니다.", line)
        # Epic 수집을 꺼 두면 CheapShark의 Epic 상점 항목은 판정할 수 없다는 조건을 알린다
        self.assertIn("Epic 수집을 켜 둔 경우", line)


if __name__ == "__main__":
    unittest.main(verbosity=2)
