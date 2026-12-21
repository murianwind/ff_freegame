# -*- coding: utf-8 -*-
"""소스별 저장 행을 수집 결과에 맞출 때, 어떤 기존 행을 지울지 정한다."""
from datetime import datetime, timedelta

# 상태를 확인하지 못했거나 일부만 읽어서 남겨 둔 행도, 이 기간 넘게 갱신되지 않으면 지운다.
# 장애가 길게 이어질 때 끝난 무료 게임이 목록에 계속 남지 않게 하기 위해서다.
STALE_AFTER = timedelta(days=3)


def rows_to_delete(rows, incoming_ids, keep_ids=(), delete_missing=True, now=None):
    """지울 기존 행 목록.

    - 이번 결과(incoming_ids)에 있는 행은 지우지 않는다.
    - 다 읽은 결과(delete_missing=True)면 결과에 없는 행을 지운다. keep_ids는 남긴다.
    - 남겨 둔 행이라도 STALE_AFTER 넘게 갱신되지 않았으면 지운다.
    """
    stale_before = (now or datetime.now()) - STALE_AFTER
    keep_ids = {str(external_id) for external_id in keep_ids if external_id}
    doomed = []
    for row in rows:
        external_id = str(row.external_id or "")
        if external_id in incoming_ids:
            continue
        if delete_missing and external_id not in keep_ids:
            doomed.append(row)
        elif row.updated_time is None or row.updated_time < stale_before:
            doomed.append(row)
    return doomed
