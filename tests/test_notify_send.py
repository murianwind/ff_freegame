"""BDD 스타일 검증: 알림 발송(로그에 비밀값 미노출, Telegram HTML 이스케이프, 알림 꺼짐 처리)."""
import contextlib
import types
import unittest
from unittest import mock

from _stubs import RecordingLogger, load_logic

logic = load_logic()

BOT_TOKEN = "123456:SECRET-bot-token"
WEBHOOK = "https://discord.com/api/webhooks/42/SECRET-webhook-key"


class _HTTPError(Exception):
    """requests.HTTPError처럼 메시지에 요청 URL을 담고 response를 갖는 예외."""

    def __init__(self, url, status):
        super().__init__(f"{status} Client Error: Bad Request for url: {url}")
        self.response = types.SimpleNamespace(status_code=status)


class _Settings:
    def __init__(self, **values):
        self.values = {
            "notify_enabled": "True",
            "notify_exclude_epic_kr_unavailable": "False",
            "notify_discord_webhook": "",
            "notify_telegram_bot_token": "",
            "notify_telegram_chat_id": "",
        }
        self.values.update(values)

    def get(self, key):
        return self.values.get(key, "")


class _Items:
    def __init__(self):
        self.marked = []
        self.channel_marks = []

    def mark_notified(self, items):
        self.marked.extend(items)

    def notify_channel_state(self, items):
        return {}

    def add_notify_channel(self, items, channel, kind):
        if items:
            self.channel_marks.append((channel, kind, [i["external_id"] for i in items]))

    def finish_notified(self, items, channels):
        pass


def _no_timer(*args):
    """발송 실패 테스트가 실제 재시도 타이머를 남기지 않게 한다."""


def game(title="Game", ext="g1", is_new=True, platform="steam", url="https://store.example/app/1"):
    return {"external_id": ext, "platform": platform, "title": title, "store_url": url, "is_new": is_new}


class 알림_실패_로그에_비밀값이_남지_않는다(unittest.TestCase):
    def run_notify(self, settings, post):
        log = RecordingLogger()
        items = _Items()
        with mock.patch.object(logic, "ModelSetting", settings), \
                mock.patch.object(logic, "ModelFreeGameItem", items), \
                mock.patch.object(logic, "logger", log), \
                mock.patch.object(logic, "_retry_queue", logic.notifier.RetryQueue(timer_factory=_no_timer)), \
                mock.patch.object(logic.requests, "post", post, create=True):
            logic.Logic._notify(None, [game()])
        return log, items

    def test_Telegram_HTTP_오류가_나도_봇_토큰은_로그에_없다(self):
        # Given: Telegram이 400을 돌려주고 예외 메시지에 토큰이 든 URL이 들어 있다
        def post(url, **kwargs):
            raise _HTTPError(url, 400)
        settings = _Settings(notify_telegram_bot_token=BOT_TOKEN, notify_telegram_chat_id="1")
        # When
        log, items = self.run_notify(settings, post)
        # Then: 실패는 기록되지만 토큰은 없고 상태 코드는 남는다
        self.assertIn("Telegram notification failed", log.text())
        self.assertIn("400", log.text())
        self.assertNotIn("SECRET-bot-token", log.text())
        self.assertEqual(items.marked, [])
        self.assertEqual(items.channel_marks, [])

    def test_Telegram_연결_오류가_나도_봇_토큰은_로그에_없다(self):
        def post(url, **kwargs):
            raise ConnectionError(f"Max retries exceeded with url: {url}")
        settings = _Settings(notify_telegram_bot_token=BOT_TOKEN, notify_telegram_chat_id="1")
        log, _ = self.run_notify(settings, post)
        self.assertIn("ConnectionError", log.text())
        self.assertNotIn("SECRET-bot-token", log.text())

    def test_Discord_오류가_나도_웹훅_주소는_로그에_없다(self):
        def post(url, **kwargs):
            raise _HTTPError(url, 404)
        log, _ = self.run_notify(_Settings(notify_discord_webhook=WEBHOOK), post)
        self.assertIn("Discord notification failed", log.text())
        self.assertNotIn("SECRET-webhook-key", log.text())


class Telegram_HTML_이스케이프(unittest.TestCase):
    def test_제목과_주소의_HTML_특수문자를_이스케이프한다(self):
        # Given: 제목과 주소에 &, <, > 가 들어 있는 게임
        sent = {}

        def post(url, json=None, **kwargs):
            sent.update(json)
            return types.SimpleNamespace(raise_for_status=lambda: None)

        g = game(title="Dungeons & Dragons <Deluxe>", url="https://store.example/?a=1&b=2")
        # When
        with mock.patch.object(logic.requests, "post", post, create=True):
            logic._telegram_send(BOT_TOKEN, "1", [g])
        # Then: 태그로 쓰는 <b>만 남고 값은 이스케이프된다
        text = sent["text"]
        self.assertIn("<b>Dungeons &amp; Dragons &lt;Deluxe&gt;</b>", text)
        self.assertIn("https://store.example/?a=1&amp;b=2", text)


class 알림이_꺼져_있을_때(unittest.TestCase):
    def test_저장된_신규_게임은_알림_처리되어_나중에_켜도_다시_알리지_않는다(self):
        # Given: 알림이 꺼져 있고 신규 게임 2개, 기존 게임 1개
        items = _Items()
        games = [game(ext="a"), game(ext="b"), game(ext="c", is_new=False)]
        post = mock.Mock()
        with mock.patch.object(logic, "ModelSetting", _Settings(notify_enabled="False")), \
                mock.patch.object(logic, "ModelFreeGameItem", items), \
                mock.patch.object(logic.requests, "post", post, create=True):
            # When
            logic.Logic._notify(None, games)
        # Then: 발송 없이 신규 게임만 알림 처리된다
        post.assert_not_called()
        self.assertEqual([g["external_id"] for g in items.marked], ["a", "b"])


    def test_알림은_켰지만_발송_채널이_없으면_꺼진_것처럼_알림_처리한다(self):
        # Given: 알림은 켜져 있지만 웹훅도 Telegram 토큰도 비어 있다
        items = _Items()
        post = mock.Mock()
        with mock.patch.object(logic, "ModelSetting", _Settings()), \
                mock.patch.object(logic, "ModelFreeGameItem", items), \
                mock.patch.object(logic.requests, "post", post, create=True):
            # When
            logic.Logic._notify(None, [game(ext="a"), game(ext="b", is_new=False)])
        # Then
        post.assert_not_called()
        self.assertEqual([g["external_id"] for g in items.marked], ["a"])

    def test_Telegram_설정이_불완전하면_경고를_남기고_토큰은_기록하지_않는다(self):
        # Given: 알림은 켜져 있고 Telegram 토큰만 있고 chat_id가 비어 있다
        items = _Items()
        post = mock.Mock()
        log = RecordingLogger()
        with mock.patch.object(logic, "ModelSetting", _Settings(notify_telegram_bot_token=BOT_TOKEN)), \
                mock.patch.object(logic, "ModelFreeGameItem", items), \
                mock.patch.object(logic, "logger", log), \
                mock.patch.object(logic.requests, "post", post, create=True):
            # When
            logic.Logic._notify(None, [game(ext="a")])
        # Then: 발송 없이 알림 처리되고, 경고는 남되 토큰은 없다
        post.assert_not_called()
        self.assertEqual([g["external_id"] for g in items.marked], ["a"])
        self.assertIn("warning", [level for level, _ in log.records])
        self.assertNotIn("SECRET-bot-token", log.text())


    def test_끈_채로_수집한_게임은_알림을_켠_뒤_다시_수집해도_발송되지_않는다(self):
        # Given: 저장한 게임의 알림 상태를 DB처럼 들고 있는 저장소
        notified = {}

        class _Query:
            def filter_by(self, platform):
                self.platform = platform
                return self

            def all(self):
                # 저장한 게임은 Steam뿐이다.
                return list(notified.items()) if self.platform == "steam" else []

        def replace_source_items(source, rows, **kwargs):
            for row in rows:
                notified.setdefault(row["external_id"], False)

        def mark_notified(games):
            notified.update({item["external_id"]: True for item in games})

        store = types.SimpleNamespace(
            external_id=None, notified=None, ensure_schema=lambda: None, delete_not_in_sources=lambda sources: 0,
            replace_source_items=replace_source_items, mark_notified=mark_notified,
            notify_channel_state=lambda games: {}, add_notify_channel=lambda *a: None,
            finish_notified=lambda *a: None)
        fake_F = types.SimpleNamespace(
            app=types.SimpleNamespace(app_context=contextlib.nullcontext),
            db=types.SimpleNamespace(session=types.SimpleNamespace(query=lambda *a: _Query())))
        results = {"steam": [{"external_id": "a", "platform": "steam", "title": "A",
                              "is_free_period": True, "current_price": 0.0}]}
        post = mock.Mock(return_value=types.SimpleNamespace(raise_for_status=lambda: None))
        module = types.SimpleNamespace(_notify=lambda games: logic.Logic._notify(None, games))

        def collect(**settings):
            values = _Settings(source_steam_enabled="True", **settings)
            values.set = lambda key, value: None
            with mock.patch.object(logic, "ModelSetting", values):
                logic.Logic.scheduler_function(module)

        with mock.patch.object(logic, "F", fake_F), \
                mock.patch.object(logic, "ModelFreeGameItem", store), \
                mock.patch.object(logic, "ModelFetchLog", lambda *a: types.SimpleNamespace(save=lambda: None)), \
                mock.patch.object(logic.scraper, "fetch_all", lambda *a: results, create=True), \
                mock.patch.object(logic.requests, "post", post, create=True):
            # 알림이 꺼진 상태에서 처음 본 게임을 수집했다
            collect(notify_enabled="False")
            self.assertEqual(notified, {"a": True})
            # When: 알림과 Telegram을 켜고 같은 게임을 다시 수집한다
            collect(notify_telegram_bot_token=BOT_TOKEN, notify_telegram_chat_id="1")
        # Then
        post.assert_not_called()


class 이미_알린_게임은_다시_보내지_않는다(unittest.TestCase):
    def test_수집할_때마다_이미_알린_게임은_빼고_새_게임만_보낸다(self):
        # Given: 알림과 Telegram이 켜져 있고, 이미 알린 게임과 새 게임이 함께 수집됐다
        sent = {}

        def post(url, json=None, **kwargs):
            sent["text"] = json["text"]
            return types.SimpleNamespace(raise_for_status=lambda: None)

        settings = _Settings(notify_telegram_bot_token=BOT_TOKEN, notify_telegram_chat_id="1")
        with mock.patch.object(logic, "ModelSetting", settings), \
                mock.patch.object(logic, "ModelFreeGameItem", _Items()), \
                mock.patch.object(logic.requests, "post", post, create=True):
            # When
            logic.Logic._notify(None, [game(title="Old", ext="o", is_new=False), game(title="Fresh", ext="f")])
        # Then
        self.assertIn("Fresh", sent["text"])
        self.assertNotIn("Old", sent["text"])

    def test_새_게임이_없으면_아무것도_보내지_않는다(self):
        post = mock.Mock()
        settings = _Settings(notify_telegram_bot_token=BOT_TOKEN, notify_telegram_chat_id="1")
        with mock.patch.object(logic, "ModelSetting", settings), \
                mock.patch.object(logic, "ModelFreeGameItem", _Items()), \
                mock.patch.object(logic.requests, "post", post, create=True):
            logic.Logic._notify(None, [game(ext="o", is_new=False)])
        post.assert_not_called()


if __name__ == "__main__":
    unittest.main(verbosity=2)
