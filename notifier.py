# -*- coding: utf-8 -*-
"""알림 메시지 나누기와 실패한 채널 재시도. FlaskFarm에 의존하지 않는다."""
import contextlib
import logging
import threading

log = logging.getLogger(__name__)

# 실패한 채널만 5분, 15분, 30분 뒤에 다시 보낸다(최대 3번). 무료 게임은 시간이 중요해
# 다음 수집 주기까지 기다리지 않는다.
RETRY_DELAYS_SECONDS = (5 * 60, 15 * 60, 30 * 60)
DISCORD_MESSAGE_LIMIT = 2000
TELEGRAM_MESSAGE_LIMIT = 4096
MESSAGE_SEPARATOR = "\n\n"


def game_key(game):
    return (str(game.get("platform") or ""), str(game.get("external_id") or ""))


def build_messages(header, games, limit, format_line):
    """games를 limit 글자 안에 들어가는 메시지 여러 개로 나눈다.

    format_line(game, max_len): max_len 글자 안에 들어가게 만든 게임 한 줄.
    돌려주는 값: [(메시지, 그 메시지에 담은 게임 목록), ...]
    """
    max_line = limit - len(header) - len(MESSAGE_SEPARATOR)
    messages = []
    text, chunk = "", []
    for game in games:
        line = format_line(game, max_line)
        if chunk and len(text) + len(MESSAGE_SEPARATOR) + len(line) <= limit:
            text += MESSAGE_SEPARATOR + line
            chunk.append(game)
            continue
        if chunk:
            messages.append((text, chunk))
        text, chunk = header + MESSAGE_SEPARATOR + line, [game]
    if chunk:
        messages.append((text, chunk))
    return messages


def _start_timer(delay, function, *args):
    timer = threading.Timer(delay, function, args)
    timer.daemon = True
    timer.start()
    return timer


class RetryQueue:
    """채널별로 발송에 실패한 게임을 정해진 간격으로 다시 보낸다.

    resend(channel, games) -> 아직도 보내지 못한 게임 목록.
    give_up(channel, games): 마지막 재시도까지 실패한 게임을 넘겨받는다.
    재시도를 기다리는 게임은 is_pending으로 알 수 있어, 그동안 다음 수집이 같은 채널로 다시 보내지 않는다.
    """

    def __init__(self, delays=RETRY_DELAYS_SECONDS, timer_factory=_start_timer, guard=None):
        self.delays = tuple(delays)
        self._timer_factory = timer_factory
        # guard: 취소(cancel)를 부르는 쪽과 같은 잠금. 대기 확인부터 기록까지를 이 잠금 안에서 해
        # 확인을 통과한 뒤에 취소된 게임을 보내거나 실패로 기록하지 않는다.
        self._guard = guard if guard is not None else contextlib.nullcontext()
        self._lock = threading.Lock()
        # (채널, 게임 키) -> 그 재시도의 표식. 취소하거나 새로 잡으면 표식이 바뀌어 옛 타이머는 그 게임을 건너뛴다.
        self._pending = {}

    def is_pending(self, channel, game):
        with self._lock:
            return (channel, game_key(game)) in self._pending

    def cancel(self, game):
        """모든 채널에서 이 게임의 재시도를 취소한다(이미 잡힌 타이머가 돌아도 보내지 않는다)."""
        key = game_key(game)
        with self._lock:
            for pending in [pending for pending in self._pending if pending[1] == key]:
                del self._pending[pending]

    def schedule(self, channel, games, resend, give_up):
        if not games:
            return
        token = object()
        with self._lock:
            for game in games:
                self._pending[(channel, game_key(game))] = token
        self._timer_factory(self.delays[0], self._run, channel, list(games), resend, give_up, 0, token)

    def _still_pending(self, channel, games, token):
        with self._lock:
            return [game for game in games if self._pending.get((channel, game_key(game))) is token]

    def _release(self, channel, games, token):
        with self._lock:
            for game in games:
                if self._pending.get((channel, game_key(game))) is token:
                    del self._pending[(channel, game_key(game))]

    def _run(self, channel, games, resend, give_up, attempt, token):
        with self._guard:
            self._run_guarded(channel, games, resend, give_up, attempt, token)

    def _run_guarded(self, channel, games, resend, give_up, attempt, token):
        games = self._still_pending(channel, games, token)
        if not games:
            return
        try:
            failed = list(resend(channel, games) or [])
        except Exception:
            log.exception("FreeGame %s notification retry raised", channel)
            failed = list(games)
        failed_keys = {game_key(game) for game in failed}
        self._release(channel, [game for game in games if game_key(game) not in failed_keys], token)
        # 보내는 동안 취소된 게임은 더 재시도하거나 실패로 기록하지 않는다.
        failed = self._still_pending(channel, failed, token)
        if not failed:
            return
        if attempt + 1 < len(self.delays):
            self._timer_factory(self.delays[attempt + 1], self._run, channel, failed, resend, give_up, attempt + 1, token)
            return
        # 실패로 기록이 끝날 때까지 대기 표시를 남겨 두어, 그사이 수집이 같은 채널로 다시 보내지 않게 한다.
        try:
            give_up(channel, failed)
        except Exception:
            log.exception("FreeGame %s notification give-up handling raised", channel)
        finally:
            self._release(channel, failed, token)

CHANNEL_LABELS = {"discord": "Discord", "telegram": "Telegram"}


def split_channels(value):
    return {part for part in str(value or "").split(",") if part}


def join_channels(channels):
    return ",".join(sorted(channels))


def failed_labels(value):
    """저장된 실패 채널 값("telegram,discord")을 화면에 보일 이름 목록으로 바꾼다."""
    failed = split_channels(value)
    return [label for channel, label in CHANNEL_LABELS.items() if channel in failed]
