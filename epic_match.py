"""Epic 수집 결과와 CheapShark의 Epic 상점 항목이 같은 게임인지 판단하는 규칙. 수집과 알림이 같은 규칙을 쓴다."""

# CheapShark의 Epic Games Store 상점 번호.
CS_EPIC_STORE_ID = "25"


def title_key(game):
    """제목 비교용 값. 대소문자, 공백, ™ ® 같은 기호와 구두점 차이를 없앤다. 제목이 없으면 빈 문자열."""
    return "".join(ch for ch in str(game.get("title") or "").casefold() if ch.isalnum())


def is_cheapshark_epic_store(game):
    return game.get("platform") in (None, "cheapshark") and \
        str(game.get("external_id") or "").rsplit("_", 1)[-1] == CS_EPIC_STORE_ID
