# -*- coding: utf-8 -*-
"""
Game deal scrapers:
  - Epic Games Store
  - CheapShark
  - GOG
  - IndieGala
  - STOVE
"""
import json
import logging
import math
import re
import threading

import requests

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
        "image_url": d.get("thumb", ""),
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
            results.append(_cs_deal(d))
    return results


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


def _steam_appdetails(appid: int):
    """상세 정보. Steam이 success=false로 답하면 None, 요청이 실패하면 예외를 그대로 올린다."""
    data = _get(_STEAM_APPDETAILS_URL, params={"appids": appid, "cc": "us", "l": "en"}).json()
    if str(appid) not in data:
        raise ValueError(f"Steam appdetails has no entry for {appid}")
    app_data = data[str(appid)]
    if not app_data.get("success"):
        return None
    return app_data.get("data")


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
        return game if game and game.get("is_free_period") else None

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
    전부 "이용 가능"으로 간주한다(오탐 제외 방지).
    """
    try:
        data = _get(_EPIC_GQL_URL, params={"locale": "en", "country": "KR", "allowCountries": "KR"}).json()
    except Exception as e:
        log.warning("Epic KR catalog fetch failed(전체 '이용가능' 처리): %s", e)
        return None
    elements = _epic_elements(data)
    if elements is None:
        log.warning("Epic KR catalog: unrecognized response(전체 '이용가능' 처리)")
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
    kr_catalog = _fetch_epic_kr_catalog()
    for game in results:
        if kr_catalog is None:
            game["kr_available"] = True
        else:
            kr_ids, kr_titles = kr_catalog
            game["kr_available"] = (
                str(game.get("external_id") or "") in kr_ids
                or str(game.get("title") or "").strip().lower() in kr_titles
            )
        log.info("Epic KR availability title=%s available=%s", game.get("title"), game["kr_available"])
    return results


_GOG_CATALOG_URL = "https://catalog.gog.com/v1/catalog"


def fetch_gog_free():
    try:
        data = _get(_GOG_CATALOG_URL, params={
            "limit": 48,
            "filters": "priceRange:free,0-0",
            "order": "desc:score",
            "productType": "in:game",
            "countryCode": "US",
            "locale": "en-US",
        }).json()
    except Exception as e:
        log.warning("GOG fetch failed: %s", e)
        raise FetchError("GOG fetch failed") from e
    products = _require_list(data.get("products") if isinstance(data, dict) else None, "GOG products")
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
        results.append({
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
        })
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
    if not results:
        # freebies 페이지는 늘 게임을 걸어 두므로, 읽은 카드가 하나도 없으면 차단·개편된 페이지로 본다.
        log.warning("IndieGala freebies: unrecognized page (cards=%d)", len(cards))
        raise FetchError("IndieGala freebies: unrecognized page")
    return FetchResult(results, complete=not parse_failed)


_STOVE_BASE = "https://store.onstove.com"
_STOVE_PAGE_URLS = [
    "https://store.onstove.com/ko/store/Discount_Mall",
    "https://store.onstove.com/ko/store/stoveindie",
    "https://store.onstove.com/ko/games?priceFilter=FREE",
]
_STOVE_HTML_HEADERS = dict(_HTML_HEADERS, Referer="https://store.onstove.com/")
_STOVE_DETAIL_PRICE_RE = re.compile(
    r"-100%\s+[^0-9]{0,5}([0-9][0-9,]*(?:\.[0-9]+)?)\s+[^0-9]{0,5}(0(?:\.0+)?)\b"
)
_STOVE_PRICE_RE = re.compile(r"(?:USD|KRW|[₩$])\s*([0-9][0-9,]*(?:\.[0-9]+)?)")
_STOVE_ID_KEYS = ["productNo", "productId", "product_id", "product_no", "game_no"]
_STOVE_TITLE_KEYS = ["productName", "name", "title", "product_name"]
_STOVE_SALE_PRICE_KEYS = ["salePrice", "discountPrice", "currentPrice", "finalPrice", "price", "sellingPrice", "sale_price"]
_STOVE_ORIGIN_PRICE_KEYS = ["originPrice", "originalPrice", "listPrice", "basePrice", "priceBeforeDiscount", "normalPrice", "origin_price"]
_STOVE_IMAGE_KEYS = ["imageUrl", "image_url", "thumbnailUrl", "thumbnail_image_url", "verticalImageUrl", "horizontalImageUrl", "coverImageUrl", "title_image_square", "title_image_rectangle"]
_STOVE_URL_KEYS = ["storeUrl", "store_url", "productUrl", "product_url", "url"]


def _parse_price_text(value):
    """가격 표기("₩1,000", "3.5", 0)에서 숫자만 읽는다. 읽지 못하면 0.0."""
    if value is None:
        return 0.0
    if isinstance(value, (int, float)):
        return float(value)
    return _as_float(re.sub(r"[^0-9.]+", "", str(value)))


def _stove_abs_url(url):
    if not url:
        return ""
    if url.startswith("http://") or url.startswith("https://"):
        return url
    if url.startswith("//"):
        return "https:" + url
    return _STOVE_BASE + url


def _stove_price_values(text):
    return [_as_float(match.group(1).replace(",", "")) for match in _STOVE_PRICE_RE.finditer(text)]


def _iter_dicts(node):
    if isinstance(node, dict):
        yield node
        for value in node.values():
            yield from _iter_dicts(value)
    elif isinstance(node, list):
        for value in node:
            yield from _iter_dicts(value)


def _pick(dct, keys):
    for key in keys:
        value = dct.get(key)
        if value not in (None, "", [], {}):
            return value
    return None


def _stove_game(game_id, title, image_url, store_url, original_price, discount_pct):
    return {
        "external_id": "stove_" + game_id,
        "platform": "stove",
        "title": title,
        "image_url": _stove_abs_url(str(image_url).strip()),
        "store_url": store_url,
        "original_price": original_price,
        "current_price": 0.0,
        "discount_pct": discount_pct,
        "is_free_period": True,
        "free_end": None,
        "genres": [],
        "rating": 0.0,
        "rating_count": 0,
    }


def _stove_build_game(data):
    """내장 JSON의 상품 데이터 하나를 무료 게임 항목으로 바꾼다. 무료가 아니거나 정보가 모자라면 None."""
    if isinstance(data.get("product"), dict):
        data = data["product"]
    game_id = _pick(data, _STOVE_ID_KEYS)
    if game_id in (None, ""):
        return None
    game_id = str(game_id).strip()
    title = _pick(data, _STOVE_TITLE_KEYS)
    if not title:
        return None
    title = " ".join(str(title).split())
    if _DEMO_TITLE_RE.search(title):
        return None

    amount = data.get("amount") if isinstance(data.get("amount"), dict) else {}
    current_price = _parse_price_text(_pick(data, _STOVE_SALE_PRICE_KEYS) or amount.get("sales_price"))
    original_price = _parse_price_text(_pick(data, _STOVE_ORIGIN_PRICE_KEYS) or amount.get("original_price"))
    if original_price <= 0.0 or current_price != 0.0:
        return None

    url = _pick(data, _STOVE_URL_KEYS)
    store_url = _stove_abs_url(str(url).strip()) if url else f"{_STOVE_BASE}/ko/games/{game_id}"
    return _stove_game(
        game_id, title, _pick(data, _STOVE_IMAGE_KEYS) or "", store_url,
        original_price, int(_parse_price_text(amount.get("discount_rate")) or 100),
    )


def _stove_parse_detail_free_promo(text):
    """상세 페이지 글자에서 "-100% 원가 0" 표기를 찾는다. 없으면 None."""
    match = _STOVE_DETAIL_PRICE_RE.search(text)
    if not match:
        return None
    original_price = _parse_price_text(match.group(1))
    current_price = _parse_price_text(match.group(2))
    if original_price <= 0.0 or current_price != 0.0:
        return None
    return {"original_price": original_price, "current_price": current_price, "discount_pct": 100}


def _resolve_nuxt_refs(data, value, stack=None):
    if stack is None:
        stack = set()
    if isinstance(value, int) and not isinstance(value, bool):
        if value < 0 or value >= len(data) or value in stack:
            return None
        target = data[value]
        if isinstance(target, (dict, list)):
            stack.add(value)
            return _resolve_nuxt_refs(data, target, stack)
        return target
    if isinstance(value, dict):
        return {key: _resolve_nuxt_refs(data, item, set(stack)) for key, item in value.items()}
    if isinstance(value, list):
        return [_resolve_nuxt_refs(data, item, set(stack)) for item in value]
    return value


def _stove_extract_json(html):
    """페이지에 내장된 JSON(application/json 스크립트, __NUXT__, window.__STORE__)을 모두 꺼낸다."""
    payloads = []
    for match in re.finditer(r'<script[^>]+type=["\']application/json["\'][^>]*>(.*?)</script>', html, re.I | re.S):
        raw = match.group(1).strip()
        if not raw:
            continue
        try:
            payload = json.loads(raw)
            if 'id="__NUXT_DATA__"' in match.group(0) and isinstance(payload, list):
                # 참조가 깊거나 이상하게 꼬여 해석에 실패하면 이 payload만 건너뛴다.
                payload = [_resolve_nuxt_refs(payload, item) for item in payload if isinstance(item, dict)]
        except Exception:
            continue
        payloads.append(payload)
    for pattern in [r"__NUXT__\s*=\s*(\{.*?\})\s*</script>", r"window\.__STORE__\s*=\s*(\{.*?\})\s*;"]:
        for match in re.finditer(pattern, html, re.I | re.S):
            try:
                payloads.append(json.loads(match.group(1)))
            except Exception:
                pass
    return payloads


def _stove_payload_items(payload):
    """내장 JSON에서 상품 후보를 고른다. 가장 긴 목록이 있으면 그것을, 없으면 모든 dict를 본다."""
    if isinstance(payload, dict):
        candidate_lists = [value for value in payload.values() if isinstance(value, list)]
        if candidate_lists:
            return [item for item in max(candidate_lists, key=len) if isinstance(item, dict)]
    elif isinstance(payload, list):
        return [item for item in payload if isinstance(item, dict)]
    return _iter_dicts(payload)


_STOVE_DETAIL_FAILED = object()  # 상세 페이지를 읽지 못함(무료 아님과 구분)
_STOVE_GAME_LINK_RE = re.compile(r"/games/(\d+)")
# 링크에서 카드 블록까지 올라가 볼 단계 수. 다른 게임 링크가 섞인 목록은 깊이와 상관없이 거른다.
_STOVE_CARD_MAX_DEPTH = 8


def _stove_has_products(payloads, soup):
    """목록 페이지에 상품이 하나라도 보이는지. 없으면 마크업이 바뀌었거나 차단 페이지로 본다.

    무료 게임이 없는 것은 정상이므로 가격은 따지지 않고, 내장 JSON의 상품 데이터(번호와 이름)나
    게임 상세 링크가 있는지만 본다.
    """
    for payload in payloads:
        if any(_pick(item, _STOVE_ID_KEYS) and _pick(item, _STOVE_TITLE_KEYS) for item in _iter_dicts(payload)):
            return True
    return any(_STOVE_GAME_LINK_RE.search(str(a.get("href") or "")) for a in soup.find_all("a", href=True))


def _stove_linked_game_ids(block):
    """블록(자신 포함) 안의 상세 링크가 가리키는 게임 번호들."""
    anchors = [block] if getattr(block, "name", None) == "a" else []
    anchors += block.find_all("a", href=True)
    ids = set()
    for anchor in anchors:
        match = _STOVE_GAME_LINK_RE.search(str(anchor.get("href") or ""))
        if match:
            ids.add(match.group(1))
    return ids


class _StoveCollector:
    """STOVE 한 번의 수집 동안 세션, 상세 페이지 확인 결과, 이미 담은 게임을 들고 있는다.

    unchecked_ids: 상세 페이지를 읽지 못해 무료인지 확인하지 못한 게임(기존 행을 지우지 않는다).
    """

    def __init__(self, session, soup_factory):
        self.session = session
        self.soup = soup_factory
        self.detail_cache = {}
        self.seen = set()
        self.unchecked_ids = set()

    def get(self, url):
        resp = self.session.get(url, timeout=_TIMEOUT, allow_redirects=True, headers=_STOVE_HTML_HEADERS)
        resp.raise_for_status()
        return resp

    def verify_detail(self, store_url):
        if store_url not in self.detail_cache:
            try:
                html = self.get(store_url).text
            except Exception as e:
                log.warning("STOVE detail fetch failed: %s (%s)", store_url, e)
                self.detail_cache[store_url] = _STOVE_DETAIL_FAILED
            else:
                text = " ".join(self.soup(html).stripped_strings)
                self.detail_cache[store_url] = _stove_parse_detail_free_promo(text)
        return self.detail_cache[store_url]

    def _accept(self, game):
        """상세 페이지로 무료임을 확인했고 처음 보는 게임이면 확정 값을 반영해 돌려준다."""
        if game["external_id"] in self.seen:
            return None
        verified = self.verify_detail(game["store_url"])
        if verified is _STOVE_DETAIL_FAILED:
            self.unchecked_ids.add(game["external_id"])
            return None
        if not verified:
            return None
        game.update(verified)
        self.seen.add(game["external_id"])
        return game

    def from_payload(self, payload):
        games = []
        for item in _stove_payload_items(payload):
            game = _stove_build_game(item)
            if game and self._accept(game):
                games.append(game)
        return games

    def from_html_links(self, html):
        games = []
        for anchor in self.soup(html).find_all("a", href=True):
            game = self._game_from_anchor(anchor)
            if game and self._accept(game):
                games.append(game)
        return games

    @staticmethod
    def _free_block(anchor, game_id):
        """링크에서 위로 올라가며 "-100% 원가 0" 가격 표기를 담은 이 게임의 카드 블록을 찾는다.

        다른 게임의 상세 링크가 섞인 블록은 여러 카드를 담은 목록이라 쓰지 않는다.
        _STOVE_CARD_MAX_DEPTH 단계 안에서 못 찾으면 None.
        """
        block = anchor
        for _ in range(_STOVE_CARD_MAX_DEPTH):
            if _stove_linked_game_ids(block) - {game_id}:
                return None
            text = " ".join(block.stripped_strings)
            prices = _stove_price_values(text)
            if "-100%" in text and prices and prices[-1] == 0.0 and any(value > 0.0 for value in prices[:-1]):
                return block
            if block.parent is None:
                return None
            block = block.parent
        return None

    def _game_from_anchor(self, anchor):
        href = str(anchor.get("href") or "").strip()
        match = _STOVE_GAME_LINK_RE.search(href)
        if not match:
            return None
        game_id = match.group(1)
        if "stove_" + game_id in self.seen:
            return None
        block = self._free_block(anchor, game_id)
        if block is None:
            return None

        title = ""
        for tag in block.find_all(["h1", "h2", "h3", "h4", "strong"]):
            title = " ".join(tag.get_text(" ", strip=True).split())
            if title:
                break
        title = title or game_id
        if _DEMO_TITLE_RE.search(title):
            return None

        prices = _stove_price_values(" ".join(block.stripped_strings))
        if len(prices) < 2:
            return None
        original_price = next((value for value in prices[:-1] if value > 0.0), 0.0)
        if original_price <= 0.0 or prices[-1] != 0.0:
            return None

        image_node = block.find("img") or anchor.find("img")
        image_url = ""
        if image_node is not None:
            image_url = image_node.get("src") or image_node.get("data-src") or image_node.get("data-lazy-src") or ""
        return _stove_game(game_id, title, image_url, _stove_abs_url(href), original_price, 100)


def fetch_stove_free():
    try:
        from bs4 import BeautifulSoup
    except Exception as e:
        log.warning("BeautifulSoup not installed; STOVE skipped")
        raise FetchError("BeautifulSoup not installed") from e

    collector = _StoveCollector(requests.Session(), lambda html: BeautifulSoup(html, "html.parser"))
    try:
        collector.get(_STOVE_BASE + "/")
    except Exception as e:
        log.warning("STOVE session bootstrap failed: %s", e)

    read_any_page = False
    page_failed = False  # 읽지 못했거나 알아볼 수 없는 목록 페이지가 있으면 일부만 읽은 결과다

    games = []
    for page_url in _STOVE_PAGE_URLS:
        try:
            html = collector.get(page_url).text
        except Exception as e:
            log.warning("STOVE page fetch failed: %s (%s)", page_url, e)
            page_failed = True
            continue

        payloads = _stove_extract_json(html)
        if not _stove_has_products(payloads, collector.soup(html)):
            log.warning("STOVE page unrecognized (no products): %s", page_url)
            page_failed = True
            continue
        read_any_page = True

        # 세 목록 페이지를 모두 읽는다. 같은 게임은 collector.seen으로 한 번만 담는다.
        page_games = []
        for payload in payloads:
            page_games.extend(collector.from_payload(payload))
        if not page_games:
            page_games = collector.from_html_links(html)
        games.extend(page_games)

    if not read_any_page:
        raise FetchError("STOVE pages fetch failed")
    log.info("STOVE free: %d game(s) found, %d unchecked, complete=%s",
             len(games), len(collector.unchecked_ids), not page_failed)
    return FetchResult(games, keep_ids=collector.unchecked_ids, complete=not page_failed)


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
    "stove": {"stove": "fetch_stove_free"},
}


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
    return data
