# -*- coding: utf-8 -*-
"""시간 변환 유틸. 플러그인 전체가 같은 규칙으로 시각을 읽고 저장하도록 한곳에 둔다."""
from datetime import datetime, timezone


def parse_iso(value):
    """ISO 8601 문자열(끝의 Z 포함)이나 datetime을 datetime으로 바꾼다. tz 정보는 그대로 둔다. 실패하면 None."""
    if not value:
        return None
    if isinstance(value, datetime):
        return value
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None


def parse_local(value):
    """datetime.now()와 비교할 값으로 읽는다. tz 정보는 떼고 시각 값은 그대로 둔다."""
    parsed = parse_iso(value)
    return parsed.replace(tzinfo=None) if parsed else None


def format_utc_iso(value):
    """저장용 형식 "YYYY-MM-DDTHH:MM:SSZ"(UTC)로 바꾼다. tz가 없는 값은 UTC로 본다. 없으면 빈 문자열."""
    parsed = parse_iso(value)
    if parsed is None:
        return ""
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
