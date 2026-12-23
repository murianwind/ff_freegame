# -*- coding: utf-8 -*-
import html
import json
import threading
import traceback
from datetime import datetime, timedelta

import requests
from flask import jsonify, render_template
from plugin import PluginModuleBase
from framework import F

from .model import ModelFetchLog, ModelFreeGameItem, ModelSetting
from . import notifier
from . import scraper
from .setup import P
from .timeutil import parse_local


logger = P.logger
package_name = P.package_name
_fetch_lock = threading.Lock()
# 수집 직후 발송과 재시도 발송이 같은 게임의 알림 상태를 동시에 바꾸지 않게 한다.
_notify_lock = threading.RLock()
_retry_queue = notifier.RetryQueue(guard=_notify_lock)
MAX_GAMES_PER_ROUND = 10
INDIEGALA_SEEN_SETTING_KEY = "indiegala_seen_games"
INDIEGALA_MAX_DISPLAY_DAYS = 14
INDIEGALA_SEEN_KEEP_DAYS = 180

SOURCE_LABELS = {
    "epic": "Epic",
    "steam": "Steam",
    "gog": "GOG",
    "indiegala": "IndieGala",
    "stove": "STOVE",
    "cheapshark": "CheapShark",
}
def _truthy(value):
    return str(value).lower() == "true"


def _enabled_sources():
    enabled = []
    for source in SOURCE_LABELS:
        if _truthy(ModelSetting.get(f"source_{source}_enabled")):
            enabled.append(source)
    return enabled


def _is_free_now(item, source):
    if source == "epic":
        # Epic은 공개 전(예정) 항목이나 Mystery Game 같은 자리표시 항목의 가격을 0으로
        # 내려주므로, 가격이 아니라 "지금 진행 중인 무료 프로모션"인지만 본다.
        return bool(item.get("is_free_period"))
    return bool(item.get("is_free_period")) or float(item.get("current_price") or 0) == 0


def _is_epic_free_transition(item, existing):
    """예정 상태로 저장된 Epic 게임이 이제 무료 진행 중으로 바뀌었는지."""
    if existing is None or item.get("platform") != "epic":
        return False
    _, was_free = existing
    return bool(item.get("is_free_period")) and not was_free


def _is_pending_notification(item, existing):
    """아직 사용자에게 알려야 하는 게임인지 판정한다.

    existing: DB에 저장된 (notified, is_free_period) 또는 None(처음 보는 게임).
    """
    if existing is None:
        return True
    notified, _ = existing
    if not notified:
        return True
    # Epic에서 예정 상태로 이미 알림이 나갔던 게임이 이제 무료 진행 중으로 바뀌면 다시 알린다.
    # 다른 스토어는 가격 0 항목의 is_free_period가 달라질 수 있어 이 규칙을 적용하지 않는다.
    return _is_epic_free_transition(item, existing)


def _normalize_source(source):
    return "indiegala" if source == "indiegala_free" else source


SOURCE_OK = "ok"
SOURCE_PARTIAL = "partial"
SOURCE_FAILED = "failed"


def _source_outcomes(results):
    """소스별 (상태, 지우지 말아야 할 external_id) 를 돌려준다.

    - failed: 수집원이 모두 실패(None). 기존 데이터를 건드리지 않는다.
    - partial: 일부 수집원이 실패했거나 일부만 읽은 결과. 저장은 하고 삭제는 하지 않는다.
    - ok: 다 읽었다. 결과에 없는 기존 행은 지우되 keep_ids는 남긴다.
    IndieGala는 두 수집원(indiegala, indiegala_free)을 합쳐서 판정한다.
    """
    states, keep_ids = {}, {}
    for source, items in (results or {}).items():
        name = _normalize_source(source)
        keep = keep_ids.setdefault(name, set())
        if items is None:
            states.setdefault(name, []).append(SOURCE_FAILED)
            continue
        keep.update(str(i) for i in getattr(items, "keep_ids", ()) if i)
        complete = getattr(items, "complete", True)
        states.setdefault(name, []).append(SOURCE_OK if complete else SOURCE_PARTIAL)
    outcomes = {}
    for name, sub_states in states.items():
        if all(state == SOURCE_FAILED for state in sub_states):
            state = SOURCE_FAILED
        elif all(state == SOURCE_OK for state in sub_states):
            state = SOURCE_OK
        else:
            state = SOURCE_PARTIAL
        outcomes[name] = (state, keep_ids[name])
    return outcomes


def _split_source_payload(results):
    grouped = {source: [] for source in SOURCE_LABELS}
    for source, items in (results or {}).items():
        normalized_source = _normalize_source(source)
        if normalized_source not in grouped:
            continue
        for item in items or []:
            if not _is_free_now(item, normalized_source):
                continue
            if str(item.get("platform") or "") not in ["", normalized_source]:
                continue
            item["platform"] = normalized_source
            grouped[normalized_source].append(item)
    return grouped


def _load_indiegala_seen():
    try:
        data = json.loads(ModelSetting.get(INDIEGALA_SEEN_SETTING_KEY) or "{}")
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _seen_entry(value):
    """표시 기록 하나를 {"first", "last", "notified"}로 읽는다. 예전 형식(처음 본 시각 문자열)도 받는다.

    notified: 이 게임의 DB 행이 알림 처리된 것을 본 적이 있다. 행이 지워졌다가 다시 저장될 때 다시 알리지 않는 근거다.
    """
    if isinstance(value, dict):
        first = value.get("first") or value.get("last")
        return {"first": first, "last": value.get("last") or first, "notified": bool(value.get("notified"))}
    return {"first": value, "last": value, "notified": False}


def _seen_from_row(row, now):
    """기록이 없는 기존 행의 표시 기록. 처음 본 시각은 행을 만든 시각으로 본다."""
    first_seen = (parse_local(row.created_time) or parse_local(row.updated_time) or now).isoformat()
    return {"first": first_seen, "last": first_seen, "notified": False}


def _save_indiegala_seen(seen):
    """마지막으로 본 지 180일이 지난 기록만 지우고 저장한다. 계속 게시 중인 게임의 기록은 남는다."""
    cutoff = datetime.now() - timedelta(days=INDIEGALA_SEEN_KEEP_DAYS)
    compacted = {}
    for key, value in (seen or {}).items():
        entry = _seen_entry(value)
        if (parse_local(entry["last"]) or cutoff) >= cutoff:
            compacted[key] = entry
    ModelSetting.set(INDIEGALA_SEEN_SETTING_KEY, json.dumps(compacted, ensure_ascii=False))


def _filter_indiegala_items(items):
    """표시 기간(처음 본 뒤 14일) 안의 게임만 남긴다.

    돌려주는 값: (남긴 항목, 표시 기간이 지난 기존 행의 external_id, 갱신한 표시 기록).
    기간이 지난 행은 일부만 읽은 수집에서도 지우도록 넘긴다. 표시 기록은 저장과 알림이 끝난 뒤
    _save_indiegala_seen_after_notify로 저장하므로, 여기서는 저장하지 않는다.
    알림이 끝났던 게임(notified)이 DB에서 지워졌다가 다시 나오면 다시 저장하되 notified_before로
    표시해 같은 게임을 다시 알리지 않는다.
    """
    now = datetime.now()
    cutoff = now - timedelta(days=INDIEGALA_MAX_DISPLAY_DAYS)
    seen = {key: _seen_entry(value) for key, value in _load_indiegala_seen().items()}
    existing = {
        row.external_id: row
        for row in F.db.session.query(ModelFreeGameItem).filter_by(platform="indiegala").all()
    }
    for external_id, row in existing.items():
        if not external_id:
            continue
        if external_id not in seen:
            seen[external_id] = _seen_from_row(row, now)
        if row.notified:
            seen[external_id]["notified"] = True

    expired_ids = {
        external_id for external_id in existing
        if external_id and (parse_local(seen[external_id]["first"]) or now) < cutoff
    }
    filtered = []
    for item in items or []:
        external_id = str(item.get("external_id") or "")
        if not external_id:
            continue
        entry = seen.get(external_id) or {"first": now.isoformat(), "notified": False}
        seen[external_id] = {"first": entry["first"], "last": now.isoformat(), "notified": entry["notified"]}
        if (parse_local(entry["first"]) or now) < cutoff:
            continue
        if entry["notified"] and external_id not in existing:
            item["notified_before"] = True
        filtered.append(item)
    return filtered, expired_ids, seen


def _save_indiegala_seen_after_notify(seen):
    """알림까지 끝난 뒤 DB 행의 알림 상태를 표시 기록에 옮겨 저장한다."""
    for row in F.db.session.query(ModelFreeGameItem).filter_by(platform="indiegala").all():
        if row.notified and row.external_id in seen:
            seen[row.external_id]["notified"] = True
    _save_indiegala_seen(seen)


def _remember_notified_indiegala_rows():
    """IndieGala를 끈 수집에서, 지워질 행 중 알림 처리된 게임만 표시 기록에 notified로 남긴다.

    옮길 것이 없으면 저장하지 않는다(꺼 둔 동안에는 새 게임을 기록하지 않는다).
    """
    seen = {key: _seen_entry(value) for key, value in _load_indiegala_seen().items()}
    changed = False
    for row in F.db.session.query(ModelFreeGameItem).filter_by(platform="indiegala").all():
        if not (row.notified and row.external_id):
            continue
        entry = seen.get(row.external_id)
        if entry is None:
            entry = seen[row.external_id] = _seen_from_row(row, datetime.now())
        if not entry["notified"]:
            entry["notified"] = True
            changed = True
    if changed:
        _save_indiegala_seen(seen)


def _format_game_line(game, bold_open, bold_close, escape=str, max_len=None):
    """게임 한 줄. max_len을 넘으면 제목을 줄이고, 그래도 넘으면 주소를 뺀다."""
    raw_title = str(game.get("title") or "Unknown")
    with_url = True
    while True:
        line = _game_line(game, raw_title, bold_open, bold_close, escape, with_url)
        if max_len is None or len(line) <= max_len:
            return line
        if raw_title:
            overflow = len(line) - max_len
            raw_title = raw_title[:max(0, len(raw_title) - overflow - 1)]
            raw_title = raw_title + "…" if raw_title else ""
        elif with_url:
            with_url = False
        else:
            return line[:max_len]


def _game_line(game, raw_title, bold_open, bold_close, escape, with_url):
    prefix = "🆕 NEW " if game.get("is_new") else ""
    title = escape(raw_title)
    platform = escape(str(SOURCE_LABELS.get(game.get("platform"), game.get("platform"))))
    store_url = escape(game.get("store_url") or "") if with_url else ""
    score = int(game.get("metacritic_score") or 0)
    line = f"{prefix}{bold_open}{title}{bold_close} ({platform})"
    if score > 0:
        line += f" · MC {score}"
    if store_url:
        line += f"\n{store_url}"
    return line


def _html_text(value):
    # Telegram HTML 모드는 &, <, > 만 이스케이프하면 된다. 따옴표는 그대로 둔다.
    return html.escape(str(value), quote=False)


def _describe_send_error(error):
    """발송 실패를 로그에 남길 형태로 줄인다.

    요청 URL에 비밀값(봇 토큰, 웹훅 키)이 들어가므로 예외 메시지는 기록하지 않고
    예외 종류와 HTTP 상태 코드만 남긴다.
    """
    status = getattr(getattr(error, "response", None), "status_code", None)
    name = type(error).__name__
    return f"{name} (HTTP {status})" if status else name


def _post_messages(label, post, messages):
    """메시지를 차례로 보낸다. 돌려주는 값: (보낸 게임, 보내지 못한 게임)."""
    sent, failed = [], []
    for text, games in messages:
        try:
            post(text)
            sent.extend(games)
        except Exception as e:
            logger.error("FreeGame %s notification failed: %s", label, _describe_send_error(e))
            failed.extend(games)
    if sent:
        logger.info("FreeGame %s notification sent: %d", label, len(sent))
    return sent, failed


def _discord_send(webhook_url, games):
    def post(text):
        # 제목은 스토어에서 가져온 값이라 @everyone 같은 글자가 들어 있어도 멘션이 나가지 않게 한다.
        payload = {"content": text, "allowed_mentions": {"parse": []}}
        requests.post(webhook_url, json=payload, timeout=10).raise_for_status()

    messages = notifier.build_messages(
        "**무료 게임 알림**", games, notifier.DISCORD_MESSAGE_LIMIT,
        lambda game, max_len: _format_game_line(game, "**", "**", max_len=max_len))
    return _post_messages("Discord", post, messages)


def _telegram_send(bot_token, chat_id, games):
    def post(text):
        requests.post(
            f"https://api.telegram.org/bot{bot_token}/sendMessage",
            json={
                "chat_id": chat_id,
                "text": text,
                "parse_mode": "HTML",
                "disable_web_page_preview": True,
            },
            timeout=10,
        ).raise_for_status()

    messages = notifier.build_messages(
        "무료 게임 알림", games, notifier.TELEGRAM_MESSAGE_LIMIT,
        lambda game, max_len: _format_game_line(game, "<b>", "</b>", _html_text, max_len=max_len))
    return _post_messages("Telegram", post, messages)


def _configured_channels():
    """설정이 완전한 발송 채널. {채널: 게임 목록을 받아 (보낸 게임, 못 보낸 게임)을 돌려주는 함수}"""
    channels = {}
    discord_webhook = ModelSetting.get("notify_discord_webhook")
    telegram_bot_token = ModelSetting.get("notify_telegram_bot_token")
    telegram_chat_id = ModelSetting.get("notify_telegram_chat_id")
    if discord_webhook:
        channels["discord"] = lambda games: _discord_send(discord_webhook, games)
    if telegram_bot_token and telegram_chat_id:
        channels["telegram"] = lambda games: _telegram_send(telegram_bot_token, telegram_chat_id, games)
    return channels


def _send_to_channels(games, channels):
    """채널마다 아직 받지 못한 게임만 보낸다. 실패한 게임은 그 채널만 재시도에 넘긴다."""
    state = ModelFreeGameItem.notify_channel_state(games)
    for channel, send in channels.items():
        todo = []
        for game in games:
            sent, failed = state.get(notifier.game_key(game), (set(), set()))
            if channel in sent or channel in failed or _retry_queue.is_pending(channel, game):
                continue
            todo.append(game)
        # 한 번에 채널당 10개까지만 보내고 나머지는 다음 수집 때 보낸다.
        todo = todo[:MAX_GAMES_PER_ROUND]
        if not todo:
            continue
        sent, failed = send(todo)
        # 재시도를 먼저 잡고 기록한다. 기록이 실패해도 재시도와 다음 채널 발송은 그대로 간다.
        if failed:
            _retry_queue.schedule(channel, failed, _retry_send, _give_up_send)
        if sent:
            _save_notify_state(channel, ModelFreeGameItem.add_notify_channel, sent, channel, "sent")
    _save_notify_state("all", ModelFreeGameItem.finish_notified, games, list(channels))


def _save_notify_state(label, save, *args):
    """발송 뒤 알림 상태를 기록한다.

    발송은 이미 끝났으므로 기록이 실패해도 다시 보내지 않는다. 기록하지 못한 채널은 다음 수집 때 한 번 더 갈 수 있다.
    """
    try:
        save(*args)
    except Exception as e:
        logger.error("FreeGame %s notification sent but saving state failed: %s", label, e)


def _retry_send(channel, games):
    """재시도 타이머에서 부른다. 아직 보내지 못한 게임을 돌려준다."""
    with F.app.app_context(), _notify_lock:
        if not _truthy(ModelSetting.get("notify_enabled")):
            logger.info("FreeGame %s notification retry skipped: notification disabled", channel)
            return []
        channels = _configured_channels()
        send = channels.get(channel)
        if send is None:
            logger.info("FreeGame %s notification retry skipped: channel removed", channel)
            ModelFreeGameItem.finish_notified(games, list(channels))
            return []
        sent, failed = send(games)
        if sent:
            _save_notify_state(channel, ModelFreeGameItem.add_notify_channel, sent, channel, "sent")
            _save_notify_state(channel, ModelFreeGameItem.finish_notified, sent, list(channels))
        return failed


def _give_up_send(channel, games):
    with F.app.app_context(), _notify_lock:
        logger.error(
            "FreeGame %s notification failed after %d retries: %d game(s) marked as failed",
            notifier.CHANNEL_LABELS.get(channel, channel), len(notifier.RETRY_DELAYS_SECONDS), len(games))
        ModelFreeGameItem.add_notify_channel(games, channel, "failed")
        ModelFreeGameItem.finish_notified(games, list(_configured_channels()))


def _is_epic_kr_unavailable(game):
    return game.get("platform") == "epic" and game.get("kr_available") is False


class Logic(PluginModuleBase):
    db_default = {
        "main_auto_start": "False",
        "main_interval": "0 */2 * * *",
        "auto_start": "False",
        "auto_interval": "0 */2 * * *",
        "notify_discord_webhook": "",
        "notify_telegram_bot_token": "",
        "notify_telegram_chat_id": "",
        "notify_enabled": "False",
        "notify_exclude_epic_kr_unavailable": "False",
        "source_epic_enabled": "True",
        "source_steam_enabled": "True",
        "source_gog_enabled": "True",
        "source_indiegala_enabled": "True",
        "source_stove_enabled": "True",
        "source_cheapshark_enabled": "True",
        "last_fetch_started": "",
        "last_fetch_finished": "",
        "new_flags_initialized": "False",
        "notified_backfill_v2_done": "False",
        "scheduler_migration_done": "False",
        INDIEGALA_SEEN_SETTING_KEY: "{}",
    }

    def __init__(self, PM):
        super().__init__(PM, name="main", first_menu="setting", scheduler_desc="FreeGame fetch")

    def plugin_load(self):
        self._migrate_scheduler_settings()
        ModelFreeGameItem.ensure_schema()
        if not _truthy(ModelSetting.get("new_flags_initialized")):
            ModelFreeGameItem.reset_existing_new_flags()
            ModelSetting.set("new_flags_initialized", "True")
        if not _truthy(ModelSetting.get("notified_backfill_v2_done")):
            # 이전 마이그레이션이 SQLite의 ADD COLUMN DEFAULT 동작 때문에 기존 행을
            # notified=0으로 남겨둔 채 백필에 실패했던 결함을 1회 복구한다.
            ModelFreeGameItem.backfill_notified()
            ModelSetting.set("notified_backfill_v2_done", "True")

    def _migrate_scheduler_settings(self):
        """예전 스케줄 설정(auto_start, auto_interval)을 한 번만 옮긴다.

        완료 표시가 없으면 불러올 때마다 다시 옮겨, 사용자가 끈 자동 시작이 다시 켜지고
        기본값으로 되돌린 주기가 예전 값으로 바뀐다.
        """
        if _truthy(ModelSetting.get("scheduler_migration_done")):
            return
        legacy_interval = str(ModelSetting.get("auto_interval") or "").strip()
        if legacy_interval and str(ModelSetting.get("main_interval") or "").strip() in ["", "0 */2 * * *"]:
            ModelSetting.set("main_interval", legacy_interval)
        if _truthy(ModelSetting.get("auto_start")) and not _truthy(ModelSetting.get("main_auto_start")):
            ModelSetting.set("main_auto_start", "True")
        ModelSetting.set("scheduler_migration_done", "True")

    def process_menu(self, sub, req):
        arg = ModelSetting.to_dict()
        arg["package_name"] = package_name
        arg["scheduler"] = str(F.scheduler.is_include(self.get_scheduler_name()))
        arg["is_running"] = str(F.scheduler.is_running(self.get_scheduler_name()))
        arg["source_labels"] = SOURCE_LABELS
        arg["platform_counts"] = ModelFreeGameItem.get_platform_counts()
        if sub == "list":
            return render_template("ff_freegame_main_list.html", arg=arg)
        if sub == "log":
            return render_template("log.html", package=package_name)
        return render_template("ff_freegame_main_setting.html", arg=arg)

    def process_ajax(self, sub, req):
        try:
            if sub == "setting_save":
                ret, _ = ModelSetting.setting_save(req)
                self.setting_save_after(None)
                ret["ret"] = "success"
                return jsonify(ret)
            if sub == "scheduler_toggle":
                if req.form["scheduler"] == "true":
                    self.P.logic.scheduler_start(self.name)
                else:
                    self.P.logic.scheduler_stop(self.name)
                return jsonify({"ret": "success"})
            if sub == "execute_once":
                threading.Thread(target=self.scheduler_function, daemon=True).start()
                return jsonify({"ret": "success"})
            if sub == "web_list":
                ModelFreeGameItem.ensure_schema()
                return jsonify(ModelFreeGameItem.web_list(req))
            if sub == "platform_counts":
                return jsonify({"ret": "success", "data": ModelFreeGameItem.get_platform_counts()})
            return jsonify({"ret": "error", "log": f"unsupported ajax: {sub}"})
        except Exception as e:
            logger.error("Exception:%s", e)
            logger.error(traceback.format_exc())
            return jsonify({"ret": "error", "log": str(e)})

    def setting_save_after(self, change_list):
        if F.scheduler.is_include(self.get_scheduler_name()):
            self.P.logic.scheduler_stop(self.name)
            self.P.logic.scheduler_start(self.name)
        elif _truthy(ModelSetting.get("main_auto_start")):
            self.P.logic.scheduler_start(self.name)

    def scheduler_function(self):
        if not _fetch_lock.acquire(blocking=False):
            logger.info("FreeGame fetch skipped: already running")
            return
        try:
            with F.app.app_context():
                logger.info("FreeGame scheduled fetch started")
                ModelSetting.set("last_fetch_started", datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
                ModelFreeGameItem.ensure_schema()
                enabled_sources = set(_enabled_sources())
                # 꺼 둔 출처에는 요청을 보내지 않는다.
                results = scraper.fetch_all(enabled_sources)
                outcomes = _source_outcomes(results)
                expired_ids = {}
                indiegala_seen = None
                grouped = _split_source_payload(results)
                if "indiegala" in enabled_sources and outcomes.get("indiegala", (SOURCE_FAILED,))[0] != SOURCE_FAILED:
                    grouped["indiegala"], expired_ids["indiegala"], indiegala_seen = _filter_indiegala_items(
                        grouped.get("indiegala", []))
                fresh_free_games = []

                for legacy_source in ["humble", "fanatical", "gmg", "directgames"]:
                    ModelFreeGameItem.replace_source_items(legacy_source, [])

                for source, items in grouped.items():
                    if source not in enabled_sources:
                        continue
                    state, keep_ids = outcomes.get(source, (SOURCE_OK, set()))
                    if state == SOURCE_FAILED:
                        # 실패와 "무료 게임 없음"을 구분해, 실패한 소스의 기존 데이터는 그대로 둔다.
                        ModelFetchLog(source, "error", "fetch failed", 0).save()
                        logger.warning("FreeGame source=%s fetch failed: kept existing items", source)
                        continue
                    # 재시도 취소부터 채널 기록 초기화(replace_source_items)까지를 한 잠금 안에서 해,
                    # 실행 중인 재시도가 옛 기록을 초기화보다 늦게 남기지 않게 한다.
                    with _notify_lock:
                        existing = {
                            row[0]: (bool(row[1]), bool(row[2]))
                            for row in F.db.session.query(
                                ModelFreeGameItem.external_id,
                                ModelFreeGameItem.notified,
                                ModelFreeGameItem.is_free_period,
                            )
                            .filter_by(platform=source)
                            .all()
                        }
                        for item in items:
                            external_id = str(item.get("external_id") or "")
                            known = existing.get(external_id)
                            # 예전에 저장하고 알렸던 IndieGala 게임이 다시 저장되는 경우(notified_before)는 다시 알리지 않는다.
                            item["is_new"] = not item.get("notified_before") and _is_pending_notification(item, known)
                            # Epic 예정 → 무료로 바뀌면 일부 채널만 받았더라도 채널별 기록을 지우고 처음부터 보낸다.
                            # 예정 내용으로 잡혀 있던 재시도는 취소해 옛 내용이 나가지 않게 한다.
                            item["reset_notify"] = _is_epic_free_transition(item, known)
                            if item["reset_notify"]:
                                _retry_queue.cancel(item)
                        ModelFreeGameItem.replace_source_items(
                            source, items, keep_ids=keep_ids, delete_missing=state == SOURCE_OK,
                            expired_ids=expired_ids.get(source, ()))
                    ModelFetchLog(source, state, "", len(items)).save()
                    logger.info("FreeGame source=%s saved=%d", source, len(items))
                    fresh_free_games.extend(items)

                disabled_sources = [source for source in SOURCE_LABELS if source not in enabled_sources]
                if disabled_sources:
                    if "indiegala" in disabled_sources:
                        # 행을 지우기 전에 알림 완료를 기록에 옮겨, 다시 켰을 때 같은 게임을 다시 알리지 않게 한다.
                        _remember_notified_indiegala_rows()
                    ModelFreeGameItem.delete_not_in_sources(enabled_sources)

                logger.info("FreeGame fetch completed: free_candidates=%d enabled_sources=%d", len(fresh_free_games), len(enabled_sources))
                ModelFetchLog("all", "ok", f"free_candidates={len(fresh_free_games)} enabled_sources={len(enabled_sources)}", len(fresh_free_games)).save()
                ModelSetting.set("last_fetch_finished", datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
                self._notify(fresh_free_games)
                if indiegala_seen is not None:
                    # 표시 기록은 DB 저장과 알림이 끝난 뒤에 남긴다. 저장이 실패하면 기록도 남기지 않는다.
                    _save_indiegala_seen_after_notify(indiegala_seen)
        except Exception as e:
            logger.error("Exception:%s", e)
            logger.error(traceback.format_exc())
            ModelFetchLog("all", "error", str(e), 0).save()
        finally:
            _fetch_lock.release()

    def _notify(self, games):
        channels = _configured_channels()
        notify_enabled = _truthy(ModelSetting.get("notify_enabled"))
        if not notify_enabled or not channels:
            # 알림이 꺼져 있거나 보낼 채널이 없는 동안 저장된 게임은 알린 것으로 처리한다.
            # 그러지 않으면 나중에 알림을 켜는 순간 오래된 무료 게임까지 모두 신규로 발송된다.
            pending = [game for game in games or [] if game.get("is_new")]
            if notify_enabled and pending:
                logger.warning(
                    "FreeGame notification skipped: no complete channel (Discord webhook, or Telegram token and chat id); "
                    "%d new game(s) marked as notified", len(pending))
            ModelFreeGameItem.mark_notified(pending)
            return
        # 아직 알리지 않은 게임만 보낸다. 이미 알린 게임을 매 주기 다시 보내지 않는다.
        targets = [game for game in games or [] if game.get("is_new")]
        if _truthy(ModelSetting.get("notify_exclude_epic_kr_unavailable")):
            targets = [game for game in targets if not _is_epic_kr_unavailable(game)]
        if len(targets) == 0:
            return
        with _notify_lock:
            _send_to_channels(targets, channels)
