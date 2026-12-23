"""BDD 스타일 검증: Discord 멘션 차단, 메시지 길이 나누기, 실패한 채널만 재시도."""
import contextlib
import types
import unittest
from unittest import mock

from _stubs import RecordingLogger, load_logic

logic = load_logic()
notifier = logic.notifier

BOT_TOKEN = "123456:SECRET-bot-token"
WEBHOOK = "https://discord.com/api/webhooks/42/SECRET-webhook-key"
TELEGRAM_URL = f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage"


class Settings:
    def __init__(self, **values):
        self.values = {"notify_enabled": "True", "notify_exclude_epic_kr_unavailable": "False",
                       "notify_discord_webhook": WEBHOOK, "notify_telegram_bot_token": BOT_TOKEN,
                       "notify_telegram_chat_id": "1"}
        self.values.update(values)

    def get(self, key):
        return self.values.get(key, "")


class Store:
    """ModelFreeGameItem의 알림 상태 메서드를 메모리로 흉내 낸다."""

    def __init__(self):
        self.sent, self.failed, self.notified = {}, {}, set()

    def notify_channel_state(self, items):
        return {notifier.game_key(i): (set(self.sent.get(notifier.game_key(i), ())),
                                       set(self.failed.get(notifier.game_key(i), ()))) for i in items}

    def add_notify_channel(self, items, channel, kind):
        target = self.sent if kind == "sent" else self.failed
        for item in items:
            target.setdefault(notifier.game_key(item), set()).add(channel)

    def finish_notified(self, items, channels):
        for item in items:
            key = notifier.game_key(item)
            done = self.sent.get(key, set()) | self.failed.get(key, set())
            if set(channels) <= done:
                self.notified.add(key[1])

    def mark_notified(self, items):
        self.notified.update(i["external_id"] for i in items)


class Timers:
    """RetryQueue의 타이머를 기록만 하고, fire()로 직접 실행한다."""

    def __init__(self):
        self.calls = []

    def __call__(self, delay, function, *args):
        self.calls.append((delay, function, args))

    def fire(self):
        delay, function, args = self.calls.pop(0)
        function(*args)
        return delay


class Poster:
    """채널별로 성공/실패를 정해 두고 보낸 본문을 기록한다."""

    def __init__(self, fail=()):
        self.fail = set(fail)
        self.posts = []

    def __call__(self, url, json=None, **kwargs):
        channel = "telegram" if url == TELEGRAM_URL else "discord"
        self.posts.append((channel, json))
        if channel in self.fail:
            raise ConnectionError(f"failed: {url}")
        return types.SimpleNamespace(raise_for_status=lambda: None)

    def texts(self, channel):
        return [body.get("content") or body.get("text") for ch, body in self.posts if ch == channel]


def game(ext, title="Game", is_new=True, platform="steam"):
    return {"external_id": ext, "platform": platform, "title": title,
            "store_url": f"https://store.example/app/{ext}", "is_new": is_new}


class 알림_환경(unittest.TestCase):
    def setUp(self):
        self.store = Store()
        self.timers = Timers()
        self.poster = Poster()
        self.log = RecordingLogger()
        self.settings = Settings()
        fake_F = types.SimpleNamespace(app=types.SimpleNamespace(app_context=contextlib.nullcontext))
        stack = contextlib.ExitStack()
        self.addCleanup(stack.close)
        for name, value in {"ModelFreeGameItem": self.store, "logger": self.log, "F": fake_F,
                            "_retry_queue": notifier.RetryQueue(timer_factory=self.timers)}.items():
            stack.enter_context(mock.patch.object(logic, name, value))
        stack.enter_context(mock.patch.object(logic, "ModelSetting", self.settings))
        stack.enter_context(mock.patch.object(logic.requests, "post", self.poster, create=True))

    def notify(self, games):
        logic.Logic._notify(None, games)


class Discord_멘션_차단(알림_환경):
    def test_게임_제목에_everyone이_있어도_멘션이_발생하지_않게_보낸다(self):
        # Given: Discord만 켜져 있고 제목에 @everyone이 든 게임
        self.settings.values["notify_telegram_bot_token"] = ""
        # When
        self.notify([game("a", title="Free @everyone <@123>")])
        # Then: 웹훅 요청에 멘션을 모두 끄는 allowed_mentions가 들어 있다
        self.assertEqual(self.poster.posts[0][1]["allowed_mentions"], {"parse": []})


class 메시지_길이_나누기(알림_환경):
    def setUp(self):
        super().setUp()
        self.settings.values["notify_telegram_bot_token"] = ""

    def test_합쳐서_2000자를_넘으면_여러_메시지로_나눠_모두_보낸다(self):
        # Given: 제목이 400자인 신규 게임 10개
        games = [game(f"g{i}", title=f"{i}" + "T" * 400) for i in range(10)]
        # When
        self.notify(games)
        # Then: 메시지마다 2000자 이하이고 10개가 모두 보내져 알림 처리된다
        texts = self.poster.texts("discord")
        self.assertGreater(len(texts), 1)
        self.assertTrue(all(len(text) <= 2000 for text in texts))
        self.assertEqual(self.store.notified, {f"g{i}" for i in range(10)})

    def test_한_게임의_줄만으로_2000자를_넘으면_제목을_줄여_보낸다(self):
        self.notify([game("long", title="L" * 5000)])
        texts = self.poster.texts("discord")
        self.assertEqual(len(texts), 1)
        self.assertLessEqual(len(texts[0]), 2000)
        self.assertIn("https://store.example/app/long", texts[0])
        self.assertEqual(self.store.notified, {"long"})

    def test_뒤_메시지만_실패하면_앞_메시지의_게임만_보낸_것으로_기록한다(self):
        # Given: 두 번째 메시지부터 실패한다
        games = [game(f"g{i}", title=f"{i}" + "T" * 900) for i in range(3)]
        calls = {"n": 0}

        def post(url, json=None, **kwargs):
            calls["n"] += 1
            if calls["n"] > 1:
                raise ConnectionError("rate limited")
            return types.SimpleNamespace(raise_for_status=lambda: None)

        # When
        with mock.patch.object(logic.requests, "post", post, create=True):
            self.notify(games)
        # Then: 첫 메시지에 든 게임만 보냄, 나머지는 재시도 대기
        sent = {key[1] for key in self.store.sent}
        self.assertTrue(sent)
        self.assertNotEqual(sent, {"g0", "g1", "g2"})
        self.assertEqual(self.store.notified, sent)
        self.assertEqual(self.timers.calls[0][0], 300)


class 실패한_채널만_재시도(알림_환경):
    def test_Telegram만_실패하면_Discord에는_다시_보내지_않고_Telegram만_5분_뒤_다시_보낸다(self):
        # Given: Telegram이 일시적으로 실패한다
        self.poster.fail = {"telegram"}
        # When
        self.notify([game("a")])
        # Then: 아직 알림 처리 전이고 Telegram 재시도가 5분 뒤로 잡힌다
        self.assertEqual(self.store.sent[("steam", "a")], {"discord"})
        self.assertNotIn("a", self.store.notified)
        self.assertEqual([call[0] for call in self.timers.calls], [300])
        # When: 5분 뒤에는 Telegram이 성공한다
        self.poster.fail = set()
        self.timers.fire()
        # Then: Telegram으로만 한 번 더 보내고 알림 처리된다
        self.assertEqual(len(self.poster.texts("discord")), 1)
        self.assertEqual(len(self.poster.texts("telegram")), 2)
        self.assertIn("a", self.store.notified)
        self.assertEqual(self.timers.calls, [])

    def test_세_번_다시_보내도_실패하면_실패로_표시하고_멈춘다(self):
        # Given: Telegram이 계속 실패한다
        self.poster.fail = {"telegram"}
        self.notify([game("a")])
        # When: 재시도 세 번을 모두 실행한다
        delays = [self.timers.fire() for _ in range(3)]
        # Then: 5분, 15분, 30분 간격이고 더 잡힌 재시도가 없다
        self.assertEqual(delays, [300, 900, 1800])
        self.assertEqual(self.timers.calls, [])
        self.assertEqual(len(self.poster.texts("telegram")), 4)
        self.assertEqual(self.store.failed[("steam", "a")], {"telegram"})
        self.assertIn("a", self.store.notified)
        self.assertIn("error", [level for level, _ in self.log.records])
        self.assertNotIn("SECRET-bot-token", self.log.text())

    def test_재시도를_기다리는_동안_다음_수집은_같은_채널로_다시_보내지_않는다(self):
        self.poster.fail = {"telegram"}
        self.notify([game("a")])
        # When: 재시도 전에 다음 수집이 같은 게임을 다시 알림 대상으로 넘긴다
        self.notify([game("a")])
        # Then: Discord는 이미 보냈고 Telegram은 재시도 대기 중이라 추가 발송이 없다
        self.assertEqual(len(self.poster.texts("discord")), 1)
        self.assertEqual(len(self.poster.texts("telegram")), 1)
        self.assertEqual(len(self.timers.calls), 1)

    def test_다시_시작해서_재시도가_사라져도_다음_수집은_보내지_못한_채널에만_보낸다(self):
        self.poster.fail = {"telegram"}
        self.notify([game("a")])
        # When: 재시작으로 재시도 대기열이 비고, 다음 수집에서는 Telegram이 성공한다
        self.poster.fail = set()
        with mock.patch.object(logic, "_retry_queue", notifier.RetryQueue(timer_factory=Timers())):
            self.notify([game("a")])
        # Then
        self.assertEqual(len(self.poster.texts("discord")), 1)
        self.assertEqual(len(self.poster.texts("telegram")), 2)
        self.assertIn("a", self.store.notified)

    def test_재시도_전에_알림을_끄면_보내지_않는다(self):
        self.poster.fail = {"telegram"}
        self.notify([game("a")])
        self.settings.values["notify_enabled"] = "False"
        self.timers.fire()
        self.assertEqual(len(self.poster.texts("telegram")), 1)
        self.assertEqual(self.timers.calls, [])

    def test_재시도_전에_채널을_지우면_남은_채널_기준으로_알림_처리한다(self):
        self.poster.fail = {"telegram"}
        self.notify([game("a")])
        self.settings.values["notify_telegram_bot_token"] = ""
        self.timers.fire()
        self.assertEqual(len(self.poster.texts("telegram")), 1)
        self.assertIn("a", self.store.notified)


class 재시도_경계(알림_환경):
    def test_마지막_재시도가_실패해_실패로_기록하는_동안에도_재시도_대기로_보인다(self):
        # Given: Telegram이 계속 실패한다
        self.poster.fail = {"telegram"}
        self.notify([game("a")])
        pending_during_give_up = []
        original_add = self.store.add_notify_channel

        def add(items, channel, kind):
            if kind == "failed":
                pending_during_give_up.append(logic._retry_queue.is_pending(channel, items[0]))
            original_add(items, channel, kind)

        self.store.add_notify_channel = add
        # When: 재시도 세 번을 모두 실행한다
        for _ in range(3):
            self.timers.fire()
        # Then: 실패로 기록하는 동안에는 대기 중이고, 끝난 뒤에는 대기가 풀린다
        self.assertEqual(pending_during_give_up, [True])
        self.assertFalse(logic._retry_queue.is_pending("telegram", game("a")))

    def test_재시도_발송은_성공했는데_기록이_실패해도_다시_보내지_않는다(self):
        self.poster.fail = {"telegram"}
        self.notify([game("a")])
        self.poster.fail = set()

        def broken(*args, **kwargs):
            raise RuntimeError("database is locked")

        self.store.add_notify_channel = broken
        # When
        self.timers.fire()
        # Then: 새 재시도가 잡히지 않고 대기도 풀리며, 기록 실패는 로그에 남는다
        self.assertEqual(self.timers.calls, [])
        self.assertEqual(len(self.poster.texts("telegram")), 2)
        self.assertFalse(logic._retry_queue.is_pending("telegram", game("a")))
        self.assertIn("database is locked", self.log.text())


class 첫_발송_기록_실패(알림_환경):
    def test_첫_발송_기록이_실패해도_다른_채널로_보내고_실패한_채널의_재시도를_잡는다(self):
        # Given: Telegram은 실패하고, 보낸 채널 기록은 DB 잠금으로 실패한다
        self.poster.fail = {"telegram"}

        def broken(*args, **kwargs):
            raise RuntimeError("database is locked")

        self.store.add_notify_channel = broken
        # When
        self.notify([game("a")])
        # Then: 두 채널 모두 보내 봤고 Telegram 재시도가 잡히며, 기록 실패는 로그에 남는다
        self.assertEqual(len(self.poster.texts("discord")), 1)
        self.assertEqual(len(self.poster.texts("telegram")), 1)
        self.assertEqual([call[0] for call in self.timers.calls], [300])
        self.assertIn("database is locked", self.log.text())


class Epic_무료_전환_재알림(알림_환경):
    def test_한_채널이_재시도_대기_중일_때_무료로_열리면_두_채널_모두_무료_알림을_받고_옛_재시도는_취소된다(self):
        # Given: 예정 알림이 Discord만 성공하고 Telegram은 재시도 대기 중이다
        self.poster.fail = {"telegram"}
        upcoming = game("e1", title="Upcoming", platform="epic")
        self.notify([upcoming])
        self.poster.fail = set()
        # When: 다음 수집에서 무료로 열려 채널 기록을 지우고(reset_notify) 대기 중인 재시도를 취소한 뒤 다시 알린다
        logic._retry_queue.cancel(upcoming)
        self.store.sent.clear()
        self.store.notified.discard("e1")
        self.notify([game("e1", title="Now Free", platform="epic")])
        # Then: 두 채널 모두 무료 알림을 받는다
        self.assertIn("Now Free", self.poster.texts("discord")[-1])
        self.assertIn("Now Free", self.poster.texts("telegram")[-1])
        # Then: 취소된 옛 재시도는 실행돼도 예정 내용을 보내지 않는다
        before = len(self.poster.posts)
        self.timers.fire()
        self.assertEqual(len(self.poster.posts), before)
        self.assertIn("e1", self.store.notified)


class 재시도_대기열_취소(unittest.TestCase):
    def test_취소한_게임은_대기에서_빠지고_타이머가_돌아도_다시_보내지_않는다(self):
        timers = Timers()
        queue = notifier.RetryQueue(timer_factory=timers)
        resent = []
        queue.schedule("telegram", [game("a"), game("b")], lambda ch, games: resent.extend(games) or [], None)
        # When
        queue.cancel(game("a"))
        timers.fire()
        # Then
        self.assertFalse(queue.is_pending("telegram", game("a")))
        self.assertEqual([g["external_id"] for g in resent], ["b"])


class 재시도_실행_중_취소(unittest.TestCase):
    def test_잠금을_잡기_직전에_취소되면_보내지도_기록하지도_않는다(self):
        timers = Timers()
        target = game("a")

        class CancelOnEnter:
            def __enter__(self_inner):
                queue.cancel(target)

            def __exit__(self_inner, *exc):
                return False

        queue = notifier.RetryQueue(timer_factory=timers, guard=CancelOnEnter())
        resent = []
        queue.schedule("telegram", [target], lambda ch, games: resent.extend(games) or [], None)
        # When
        timers.fire()
        # Then
        self.assertEqual(resent, [])
        self.assertFalse(queue.is_pending("telegram", target))

    def test_마지막_재시도_중에_취소되면_실패로_기록하지_않는다(self):
        timers = Timers()
        queue = notifier.RetryQueue(delays=(1,), timer_factory=timers)
        target = game("a")
        gave_up = []

        def resend(channel, games):
            queue.cancel(target)  # 보내는 동안 다음 수집이 이 게임의 재시도를 취소했다
            return games

        queue.schedule("telegram", [target], resend, lambda ch, games: gave_up.extend(games))
        # When
        timers.fire()
        # Then
        self.assertEqual(gave_up, [])
        self.assertEqual(timers.calls, [])

    def test_수집_스레드의_잠금을_재시도와_함께_쓴다(self):
        self.assertIs(logic._retry_queue._guard, logic._notify_lock)


class 목록_실패_표시(unittest.TestCase):
    def test_실패로_멈춘_채널은_목록_항목에_채널_이름으로_나온다(self):
        self.assertEqual(notifier.failed_labels("telegram,discord"), ["Discord", "Telegram"])
        self.assertEqual(notifier.failed_labels(""), [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
