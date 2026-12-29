# -*- coding: utf-8 -*-
import html
import json
import threading
import traceback
from datetime import datetime, timezone

import requests
from flask import jsonify, render_template
from plugin import PluginModuleBase
from framework import F

from .model import ModelFetchLog, ModelFreeGameItem, ModelSetting
from . import epic_match
from . import notifier
from . import scraper
from .setup import P
from .timeutil import parse_iso


logger = P.logger
package_name = P.package_name
_fetch_lock = threading.Lock()
# 수집 직후 발송과 재시도 발송이 같은 게임의 알림 상태를 동시에 바꾸지 않게 한다.
_notify_lock = threading.RLock()
_retry_queue = notifier.RetryQueue()
# 예전 버전이 IndieGala 게임의 알림 완료를 남기던 설정. 업데이트 뒤 처음으로 다 읽은 수집에서 쓰고 비운다.
LEGACY_INDIEGALA_SEEN_KEY = "indiegala_seen_games"

SOURCE_LABELS = {
    "epic": "Epic",
    "steam": "Steam",
    "gog": "GOG",
    "indiegala": "IndieGala",
    "cheapshark": "CheapShark",
}
# 더 이상 수집하지 않는 출처. 예전에 저장된 행은 수집 때마다 비운다.
# STOVE는 무료로 받을 수 있는 게임을 주는 페이지가 없어 뺐다(체험판뿐이다).
LEGACY_SOURCES = ("humble", "fanatical", "gmg", "directgames", "stove")


def _truthy(value):
    return str(value).lower() == "true"


def _enabled_sources():
    enabled = []
    for source in SOURCE_LABELS:
        if _truthy(ModelSetting.get(f"source_{source}_enabled")):
            enabled.append(source)
    return enabled


def _is_free_now(item):
    return bool(item.get("is_free_period")) or float(item.get("current_price") or 0) == 0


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
            if not _is_free_now(item):
                continue
            if str(item.get("platform") or "") not in ["", normalized_source]:
                continue
            item["platform"] = normalized_source
            grouped[normalized_source].append(item)
    return grouped


def _legacy_notified_indiegala_ids():
    """예전 표시 기록에 알림 완료로 남은 IndieGala 게임. 14일이 지나 행이 지워졌다가 다시 저장돼도 다시 알리지 않는 데 쓴다."""
    try:
        data = json.loads(ModelSetting.get(LEGACY_INDIEGALA_SEEN_KEY) or "{}")
    except Exception:
        return set()
    if not isinstance(data, dict):
        return set()
    return {str(key) for key, value in data.items() if isinstance(value, dict) and value.get("notified")}


def _clear_legacy_indiegala_seen():
    if (ModelSetting.get(LEGACY_INDIEGALA_SEEN_KEY) or "{}") != "{}":
        ModelSetting.set(LEGACY_INDIEGALA_SEEN_KEY, "{}")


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


DISCORD_INTRO_LIMIT = 200
DISCORD_EMBEDS_TOTAL_LIMIT = 5800  # 디스코드 한도는 6000자이고 여유를 둔다
DISCORD_EMBED_TITLE_LIMIT = 256


def _http_url(value):
    value = str(value or "")
    return value if value.startswith(("http://", "https://")) else ""


def _free_end_text(game):
    """무료 종료 시각. 디스코드 타임스탬프라서 보는 사람의 시간대로 보인다. 시간대가 없는 값은 UTC로 본다."""
    free_end = parse_iso(game.get("free_end"))
    if free_end is None:
        return ""
    if free_end.tzinfo is None:
        free_end = free_end.replace(tzinfo=timezone.utc)
    return f"<t:{int(free_end.timestamp())}:f>까지"


_DISCORD_MARKDOWN_CHARS = "\\[]*_~|`#>"


def _discord_intro(game):
    """스토어가 주는 짧은 게임 소개. 줄바꿈과 겹친 공백을 정리하고, 마크다운으로 읽히지 않게 이스케이프한 뒤 길면 자른다.
    외부 글이라 `[글자](주소)` 같은 숨김 링크나 서식이 먹지 않게 해야 한다. 없으면 빈 문자열."""
    text = " ".join(html.unescape(str(game.get("description") or "")).split())
    text = "".join("\\" + ch if ch in _DISCORD_MARKDOWN_CHARS else ch for ch in text)
    if len(text) > DISCORD_INTRO_LIMIT:
        text = text[:DISCORD_INTRO_LIMIT - 1]
        # 자른 자리가 이스케이프 한가운데면(역슬래시 홀수 개로 끝남) 그 역슬래시를 뺀다.
        if (len(text) - len(text.rstrip("\\"))) % 2:
            text = text[:-1]
        text = text.rstrip() + "…"
    return text


def _is_wide_image(game):
    """큰 이미지로 보여 줘도 되는지. CheapShark의 이미지는 출처에 따라 작은 캡슐일 수 있어,
    Steam 헤더나 Epic 이미지로 알려진 것만 큰 이미지로 쓰고 나머지는 썸네일로 쓴다."""
    if game.get("platform") != "cheapshark":
        return True
    url = str(game.get("image_url") or "")
    return "/header." in url or "epicgames.com/" in url


def _discord_embed(game, used_urls, with_intro=True):
    """게임 하나를 임베드 카드로 만든다. 제목이 스토어 링크이므로 본문에 주소를 따로 쓰지 않는다.

    같은 메시지에서 이미 쓴 주소(used_urls)는 제목 링크로 걸지 않고 설명에 적는다. 디스코드가 같은 주소의 카드를 하나로 합칠 수 있다.
    """
    prefix = "🆕 " if game.get("is_new") else ""
    title = f"{prefix}{game.get('title') or 'Unknown'}"
    if len(title) > DISCORD_EMBED_TITLE_LIMIT:
        title = title[:DISCORD_EMBED_TITLE_LIMIT - 1] + "…"
    score = int(game.get("metacritic_score") or 0)
    details = [
        str(SOURCE_LABELS.get(game.get("platform"), game.get("platform"))),
        f"MC {score}" if score > 0 else "",
        _free_end_text(game),
    ]
    embed = {"title": title, "description": " · ".join(part for part in details if part)}
    intro = _discord_intro(game) if with_intro else ""
    if intro:
        embed["description"] = f"{embed['description']}\n{intro}"
    url = _http_url(game.get("store_url"))
    if url and url not in used_urls:
        used_urls.add(url)
        embed["url"] = url
    elif url:
        # 제목 링크는 카드 합침을 피하려고 걸지 않고, 눌러 볼 곳은 설명에 남긴다.
        embed["description"] = f"{embed['description']}\n[스토어 열기]({url})"
    if _http_url(game.get("image_url")):
        embed["image" if _is_wide_image(game) else "thumbnail"] = {"url": game["image_url"]}
    return embed


def _embeds_length(embeds):
    return sum(len(e.get("title", "")) + len(e.get("description", "")) for e in embeds)


def _discord_embeds(batch):
    used_urls = set()
    embeds = [_discord_embed(game, used_urls) for game in batch]
    if _embeds_length(embeds) > DISCORD_EMBEDS_TOTAL_LIMIT:
        # 한 메시지의 임베드 글자 합계 한도를 넘으면 소개를 빼고 보낸다.
        used_urls = set()
        embeds = [_discord_embed(game, used_urls, with_intro=False) for game in batch]
    return embeds


def _discord_send(webhook_url, games):
    def post(payload):
        requests.post(webhook_url, json=payload, timeout=10).raise_for_status()

    batches = notifier.chunk_games(games)
    messages = [
        # 제목은 스토어에서 가져온 값이라 @everyone 같은 글자가 들어 있어도 멘션이 나가지 않게 한다.
        ({"content": notifier.batch_header("**무료 게임 알림**", index, len(batches)),
          "embeds": _discord_embeds(batch),
          "allowed_mentions": {"parse": []}}, batch)
        for index, batch in enumerate(batches, 1)
    ]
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

    batches = notifier.chunk_games(games)
    messages = []
    for index, batch in enumerate(batches, 1):
        messages.extend(notifier.build_messages(
            notifier.batch_header("무료 게임 알림", index, len(batches)), batch, notifier.TELEGRAM_MESSAGE_LIMIT,
            lambda game, max_len: _format_game_line(game, "<b>", "</b>", _html_text, max_len=max_len)))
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


def _is_kr_unavailable(game):
    """한국에서 받을 수 없다고 확인한 게임. 확인하지 못한 게임은 알림 대상이다.
    Steam 기준으로 추정한 CheapShark 항목(kr_indicative)은 다른 상점의 키 판매 지역과 다를 수 있어 알림에서 빼지 않는다."""
    return not game.get("kr_indicative") and scraper.kr_available(game) is False


def _split_epic_duplicates(targets, peers):
    """알릴 게임에서 같은 게임의 중복 알림을 따로 뺀다. peers는 이번 수집 항목과 저장된 행을 합친 비교 대상이다.

    - CheapShark의 Epic 상점 항목은 같은 제목의 Epic 항목이 있으면 뺀다(Epic이 이미 알려졌거나 이번 수집이
      실패해 저장된 행만 남은 경우도 포함). Epic 수집을 끄면 행이 지워져 비교 대상이 없으므로 그대로 알린다.
    - Epic 항목은 같은 제목의 CheapShark Epic 상점 항목을 이미 실제로 보냈다면 뺀다(CheapShark가 먼저 올라온 경우).
      "실제로 보냄"은 저장된 행의 sent(notify_sent가 비어 있지 않음)로만 본다. 중복이라 뺀 항목은 notified만
      True라서, 그것으로 판단하면 Epic 발송이 실패한 뒤 재시작했을 때 두 알림이 모두 사라진다.
    """
    epic_titles = {epic_match.title_key(g) for g in peers if g.get("platform") == "epic"} - {""}
    sent_cs_titles = {epic_match.title_key(g) for g in peers
                      if g.get("platform") == "cheapshark" and epic_match.is_cheapshark_epic_store(g)
                      and g.get("sent")} - {""}
    kept, duplicates = [], []
    for game in targets:
        key = epic_match.title_key(game)
        if game.get("platform") == "cheapshark" and epic_match.is_cheapshark_epic_store(game):
            # 일부 채널에만 보낸 항목은 남은 채널에 보내야 하므로 뺀 것으로 처리하지 않는다(이미 보낸 채널은 건너뛴다).
            duplicate = key in epic_titles and key not in sent_cs_titles
        else:
            duplicate = game.get("platform") == "epic" and key in sent_cs_titles
        (duplicates if duplicate else kept).append(game)
    return kept, duplicates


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
        "source_cheapshark_enabled": "True",
        "last_fetch_started": "",
        "last_fetch_finished": "",
        "new_flags_initialized": "False",
        "notified_backfill_v2_done": "False",
        "scheduler_migration_done": "False",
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
                grouped = _split_source_payload(results)
                fresh_free_games = []

                for legacy_source in LEGACY_SOURCES:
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
                    # 실행 중인 재시도가 알림 상태를 기록하는 동안 같은 행을 바꾸지 않는다.
                    with _notify_lock:
                        notified = {
                            row[0]: bool(row[1])
                            for row in F.db.session.query(
                                ModelFreeGameItem.external_id,
                                ModelFreeGameItem.notified,
                            )
                            .filter_by(platform=source)
                            .all()
                        }
                        legacy_notified = _legacy_notified_indiegala_ids() if source == "indiegala" else set()
                        for item in items:
                            external_id = str(item.get("external_id") or "")
                            # 처음 보거나 아직 알리지 않은 게임이 알림 대상이다.
                            item["is_new"] = not notified.get(external_id) and external_id not in legacy_notified
                        ModelFreeGameItem.replace_source_items(
                            source, items, keep_ids=keep_ids, delete_missing=state == SOURCE_OK)
                        if source == "indiegala":
                            # 이전 버전에서 알린 게임은 알림 완료로 저장한다. 예전 기록은 다 읽은 수집에서만 비운다
                            # (일부만 읽은 수집에서 비우면 못 읽은 게임이 다음 수집에서 다시 알림으로 나간다).
                            if legacy_notified:
                                ModelFreeGameItem.mark_notified(
                                    [item for item in items if str(item.get("external_id") or "") in legacy_notified])
                            if state == SOURCE_OK:
                                _clear_legacy_indiegala_seen()
                    ModelFetchLog(source, state, "", len(items)).save()
                    logger.info("FreeGame source=%s saved=%d", source, len(items))
                    fresh_free_games.extend(items)

                disabled_sources = [source for source in SOURCE_LABELS if source not in enabled_sources]
                if disabled_sources:
                    ModelFreeGameItem.delete_not_in_sources(enabled_sources)

                logger.info("FreeGame fetch completed: free_candidates=%d enabled_sources=%d", len(fresh_free_games), len(enabled_sources))
                ModelFetchLog("all", "ok", f"free_candidates={len(fresh_free_games)} enabled_sources={len(enabled_sources)}", len(fresh_free_games)).save()
                ModelSetting.set("last_fetch_finished", datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
                self._notify(fresh_free_games)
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
            targets = [game for game in targets if not _is_kr_unavailable(game)]
        # 같은 게임이 Epic과 CheapShark에 함께 있으면 한 번만 알리고, 빠진 항목은 알린 것으로 처리한다.
        # 한국 미출시 제외를 먼저 해서, 제외된 게임이 알린 것으로 처리되지 않게 한다.
        if any(game.get("platform") in ("epic", "cheapshark") for game in targets):
            with F.app.app_context():
                stored = ModelFreeGameItem.epic_store_peers()
            targets, duplicates = _split_epic_duplicates(targets, list(games or []) + list(stored))
            if duplicates:
                ModelFreeGameItem.mark_notified(duplicates)
        if len(targets) == 0:
            return
        with _notify_lock:
            _send_to_channels(targets, channels)
