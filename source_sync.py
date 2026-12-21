# -*- coding: utf-8 -*-
"""소스별 저장 행을 수집 결과에 맞출 때, 어떤 기존 행을 지울지 정한다."""


def rows_to_delete(rows, incoming_ids, keep_ids=(), delete_missing=True, expired_ids=()):
    """지울 기존 행 목록.

    - 이번 결과(incoming_ids)에 있는 행은 지우지 않는다.
    - 표시 기간이 지난 행(expired_ids)은 일부만 읽은 결과여도 지운다.
    - 다 읽은 결과(delete_missing=True)면 결과에 없는 행을 지운다. keep_ids는 남긴다.
    - 일부만 읽은 결과(delete_missing=False)면 아무것도 지우지 않는다.

    남겨 둔 행에 만료를 두지 않는다. 장애가 이어지는 동안은 끝난 게임이 남을 수 있지만,
    소스가 다시 다 읽히면 그때 정리된다. 만료로 지우면 알림 상태(notified)와
    IndieGala 표시 기록이 어긋나 복구 뒤 게임이 빠지거나 다시 알림이 나간다.
    """
    keep_ids = {str(external_id) for external_id in keep_ids if external_id}
    expired_ids = {str(external_id) for external_id in expired_ids if external_id}
    doomed = []
    for row in rows:
        external_id = str(row.external_id or "")
        if external_id in incoming_ids:
            continue
        if external_id in expired_ids or (delete_missing and external_id not in keep_ids):
            doomed.append(row)
    return doomed
