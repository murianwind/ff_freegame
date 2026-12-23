"""BDD 스타일 검증: 채널별 알림 상태 저장(보낸 채널, 실패로 멈춘 채널)."""
import contextlib
import types
import unittest

from _stubs import load_model


class _Session:
    """filter_by(external_id=, platform=).first()만 흉내 낸 세션."""

    def __init__(self):
        self.rows = {}
        self.commits = 0
        self._key = None

    def query(self, *args):
        return self

    def filter_by(self, external_id="", platform=""):
        self._key = (platform, external_id)
        return self

    def first(self):
        return self.rows.get(self._key)

    def add(self, row):
        self.rows[(row.platform, row.external_id)] = row

    def commit(self):
        self.commits += 1


class 채널별_알림_상태(unittest.TestCase):
    def setUp(self):
        self.model, _ = load_model()
        self.session = _Session()
        self.model.F = types.SimpleNamespace(
            app=types.SimpleNamespace(app_context=contextlib.nullcontext),
            db=types.SimpleNamespace(session=self.session))
        self.Item = self.model.ModelFreeGameItem
        self.game = {"external_id": "a", "platform": "steam", "title": "A"}
        self.row = self.Item.upsert(self.game)

    def test_새로_저장한_게임은_보낸_채널도_실패한_채널도_없다(self):
        self.assertFalse(self.row.notified)
        self.assertEqual(self.Item.notify_channel_state([self.game]), {("steam", "a"): (set(), set())})

    def test_모든_채널이_보냈거나_실패로_멈추면_알림_처리된다(self):
        # Given: Discord는 보냈다
        self.Item.add_notify_channel([self.game], "discord", "sent")
        self.Item.finish_notified([self.game], ["discord", "telegram"])
        self.assertFalse(self.row.notified)
        # When: Telegram은 재시도까지 실패로 멈췄다
        self.Item.add_notify_channel([self.game], "telegram", "failed")
        self.Item.finish_notified([self.game], ["discord", "telegram"])
        # Then
        self.assertTrue(self.row.notified)
        self.assertEqual(self.Item.notify_channel_state([self.game]),
                         {("steam", "a"): ({"discord"}, {"telegram"})})
        self.assertEqual(self.row.as_dict()["notify_failed"], ["Telegram"])

    def test_Epic_재알림_대상이_되면_이전_채널_기록을_지운다(self):
        # Given: 예정 상태로 알림이 나간 게임
        self.Item.add_notify_channel([self.game], "discord", "sent")
        self.Item.add_notify_channel([self.game], "telegram", "failed")
        self.row.notified = True
        # When: 무료로 열려 다시 알림 대상이 된다
        self.Item.upsert(dict(self.game, reset_notify=True))
        # Then
        self.assertFalse(self.row.notified)
        self.assertEqual(self.Item.notify_channel_state([self.game]), {("steam", "a"): (set(), set())})
        self.assertEqual(self.row.as_dict()["notify_failed"], [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
