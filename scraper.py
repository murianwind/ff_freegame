# -*- coding: utf-8 -*-
"""
Game deal scrapers:
  - Epic Games Store
  - CheapShark
  - GOG
  - IndieGala
"""
import logging
import math
import re
import threading
import time

import requests

from .epic_match import is_cheapshark_epic_store, title_key
from .timeutil import parse_iso

log = logging.getLogger(__name__)

_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
    "Accept": "application/json",
}
_HTML_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "ko-KR,ko;q=0.9,en-US;q=0.8",
}
_TIMEOUT = 20


class FetchError(Exception):
    """수집 요청이 실패했다. "무료 게임이 없음"과 구분해 기존 데이터를 지우지 않게 한다."""


def _as_float(value):
    """숫자로 바꾸지 못하는 값(None, 빈 문자열, 글자, nan, inf)은 0.0으로 본다."""
    try:
        number = float(value)
    except (TypeError, ValueError):
        return 0.0
    return number if math.isfinite(number) else 0.0


def _as_int(value):
    """"87.5" 같은 소수 문자열도 정수로 읽는다. 바꾸지 못하면 0."""
    return int(_as_float(value))


class FetchResult(list):
    """수집 결과 목록. 일부 실패가 있으면 그 사실을 함께 담는다.

    keep_ids: 상태를 확인하지 못해 기존 행을 지우면 안 되는 external_id.
    complete: False이면 일부만 읽은 결과라, 목록에 없는 기존 행도 지우지 않는다.
    """

    def __init__(self, items=(), keep_ids=(), complete=True):
        super().__init__(items)
        self.keep_ids = set(keep_ids)
        self.complete = complete


def _require_list(value, label):
    """응답에 있어야 할 목록이 없으면 "결과 없음"이 아니라 수집 실패다(차단·개편 응답도 200으로 온다)."""
    if not isinstance(value, list):
        log.warning("%s: unrecognized response", label)
        raise FetchError(f"{label}: unrecognized response")
    return value


def _get(url, html=False, **kwargs):
    headers = _HTML_HEADERS if html else _HEADERS
    if "headers" not in kwargs:
        kwargs["headers"] = headers
    resp = requests.get(url, timeout=_TIMEOUT, **kwargs)
    resp.raise_for_status()
    return resp


_CS_BASE = "https://www.cheapshark.com/api/1.0"
_CS_INDIEGALA_STORE_ID = "30"
_CS_DEDICATED_STORE_IDS = {"1", "7", "30"}
_MC_CACHE = {}
_MC_CACHE_MAX = 2000
_MC_CACHE_LOCK = threading.Lock()
_TITLE_SUFFIX_RE = re.compile(
    r"\b("
    r"complete|deluxe|ultimate|definitive|gold|premium|collector'?s|anniversary|remastered|remaster|"
    r"goty|game\s+of\s+the\s+year|enhanced|extended|special|standard|starter|pack|bundle|edition"
    r")\b",
    re.IGNORECASE,
)


def _normalize_game_title(title):
    text = str(title or "").lower()
    text = re.sub(r"[™®©]", " ", text)
    text = re.sub(r"[\[\(].*?[\]\)]", " ", text)
    text = re.sub(r"\b\d{4}\b", " ", text)
    text = re.sub(r"[:\-–—|_/]+", " ", text)
    text = _TITLE_SUFFIX_RE.sub(" ", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text


def _title_candidates(title):
    base = str(title or "").strip()
    normalized = _normalize_game_title(base)
    variants = []
    for item in (base, normalized):
        item = str(item or "").strip()
        if item and item not in variants:
            variants.append(item)
    if ":" in base:
        head = _normalize_game_title(base.split(":", 1)[0])
        if head and head not in variants:
            variants.append(head)
    if "-" in base:
        head = _normalize_game_title(base.split("-", 1)[0])
        if head and head not in variants:
            variants.append(head)
    return variants


def _metacritic_from_deal(d):
    score = _as_int(d.get("metacriticScore"))
    link = d.get("metacriticLink") or ""
    if link and link.startswith("/"):
        link = "https://www.metacritic.com" + link
    return score, link


def _deal_match_score(deal, target):
    deal_title = _normalize_game_title(deal.get("title") or "")
    if not deal_title or not target:
        return 0
    if deal_title == target:
        return 100
    target_words = set(target.split())
    deal_words = set(deal_title.split())
    if len(target_words) <= 1:
        return 0
    if deal_title.startswith(target) or target.startswith(deal_title):
        return 80
    if not target_words or not deal_words:
        return 0
    overlap = len(target_words & deal_words)
    return int((overlap / max(len(target_words), len(deal_words))) * 70)


def _mc_cache_get(key):
    with _MC_CACHE_LOCK:
        return _MC_CACHE.get(key)


def _mc_cache_put(key, value):
    with _MC_CACHE_LOCK:
        _MC_CACHE.pop(key, None)
        while len(_MC_CACHE) >= _MC_CACHE_MAX:
            _MC_CACHE.pop(next(iter(_MC_CACHE)))
        _MC_CACHE[key] = value
    return value


def _cheapshark_metacritic_lookup(title="", steam_appid=None):
    key = f"{steam_appid or ''}:{title or ''}".lower()
    cached = _mc_cache_get(key)
    if cached is not None:
        return cached
    if not (steam_appid or title):
        return (0, "")
    try:
        best = None
        if steam_appid:
            deals = _get(f"{_CS_BASE}/deals", params={"pageSize": 5, "steamAppID": steam_appid}).json()
            best = next((deal for deal in deals or [] if _as_int(deal.get("metacriticScore")) > 0), None)
            if best is None and deals:
                best = deals[0]
        if best is None:
            for candidate in _title_candidates(title):
                deals = _get(f"{_CS_BASE}/deals", params={"pageSize": 12, "title": candidate}).json()
                target = _normalize_game_title(candidate)
                ranked = sorted(
                    (deal for deal in deals or [] if _as_int(deal.get("metacriticScore")) > 0),
                    key=lambda deal: _deal_match_score(deal, target),
                    reverse=True,
                )
                if ranked and _deal_match_score(ranked[0], target) >= 45:
                    best = ranked[0]
                    break
        return _mc_cache_put(key, _metacritic_from_deal(best or {}))
    except Exception as e:
        # 일시적인 오류일 수 있으니 실패 결과는 캐시하지 않고 다음 수집 때 다시 조회한다.
        log.debug("CheapShark metacritic lookup failed title=%s appid=%s: %s", title, steam_appid, e)
        return (0, "")


_IMAGE_EXISTS_CACHE = {}


def _image_exists(url):
    """이미지 주소가 있는지: 200이면 True, 404면 False, 요청 실패나 그 밖의 응답이면 None(판단 불가).
    무료로 확인된 항목에만 부르므로 요청이 적고, 결과는 메모리에 기억해 같은 주소를 다시 묻지 않는다."""
    if url in _IMAGE_EXISTS_CACHE:
        return _IMAGE_EXISTS_CACHE[url]
    try:
        status = requests.head(url, timeout=_TIMEOUT, headers=_HEADERS, allow_redirects=True).status_code
    except Exception as e:
        log.debug("Image existence check failed url=%s: %s", url, e)
        return None
    if status not in (200, 404):
        return None
    _IMAGE_EXISTS_CACHE[url] = status == 200
    return status == 200


def _cs_image_url(d):
    """CheapShark의 thumb는 Steam 연결 항목이면 231x87 작은 캡슐이라 알림 카드에서 잘려 보인다.
    Steam 앱 번호가 있으면 같은 게임의 Steam 헤더 이미지(460x215)를 쓰고, 없으면 받은 이미지를 그대로 쓴다."""
    app_id = str(d.get("steamAppID") or "").strip()
    if app_id.isdigit() and int(app_id) > 0:
        header = f"https://shared.fastly.steamstatic.com/store_item_assets/steam/apps/{int(app_id)}/header.jpg"
        # 일부 게임(실제 응답 45개 중 2개)은 헤더 파일이 없어 404이므로, 있을 때만 바꾼다.
        if _image_exists(header):
            return header
    return d.get("thumb", "") or ""


def _cs_deal(d, override_platform=None):
    store_id = str(d.get("storeID", "1"))
    platform = override_platform or "cheapshark"
    disc = _as_int(d.get("savings"))
    orig = _as_float(d.get("normalPrice"))
    curr = _as_float(d.get("salePrice"))
    rating = _as_float(d.get("steamRatingPercent"))
    rc = _as_int(d.get("steamRatingCount"))
    deal_id = d.get("dealID", "")
    game_id = d.get("gameID", "")
    title = d.get("title", "")
    mc_score, mc_url = _metacritic_from_deal(d)
    is_free_period = curr == 0.0 and orig > 0.0
    return {
        "external_id": f"cs_{game_id}_{store_id}",
        "platform": platform,
        "title": title,
        "image_url": _cs_image_url(d),
        "store_url": f"https://www.cheapshark.com/redirect?dealID={deal_id}" if deal_id else "https://www.cheapshark.com",
        "original_price": orig,
        "current_price": curr,
        "discount_pct": disc,
        "is_free_period": is_free_period,
        "free_end": None,
        "genres": [],
        "rating": rating,
        "rating_count": rc,
        "metacritic_score": mc_score,
        "metacritic_url": mc_url,
    }


def fetch_cheapshark_deals(min_discount=75, max_pages=3):
    results, seen = [], set()
    for page in range(max_pages):
        try:
            deals = _get(f"{_CS_BASE}/deals", params={
                "lowerPrice": 0,
                "upperPrice": 0,
                "sortBy": "Savings",
                "desc": 1,
                "pageSize": 60,
                "pageNumber": page,
                "onSale": 1,
            }).json()
        except Exception as e:
            log.warning("CheapShark page %d failed: %s", page, e)
            raise FetchError("CheapShark fetch failed") from e
        _require_list(deals, "CheapShark deals")
        if not deals:
            break
        for d in deals:
            store_id = str(d.get("storeID", ""))
            if store_id in _CS_DEDICATED_STORE_IDS:
                continue
            if _as_int(d.get("savings")) < min_discount:
                break
            orig = _as_float(d.get("normalPrice"))
            curr = _as_float(d.get("salePrice"))
            if not (curr == 0.0 and orig > 0.0):
                continue
            key = f"{d.get('gameID', '')}_{store_id}"
            if key in seen:
                continue
            seen.add(key)
            game = _cs_deal(d)
            _mark_cs_steam_kr(game, d)
            results.append(game)
    return results


def _mark_cs_steam_kr(game, d):
    """Steam 앱 번호가 있는 Epic 상점이 아닌 항목은 Steam의 한국 판매 여부를 따른다(무료로 확인된 항목만 부른다).
    Epic 상점 항목은 Epic 수집 결과를 따르므로(_copy_epic_kr_to_cheapshark) 여기서 조회하지 않는다."""
    app_id = str(d.get("steamAppID") or "").strip()
    if not app_id.isdigit() or int(app_id) <= 0 or is_cheapshark_epic_store(game):
        return
    # 다른 상점의 키는 Steam 판매 여부와 판매 지역이 다를 수 있다. 그래서 목록의 KO 배지에만 쓰고
    # 알림 제외에는 쓰지 않도록 kr_indicative로 표시한다.
    game["kr_indicative"] = True
    kr = _steam_kr_available(int(app_id))
    if kr is not None:
        game["kr_available"] = kr


def fetch_indiegala_deals(min_discount=30, max_pages=3):
    """CheapShark에 올라온 IndieGala 할인 중 지금 무료인 게임만 돌려준다.

    유료 할인은 어차피 저장하지 않으므로 여기서 걸러, 뒤의 메타크리틱 조회가 그 항목까지 요청하지 않게 한다.
    """
    store_id = _CS_INDIEGALA_STORE_ID
    results, seen = [], set()
    for page in range(max_pages):
        try:
            deals = _get(f"{_CS_BASE}/deals", params={
                "storeID": store_id,
                "sortBy": "Savings",
                "desc": 1,
                "pageSize": 60,
                "pageNumber": page,
                "onSale": 1,
            }).json()
        except Exception as e:
            log.warning("CheapShark store=%s page %d failed: %s", store_id, page, e)
            raise FetchError(f"CheapShark store={store_id} fetch failed") from e
        _require_list(deals, f"CheapShark store={store_id} deals")
        if not deals:
            break
        for d in deals:
            if _as_int(d.get("savings")) < min_discount:
                break
            orig = _as_float(d.get("normalPrice"))
            curr = _as_float(d.get("salePrice"))
            if not (curr == 0.0 and orig > 0.0):
                continue
            key = f"{d.get('gameID', '')}_{store_id}"
            if key in seen:
                continue
            seen.add(key)
            results.append(_cs_deal(d, "indiegala"))
    return results


_STEAM_SEARCH_URL = "https://store.steampowered.com/search/results/"
_STEAM_FEATURED_URL = "https://store.steampowered.com/api/featuredcategories"
_STEAM_APPDETAILS_URL = "https://store.steampowered.com/api/appdetails"


def _steam_intro(appid, detail):
    """한국어 한 줄 소개. 한국어 조회가 실패하거나 비어 있으면 이미 받은 영어 소개를 쓴다."""
    try:
        data = _get(_STEAM_APPDETAILS_URL, params={"appids": appid, "cc": "us", "l": "koreana"}).json()
        text = str(((data.get(str(appid)) or {}).get("data") or {}).get("short_description") or "")
        if text:
            return text
    except Exception as e:
        log.debug("Steam Korean intro lookup failed appid=%s: %s", appid, e)
    return str(detail.get("short_description") or "")


def _steam_appdetails(appid: int):
    """상세 정보. Steam이 success=false로 답하면 None, 요청이 실패하면 예외를 그대로 올린다."""
    data = _get(_STEAM_APPDETAILS_URL, params={"appids": appid, "cc": "us", "l": "en"}).json()
    if str(appid) not in data:
        raise ValueError(f"Steam appdetails has no entry for {appid}")
    app_data = data[str(appid)]
    if not app_data.get("success"):
        return None
    return app_data.get("data")


def _steam_kr_available(appid: int):
    """한국에서 받을 수 있는지. 한국 기준 조회가 success=false면 False(Steam이 지역 제한 앱에 주는 응답),
    success=true면 True. 조회가 실패했거나 응답에 항목이 없으면 판단할 수 없어 None이다."""
    try:
        data = _get(_STEAM_APPDETAILS_URL, params={"appids": appid, "cc": "kr", "l": "en"}).json()
        entry = data[str(appid)]
        return bool(entry["success"])
    except Exception as e:
        log.warning("Steam KR availability unknown for %s: %s", appid, e)
        return None


def _steam_game_dict(appid: int, detail: dict):
    price_overview = detail.get("price_overview") or {}
    original = price_overview.get("initial", 0) / 100
    current  = price_overview.get("final", 0) / 100
    discount = price_overview.get("discount_percent", 0)
    rec = detail.get("recommendations") or {}
    genres = [g.get("description", "") for g in (detail.get("genres") or [])]
    categories = [c.get("description", "") for c in (detail.get("categories") or [])]

    free_weekend = any("Free Weekend" in c for c in categories)

    # 상시 F2P 제외: is_free=True이면서 원가가 없는 경우 (행사 중 is_free=True로 바뀌므로 original > 0이면 행사로 간주)
    is_f2p = detail.get("is_free", False)
    permanently_free = is_f2p and original <= 0 and not free_weekend
    if permanently_free:
        return None

    # discount_percent=100 을 우선 신뢰 (final 값이 0이 아닌 경우도 있음 — Steam API 불일치)
    is_free_period = (original > 0.0 and (current == 0.0 or discount == 100)) or free_weekend
    if not is_free_period:
        return None
    mc_score, mc_url = _cheapshark_metacritic_lookup(detail.get("name", ""), steam_appid=appid)

    return {
        "external_id":    f"steam_{appid}",
        "platform":       "steam",
        "title":          detail.get("name", ""),
        "image_url":      detail.get("header_image", ""),
        "description":    _steam_intro(appid, detail),
        "store_url":      f"https://store.steampowered.com/app/{appid}/",
        "original_price": original,
        "current_price":  current,
        "discount_pct":   discount,
        "is_free_period": True,
        "free_end": None,
        "genres":         genres,
        "rating": 0.0, "rating_count": rec.get("total", 0),
        "metacritic_score": mc_score,
        "metacritic_url": mc_url,
    }


def _fetch_steam_search_appids(max_pages: int = 5) -> list:
    try:
        from bs4 import BeautifulSoup
    except ImportError as e:
        log.warning("BeautifulSoup not installed; Steam search skipped")
        raise FetchError("BeautifulSoup not installed") from e
    appids, seen = [], set()
    for page in range(1, max_pages + 1):
        try:
            resp = _get(_STEAM_SEARCH_URL, params={
                "specials": 1, "maxprice": "free", "cc": "us", "l": "english",
                "infinite": 1, "start": (page - 1) * 25, "count": 25, "json": 1,
            }, headers={
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
                "Accept": "application/json, text/javascript, */*; q=0.01",
                "X-Requested-With": "XMLHttpRequest",
                "Referer": "https://store.steampowered.com/",
            })
            try:
                payload = resp.json()
            except ValueError:
                payload, html_chunk = None, resp.text
            else:
                html_chunk = payload.get("results_html") if isinstance(payload, dict) else None
                if not isinstance(html_chunk, str):
                    raise FetchError("Steam search: unrecognized response")
            soup = BeautifulSoup(html_chunk, "html.parser")
            items = soup.find_all("a", attrs={"data-ds-appid": True})
            # JSON이 아닌 응답은 게임 링크가 있을 때만 검색 결과로 인정한다.
            if payload is None and not items:
                raise FetchError("Steam search: unrecognized response")
            if not items:
                break
            for a in items:
                for part in a["data-ds-appid"].split(","):
                    try:
                        aid = int(part.strip())
                        if aid > 0 and aid not in seen:
                            seen.add(aid)
                            appids.append(aid)
                    except ValueError:
                        pass
            if len(items) < 25:
                break
        except Exception as e:
            log.warning("Steam search page %d failed: %s", page, e)
            raise FetchError("Steam search failed") from e
    log.info("Steam search: %d appid(s)", len(appids))
    return appids


def _fetch_steam_featured_appids() -> list:
    appids, seen = [], set()
    try:
        data = _get(_STEAM_FEATURED_URL, params={"cc": "us", "l": "en"}).json()
    except Exception as e:
        log.warning("Steam featuredcategories failed: %s", e)
        raise FetchError("Steam featuredcategories failed") from e
    categories = data.values() if isinstance(data, dict) else []
    if not any(isinstance(val, dict) and isinstance(val.get("items"), list) for val in categories):
        log.warning("Steam featuredcategories: unrecognized response")
        raise FetchError("Steam featuredcategories: unrecognized response")
    target_keys = {"specials", "coming_soon", "top_sellers", "new_releases", "free_to_play", "weekend_deals"}
    for key, val in data.items():
        if not isinstance(val, dict):
            continue
        if key not in target_keys:
            name = (val.get("name") or "").lower()
            if not any(k in name for k in ("free", "weekend", "special")):
                continue
        for item in (val.get("items") or []):
            aid = item.get("id") or item.get("appid")
            try:
                aid = int(aid)
                if aid > 0 and aid not in seen:
                    seen.add(aid)
                    appids.append(aid)
            except (ValueError, TypeError):
                pass
    log.info("Steam featured: %d appid(s)", len(appids))
    return appids


def fetch_steam_free(max_detail_calls: int = 60) -> list:
    from concurrent.futures import ThreadPoolExecutor, as_completed
    seen, candidates = set(), []
    for aid in _fetch_steam_search_appids() + _fetch_steam_featured_appids():
        if aid not in seen:
            seen.add(aid)
            candidates.append(aid)
    # 한도를 넘은 후보는 이번에 확인하지 않는다. 그 게임의 기존 행은 지우지 않게 보존 대상으로 남긴다.
    skipped = candidates[max_detail_calls:]
    candidates = candidates[:max_detail_calls]
    log.info("Steam: %d candidate(s) to validate, %d skipped by limit", len(candidates), len(skipped))

    def _process(appid):
        # 후보 하나의 예외가 Steam 전체(나아가 fetch_all)를 멈추지 않게 한다.
        # 상태를 확인하지 못한 후보는 (None, True)로 돌려 기존 행을 지우지 않게 한다.
        try:
            return _process_candidate(appid), False
        except Exception as e:
            log.warning("Steam candidate %s skipped: %s", appid, e)
            return None, True

    def _process_candidate(appid):
        detail = _steam_appdetails(appid)
        if not detail:
            return None
        if detail.get("type", "").lower() not in ("game", "bundle", ""):
            return None
        title = detail.get("name", "")
        if _DEMO_TITLE_RE.search(title):
            log.debug("Steam: skipping demo/trial: %s", title)
            return None
        game = _steam_game_dict(appid, detail)
        if not (game and game.get("is_free_period")):
            return None
        # 무료로 확인된 게임만 한국 판매 여부를 조회한다(목록의 KO 표시와 알림 제외에 쓴다).
        kr = _steam_kr_available(appid)
        if kr is not None:
            game["kr_available"] = kr
        return game

    results = FetchResult(keep_ids={f"steam_{aid}" for aid in skipped})
    with ThreadPoolExecutor(max_workers=8) as executor:
        futures = {executor.submit(_process, aid): aid for aid in candidates}
        for future in as_completed(futures):
            game, failed = future.result()
            if failed:
                results.keep_ids.add(f"steam_{futures[future]}")
            elif game:
                results.append(game)

    log.info("Steam free: %d game(s) found, %d unchecked", len(results), len(results.keep_ids))
    return results


_EPIC_GQL_URL = "https://store-site-backend-static-ipv4.ak.epicgames.com/freeGamesPromotions"
_EPIC_INVALID_SLUGS = {"home", "", "/home", "[]"}
_DEMO_TITLE_RE = re.compile(r"\b(demo|prologue|trial|playtest|beta|free\s*to\s*play|f2p)\b", re.IGNORECASE)
def _epic_elements(data):
    """freeGamesPromotions 응답의 게임 목록. 그 자리에 목록이 없으면 None."""
    try:
        elements = data["data"]["Catalog"]["searchStore"]["elements"]
    except (KeyError, TypeError, IndexError):
        return None
    return elements if isinstance(elements, list) else None


# 한국 상점 페이지에 뜨는 "출시 절차 확인/준비 중" 문구 — 이 게임은 국내에서 다운로드가 불가능하다.
def _fetch_epic_kr_catalog():
    """KR 국가 기준 무료 프로모션 목록을 조회해 (id 집합, 제목 집합)을 반환한다.

    Epic은 한국 심의(출시 절차) 미확정 게임을 KR 국가 조회 결과에서 아예 제외하므로,
    US 목록에는 있지만 KR 목록에 없는 게임 = "대한민국에서의 출시 절차를 확인 또는
    준비 중입니다" 상태로 판별할 수 있다. 상점 HTML을 긁는 방식(봇 차단 403으로
    사실상 항상 실패)을 대체한다. 조회 실패 시 None을 반환하며, 이 경우 호출부는
    판단하지 않는다(KO를 붙이지도, 알림에서 빼지도 않는다. 오탐 제외 방지).
    """
    try:
        data = _get(_EPIC_GQL_URL, params={"locale": "en", "country": "KR", "allowCountries": "KR"}).json()
    except Exception as e:
        log.warning("Epic KR catalog fetch failed(한국 판매 여부 판단 생략): %s", e)
        return None
    elements = _epic_elements(data)
    if elements is None:
        log.warning("Epic KR catalog: unrecognized response(한국 판매 여부 판단 생략)")
        return None
    ids = {str(el.get("id") or "") for el in elements if el.get("id")}
    titles = {str(el.get("title") or "").strip().lower() for el in elements if el.get("title")}
    return ids, titles


def _epic_store_url(el):
    for m in el.get("offerMappings") or []:
        slug = (m.get("pageSlug") or "").strip()
        if slug and slug not in _EPIC_INVALID_SLUGS:
            return f"https://store.epicgames.com/ko/p/{slug}"
    for m in ((el.get("catalogNs") or {}).get("mappings") or []):
        slug = (m.get("pageSlug") or "").strip()
        if slug and slug not in _EPIC_INVALID_SLUGS:
            return f"https://store.epicgames.com/ko/p/{slug}"
    slug = (el.get("productSlug") or "").strip().rstrip("/")
    if slug and slug not in _EPIC_INVALID_SLUGS:
        return f"https://store.epicgames.com/ko/p/{slug}"
    slug = (el.get("urlSlug") or "").strip()
    if slug and slug not in _EPIC_INVALID_SLUGS:
        return f"https://store.epicgames.com/ko/p/{slug}"
    return "https://store.epicgames.com/ko/free-games"


_EPIC_CONTENT_URL = "https://store-content-ipv4.ak.epicgames.com/api/ko/content/products/{slug}"


def _fetch_epic_intro(store_url):
    """스토어 페이지의 한국어 한 줄 소개. 무료 목록의 description은 제목뿐이라 쓰지 않는다.
    상품 주소가 없거나 조회에 실패하면 빈 문자열이다(알림은 소개 없이 간다)."""
    match = re.search(r"/p/([^/?#]+)", str(store_url or ""))
    if not match:
        return ""
    try:
        data = _get(_EPIC_CONTENT_URL.format(slug=match.group(1))).json()
        for page in data.get("pages") or []:
            if isinstance(page, dict) and page.get("type") == "productHome":
                about = (page.get("data") or {}).get("about") or {}
                intro = str(about.get("shortDescription") or "")
                if intro:
                    return intro
                break
        # 응답 모양이 바뀌면 소개가 조용히 사라지므로 알 수 있게 남긴다. 수집 자체는 성공시킨다.
        log.warning("Epic intro not found in store content slug=%s (알림은 소개 없이 갑니다)", match.group(1))
    except Exception as e:
        log.warning("Epic intro lookup failed slug=%s: %s (알림은 소개 없이 갑니다)", match.group(1), e)
    return ""


def fetch_epic_free():
    """지금 무료 프로모션이 진행 중인 게임만 돌려준다(예정 게임은 수집하지 않는다)."""
    try:
        data = _get(_EPIC_GQL_URL, params={"locale": "en", "country": "US", "allowCountries": "US"}).json()
    except Exception as e:
        log.warning("Epic fetch failed: %s", e)
        raise FetchError("Epic fetch failed") from e
    elements = _require_list(_epic_elements(data), "Epic elements")
    results = []
    seen_titles = set()
    for el in elements:
        title = (el.get("title") or "").strip()
        if not title or _DEMO_TITLE_RE.search(title):
            continue
        promo = el.get("promotions") or {}
        offers = [o for g in (promo.get("promotionalOffers") or []) for o in (g.get("promotionalOffers") or [])]
        price_info = (el.get("price") or {}).get("totalPrice") or {}
        decimals = (price_info.get("currencyInfo") or {}).get("decimals", 2)
        original = (price_info.get("originalPrice") or 0) / 10 ** decimals
        free_end = None
        is_free_now = False
        for o in offers:
            ds = o.get("discountSetting", {})
            if ds.get("discountType") == "PERCENTAGE" and ds.get("discountPercentage", 100) == 0:
                is_free_now = True
                free_end = parse_iso(o.get("endDate"))
                break
        if not is_free_now:
            continue
        title_key = title.lower()
        if title_key in seen_titles:
            continue
        seen_titles.add(title_key)
        image_url = ""
        for img in el.get("keyImages") or []:
            if img.get("type") in ("DieselStoreFrontWide", "OfferImageWide", "Thumbnail"):
                image_url = img.get("url", "")
                break
        genres = [t.get("name", "") for t in (el.get("tags") or []) if t.get("groupName") == "genre"]
        results.append({
            "external_id": el.get("id") or el.get("urlSlug") or title,
            "platform": "epic",
            "title": title,
            "image_url": image_url,
            "description": "",
            "store_url": _epic_store_url(el),
            "original_price": original,
            "current_price": 0.0,
            "discount_pct": 100,
            "is_free_period": True,
            "free_end": free_end,
            "genres": genres,
            "rating": 0.0,
            "rating_count": 0,
        })
    for game in results:
        game["description"] = _fetch_epic_intro(game["store_url"])
    kr_catalog = _fetch_epic_kr_catalog()
    for game in results:
        if kr_catalog is None:
            # 한국 목록을 받지 못했으면 모르는 것이다. KO를 붙이지 않고, 알림에서도 빼지 않는다.
            continue
        else:
            kr_ids, kr_titles = kr_catalog
            game["kr_available"] = (
                str(game.get("external_id") or "") in kr_ids
                or str(game.get("title") or "").strip().lower() in kr_titles
            )
        log.info("Epic KR availability title=%s available=%s", game.get("title"), game["kr_available"])
    return results


_GOG_CATALOG_URL = "https://catalog.gog.com/v1/catalog"


def _gog_search_ids(title, country):
    """제목으로 GOG 카탈로그를 검색해 그 나라에서 보이는 상품 id 집합을 돌려준다. 응답 모양이 다르면 예외."""
    data = _get(_GOG_CATALOG_URL, params={
        "limit": 48, "query": f"like:{title}", "productType": "in:game",
        "countryCode": country, "locale": "en-US",
    }).json()
    products = _require_list(data.get("products") if isinstance(data, dict) else None, "GOG search products")
    return {str(p.get("id")) for p in products if isinstance(p, dict)}


def _gog_kr_available(product_id, title):
    """한국에서 받을 수 있는지. 미국 검색에는 나오는데 한국 검색에는 없을 때만 False다.
    미국 검색에서도 못 찾는 게임은 검색 자체를 믿을 수 없어 None(판단 불가)이다. 조회 실패도 None이다."""
    try:
        if str(product_id) not in _gog_search_ids(title, "US"):
            return None
        return str(product_id) in _gog_search_ids(title, "KR")
    except Exception as e:
        log.warning("GOG KR availability unknown for %s: %s", title, e)
        return None


def _gog_free_products(country):
    data = _get(_GOG_CATALOG_URL, params={
        "limit": 48,
        "filters": "priceRange:free,0-0",
        "order": "desc:score",
        "productType": "in:game",
        "countryCode": country,
        "locale": "en-US",
    }).json()
    return _require_list(data.get("products") if isinstance(data, dict) else None, "GOG products")


def _mark_gog_kr(games):
    """한국 기준 무료 목록을 한 번만 받아, 거기 있는 게임은 받을 수 있다고 표시한다.
    목록에 없는 게임만 제목 검색으로 확인한다(없는 게임은 전체 카탈로그의 1% 안팎이라 요청이 거의 늘지 않는다).
    한국 목록을 받지 못하면 모르는 것으로 두고 추가 검색도 하지 않는다."""
    try:
        kr_ids = {str(p.get("id")) for p in _gog_free_products("KR") if isinstance(p, dict)}
    except Exception as e:
        log.warning("GOG KR free list unavailable(한국 판매 여부 확인 생략): %s", e)
        return
    for game in games:
        product_id = game.get("_product_id")
        if not product_id:
            continue
        if product_id in kr_ids:
            game["kr_available"] = True
            continue
        kr = _gog_kr_available(product_id, game.get("title") or "")
        if kr is not None:
            game["kr_available"] = kr


def fetch_gog_free():
    try:
        products = _gog_free_products("US")
    except FetchError:
        raise
    except Exception as e:
        log.warning("GOG fetch failed: %s", e)
        raise FetchError("GOG fetch failed") from e
    results = []
    for p in products:
        title = (p.get("title") or "").strip()
        if not title or _DEMO_TITLE_RE.search(title):
            continue
        if (p.get("productType") or "").lower() == "demo":
            continue
        price_info = p.get("price") or {}
        final_money = price_info.get("finalMoney") or {}
        base_money = price_info.get("baseMoney") or {}
        curr = _as_float(final_money.get("amount"))
        orig = _as_float(base_money.get("amount"))
        if curr > 0.0:
            continue
        slug = p.get("slug", "")
        game = {
            "external_id": f"gog_{p.get('id', slug)}",
            "platform": "gog",
            "title": title,
            "image_url": p.get("coverHorizontal") or p.get("coverVertical") or "",
            "store_url": p.get("storeLink") or (f"https://www.gog.com/en/game/{slug}" if slug else "https://www.gog.com"),
            "original_price": orig,
            "current_price": 0.0,
            "discount_pct": 100 if orig > 0 else 0,
            "is_free_period": True,
                "free_end": None,
            "genres": [g.get("name", "") for g in (p.get("genres") or [])],
            "rating": float(p.get("reviewsRating") or 0),
            "rating_count": int(p.get("reviewsCount") or 0),
        }
        results.append(game)
        game["_product_id"] = str(p.get("id") or "")
    _mark_gog_kr(results)
    for game in results:
        game.pop("_product_id", None)
    return results


_INDIEGALA_FREE_URL = "https://freebies.indiegala.com/"


def fetch_indiegala_free():
    try:
        from bs4 import BeautifulSoup
        soup = BeautifulSoup(_get(_INDIEGALA_FREE_URL, html=True).text, "html.parser")
    except Exception as e:
        log.warning("IndieGala freebies fetch failed: %s", e)
        raise FetchError("IndieGala freebies fetch failed") from e
    cards = soup.find_all("div", class_="products-col-inner")
    results = []
    cards_read = 0
    parse_failed = False
    for col in cards:
        try:
            img = col.find("img")
            if not img:
                continue
            image_url = img.get("data-img-src") or img.get("src") or ""
            title_div = col.find("div", class_="product-title")
            if title_div:
                title = title_div.get_text(strip=True)
            else:
                title = re.sub(r"\s+product image\s*$", "", img.get("alt", ""), flags=re.IGNORECASE).strip()
            if not title:
                continue
            cards_read += 1
            if _DEMO_TITLE_RE.search(title):
                log.debug("IndieGala: skipping demo/prologue: %s", title)
                continue
            link_tag = col.find("a", class_="fit-click")
            if link_tag and link_tag.get("href"):
                href = link_tag["href"]
                store_url = href if href.startswith("http") else "https://freebies.indiegala.com" + href
            else:
                store_url = _INDIEGALA_FREE_URL
            img_id = re.search(r"/([a-f0-9]{8}-[a-f0-9\\-]{4,})/", image_url)
            external_id = f"ig_free_{img_id.group(1)}" if img_id else f"ig_free_{re.sub(r'[^a-z0-9]+', '_', title.lower()).strip('_')}"
            results.append({
                "external_id": external_id,
                "platform": "indiegala",
                "title": title,
                "image_url": image_url,
                "store_url": store_url,
                "original_price": 0.0,
                "current_price": 0.0,
                "discount_pct": 100,
                "is_free_period": True,
                        "free_end": None,
                "genres": [],
                "rating": 0.0,
                "rating_count": 0,
            })
        except Exception as e:
            log.warning("IndieGala freebies card skipped: %s", e)
            parse_failed = True
    if not cards_read:
        # freebies 페이지는 늘 게임을 걸어 두므로, 읽은 카드가 하나도 없으면 차단·개편된 페이지로 본다.
        # 체험판만 걸려 있는 경우는 읽은 카드가 있으므로 실패로 보지 않는다.
        log.warning("IndieGala freebies: unrecognized page (cards=%d)", len(cards))
        raise FetchError("IndieGala freebies: unrecognized page")
    return FetchResult(results, complete=not parse_failed)


def _enrich_metacritic(items):
    for item in items or []:
        if int(item.get("metacritic_score") or 0) > 0:
            continue
        score, url = _cheapshark_metacritic_lookup(item.get("title") or "")
        item["metacritic_score"] = score
        item["metacritic_url"] = url
    return items


# 화면의 출처 설정 이름 → 그 출처를 수집하는 함수들. IndieGala는 두 수집원을 함께 쓴다.
_SOURCE_FETCHERS = {
    "epic": {"epic": "fetch_epic_free"},
    "steam": {"steam": "fetch_steam_free"},
    "cheapshark": {"cheapshark": "fetch_cheapshark_deals"},
    "gog": {"gog": "fetch_gog_free"},
    "indiegala": {"indiegala": "fetch_indiegala_deals", "indiegala_free": "fetch_indiegala_free"},
}


# 한국 판매 여부를 확인한 마지막 결과 {(플랫폼, external_id): (판매 여부, 확인한 시각)}.
# 한 번 확인한 게임은 이후 조회가 실패해도 이 값을 쓴다. 제외하던 게임의 알림이 조회 실패 한 번으로 나가지 않게 한다.
_KR_LAST_KNOWN = {}
_KR_LAST_KNOWN_SECONDS = 7 * 24 * 3600


def _remember_kr(key, value):
    now = time.time()
    if value is not None:
        _KR_LAST_KNOWN[key] = (value, now)
        return value
    known = _KR_LAST_KNOWN.get(key)
    return known[0] if known and now - known[1] < _KR_LAST_KNOWN_SECONDS else None


def kr_available(game):
    """한국에서 받을 수 있는지: True, 없는 게임이면 False, 판단할 수 없으면 None.

    수집 때 확인해 둔 값이 있으면 그대로 쓰고, 없으면(수집 때 조회가 실패한 경우) Steam과 GOG는
    알림 직전에 한 번 더 조회한다. 어느 경로의 값이든 마지막 확인값으로 기억해,
    조회가 실패해도 이미 받을 수 없다고 확인한 게임의 알림이 나가지 않게 한다.
    """
    platform = str(game.get("platform") or "")
    external_id = str(game.get("external_id") or "")
    key = (platform, external_id)
    if game.get("kr_available") is not None:
        return _remember_kr(key, bool(game["kr_available"]))
    prefix, _, raw_id = external_id.partition("_")
    if platform == "steam" and prefix == "steam" and raw_id.isdigit():
        return _remember_kr(key, _steam_kr_available(int(raw_id)))
    if platform == "gog" and prefix == "gog" and raw_id:
        return _remember_kr(key, _gog_kr_available(raw_id, game.get("title") or ""))
    return _remember_kr(key, None)


def _copy_epic_kr_to_cheapshark(data):
    """CheapShark의 Epic 상점 항목은 같은 제목의 Epic 수집 결과가 있으면 한국 판매 여부(True/False)를 똑같이 표시한다.
    Epic 수집이 꺼졌거나 실패했거나 제목이 같지 않으면 아무것도 하지 않는다(KO를 붙이지도, 알림에서 빼지도 않는다)."""
    verdict = {}
    for g in data.get("epic") or []:
        if g.get("kr_available") is not None and title_key(g):
            # 같은 제목이 둘이면 받을 수 없다는 쪽을 따른다(오탐으로 KO를 붙이지 않는다).
            verdict[title_key(g)] = g["kr_available"] and verdict.get(title_key(g), True)
    for game in data.get("cheapshark") or []:
        if is_cheapshark_epic_store(game) and title_key(game) in verdict:
            game["kr_available"] = verdict[title_key(game)]


def _copy_epic_image_to_cheapshark(data):
    """CheapShark의 Epic 상점 항목은 같은 제목의 Epic 수집 결과가 있으면 Epic의 가로 이미지를 똑같이 쓴다.
    CheapShark가 주는 Epic 이미지는 세로형이거나 Steam 이미지라 같은 게임인데 목록과 알림에서 다르게 보인다.
    Epic 수집이 꺼졌거나 실패했거나 제목이 같지 않거나 Epic 이미지가 비어 있으면 원래 이미지를 그대로 둔다."""
    images = {}
    for g in data.get("epic") or []:
        if g.get("image_url") and title_key(g):
            images.setdefault(title_key(g), g["image_url"])
    for game in data.get("cheapshark") or []:
        if is_cheapshark_epic_store(game) and title_key(game) in images:
            game["image_url"] = images[title_key(game)]


def fetch_all(enabled_sources=None):
    """켜 둔 출처만 수집한다(None이면 전부). 실패한 수집원은 값이 None이다(결과 없음인 []과 구분)."""
    sources = _SOURCE_FETCHERS if enabled_sources is None else enabled_sources
    data = {}
    for name in _SOURCE_FETCHERS:
        if name not in sources:
            continue
        for source, fetcher_name in _SOURCE_FETCHERS[name].items():
            try:
                data[source] = _enrich_metacritic(globals()[fetcher_name]())
            except Exception as e:
                log.warning("FreeGame source=%s fetch failed: %s", source, e)
                data[source] = None
    _copy_epic_kr_to_cheapshark(data)
    _copy_epic_image_to_cheapshark(data)
    return data
