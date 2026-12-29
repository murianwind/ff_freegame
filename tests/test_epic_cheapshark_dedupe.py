"""BDD 스타일 검증: Epic과 CheapShark(Epic 상점 항목)에 같은 게임이 올라오면 알림은 한 번만 보낸다. 목록은 그대로 둔다."""
import unittest

import test_notify_retry as base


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


if __name__ == "__main__":
    unittest.main(verbosity=2)
