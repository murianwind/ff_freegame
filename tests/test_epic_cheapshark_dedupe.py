"""BDD 스타일 검증: Epic과 CheapShark(Epic 상점 항목)에 같은 게임이 올라오면 알림은 한 번만 보낸다. 목록은 그대로 둔다."""
import unittest
from unittest import mock

import test_notify_retry as base
from _stubs import load_scraper


def epic(ext, title, is_new=True):
    return base.game(ext, title=title, platform="epic", is_new=is_new)


def cheapshark(ext, title, is_new=True):
    return base.game(ext, title=title, platform="cheapshark", is_new=is_new)


class 같은_게임은_한_번만_알린다(base.알림_환경):
    def setUp(self):
        super().setUp()
        self.settings.values["notify_telegram_bot_token"] = ""

    def titles(self):
        return [e["title"] for ch, body in self.poster.posts if ch == "discord" for e in body["embeds"]]

    def test_Epic과_CheapShark_Epic_상점_항목이_함께_새로_오면_Epic만_알린다(self):
        self.notify([epic("e1", "The Survivalists"), cheapshark("cs_1_25", "The Survivalists")])
        self.assertEqual(self.titles(), ["🆕 The Survivalists"])
        self.assertEqual([e["description"].split(" · ")[0] for ch, b in self.poster.posts for e in b["embeds"]], ["Epic"])

    def test_빠진_CheapShark_항목은_알림_완료로_처리해_다시_알리지_않는다(self):
        self.notify([epic("e1", "The Survivalists"), cheapshark("cs_1_25", "The Survivalists")])
        self.assertIn("cs_1_25", self.store.notified)

    def test_Epic을_이미_알린_뒤_CheapShark가_늦게_올라와도_알리지_않는다(self):
        self.notify([epic("e1", "The Survivalists", is_new=False), cheapshark("cs_1_25", "The Survivalists")])
        self.assertEqual(self.titles(), [])
        self.assertIn("cs_1_25", self.store.notified)

    def test_제목의_대소문자_공백_상표_구두점_차이는_같은_게임으로_본다(self):
        self.notify([epic("e1", "Alien: Isolation™"), cheapshark("cs_1_25", "  ALIEN  Isolation ")])
        self.assertEqual(self.titles(), ["🆕 Alien: Isolation™"])

    def test_제목이_다르면_둘_다_알린다(self):
        self.notify([epic("e1", "Game A"), cheapshark("cs_1_25", "Game B")])
        self.assertEqual(sorted(self.titles()), ["🆕 Game A", "🆕 Game B"])

    def test_Epic_상점이_아닌_CheapShark_항목은_제목이_같아도_알린다(self):
        self.notify([epic("e1", "Same Title"), cheapshark("cs_2_7", "Same Title")])
        self.assertEqual(sorted(self.titles()), ["🆕 Same Title", "🆕 Same Title"])

    def test_Epic_항목이_없으면_CheapShark를_그대로_알린다(self):
        # Epic 수집을 꺼 두면 Epic 항목이 전달되지 않는다.
        self.notify([cheapshark("cs_1_25", "The Survivalists")])
        self.assertEqual(self.titles(), ["🆕 The Survivalists"])

    def test_플랫폼이_Epic이_아닌_같은_제목은_Epic으로_보지_않는다(self):
        self.notify([base.game("s1", title="Same Title", platform="steam"), cheapshark("cs_1_25", "Same Title")])
        self.assertEqual(sorted(self.titles()), ["🆕 Same Title", "🆕 Same Title"])


def stored(platform, ext, title, notified=True, sent=True):
    """저장된 행. sent는 실제로 한 채널 이상에 보냈는지(notify_sent가 비어 있지 않은지)다."""
    return {"platform": platform, "external_id": ext, "title": title, "notified": notified, "sent": sent}


class 수집_결과_밖의_저장된_항목도_비교한다(base.알림_환경):
    def setUp(self):
        super().setUp()
        self.settings.values["notify_telegram_bot_token"] = ""

    def titles(self):
        return [e["title"] for ch, body in self.poster.posts if ch == "discord" for e in body["embeds"]]

    def test_Epic_수집이_실패한_주기에도_저장된_Epic_항목과_비교한다(self):
        self.store.peers = [stored("epic", "e1", "The Survivalists")]
        self.notify([cheapshark("cs_1_25", "The Survivalists")])
        self.assertEqual(self.titles(), [])
        self.assertIn("cs_1_25", self.store.notified)

    def test_CheapShark를_먼저_알렸으면_뒤늦게_올라온_Epic은_알리지_않는다(self):
        self.store.peers = [stored("cheapshark", "cs_1_25", "The Survivalists")]
        self.notify([epic("e1", "The Survivalists")])
        self.assertEqual(self.titles(), [])
        self.assertIn("e1", self.store.notified)

    def test_일부_채널에만_보낸_저장된_CheapShark_항목도_먼저_알린_것으로_본다(self):
        self.store.peers = [stored("cheapshark", "cs_1_25", "The Survivalists", notified=False)]
        self.notify([epic("e1", "The Survivalists")])
        self.assertEqual(self.titles(), [])

    def test_보낸_적_없는_저장된_CheapShark_항목은_Epic을_막지_않는다(self):
        # 중복이라 알림에서 뺀 항목이나 알림을 꺼 둔 동안 저장된 항목은 notified만 True다.
        self.store.peers = [stored("cheapshark", "cs_1_25", "The Survivalists", notified=True, sent=False)]
        self.notify([epic("e1", "The Survivalists")])
        self.assertEqual(self.titles(), ["🆕 The Survivalists"])

    def test_Epic_발송이_실패한_뒤_재시작해도_다음_수집이_Epic을_다시_보낸다(self):
        # 첫 수집: 함께 새로 와서 CheapShark는 중복으로 빠지고(notified만 True) Epic 발송은 실패한다.
        self.poster.fail = {"discord"}
        self.notify([epic("e1", "The Survivalists"), cheapshark("cs_1_25", "The Survivalists")])
        # 재시작으로 재시도 대기열이 사라진 뒤 다음 수집
        self.store.peers = [stored("cheapshark", "cs_1_25", "The Survivalists", notified=True, sent=False)]
        self.poster.fail = set()
        self.poster.posts.clear()
        with mock.patch.object(base.logic, "_retry_queue", base.notifier.RetryQueue(timer_factory=base.Timers())):
            self.notify([epic("e1", "The Survivalists")])
        self.assertEqual(self.titles(), ["🆕 The Survivalists"])

    def test_Epic_상점이_아닌_저장된_CheapShark_항목은_Epic을_막지_않는다(self):
        self.store.peers = [stored("cheapshark", "cs_2_7", "The Survivalists")]
        self.notify([epic("e1", "The Survivalists")])
        self.assertEqual(self.titles(), ["🆕 The Survivalists"])

    def test_저장된_항목이_없으면_그대로_알린다(self):
        self.notify([epic("e1", "Only Epic")])
        self.assertEqual(self.titles(), ["🆕 Only Epic"])

    def test_일부_채널에만_보낸_CheapShark는_재시작_뒤에도_남은_채널에_보내고_Epic은_뺀다(self):
        # Discord만 성공하고 Telegram은 실패한 뒤 재시작했고, 다음 수집에 같은 제목의 Epic이 함께 온다.
        self.settings.values["notify_telegram_bot_token"] = base.BOT_TOKEN
        self.store.sent[("cheapshark", "cs_1_25")] = {"discord"}
        self.store.peers = [stored("cheapshark", "cs_1_25", "The Survivalists", notified=False, sent=True)]
        with mock.patch.object(base.logic, "_retry_queue", base.notifier.RetryQueue(timer_factory=base.Timers())):
            self.notify([epic("e1", "The Survivalists"), cheapshark("cs_1_25", "The Survivalists")])
        self.assertEqual([ch for ch, _ in self.poster.posts], ["telegram"])
        self.assertIn("e1", self.store.notified)
        self.assertIn("cs_1_25", self.store.notified)


class 같은_게임_판단_규칙은_한곳에_있다(unittest.TestCase):
    def test_한국_미출시_표시도_알림_중복_제거와_같은_제목_규칙을_쓴다(self):
        scraper = load_scraper()
        data = {"epic": [{"title": "Alien: Isolation™", "kr_available": False}],
                "cheapshark": [{"external_id": "cs_1_25", "title": "  ALIEN  Isolation "}]}
        scraper._copy_epic_kr_to_cheapshark(data)
        self.assertIs(data["cheapshark"][0].get("kr_available"), False)


if __name__ == "__main__":
    unittest.main(verbosity=2)
