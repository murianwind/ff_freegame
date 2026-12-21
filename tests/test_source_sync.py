"""BDD 스타일 검증: 소스 행을 맞출 때 어떤 기존 행을 지우는지(실제 삭제 조건)."""
import importlib
import types
import unittest
from datetime import datetime, timedelta

from _stubs import load_scraper

load_scraper()  # ffscr 패키지 경로를 등록한다
source_sync = importlib.import_module("ffscr.source_sync")

NOW = datetime(2026, 12, 22, 12, 0)


def row(external_id, hours_ago=1, notified=True):
    return types.SimpleNamespace(external_id=external_id, updated_time=NOW - timedelta(hours=hours_ago),
                                 notified=notified)


def deleted_ids(rows, incoming, **kwargs):
    return sorted(r.external_id for r in source_sync.rows_to_delete(rows, incoming, now=NOW, **kwargs))


class 기존_행_삭제_조건(unittest.TestCase):
    def test_다_읽은_결과면_목록에_없는_행만_지운다(self):
        self.assertEqual(deleted_ids([row("a"), row("b")], {"a"}), ["b"])

    def test_상태를_확인하지_못한_행은_지우지_않는다(self):
        # Given: steam_1, steam_2 행이 있고 이번 결과는 비었지만 steam_1은 상세 조회가 실패했다
        rows = [row("steam_1"), row("steam_2")]
        # Then: steam_2만 지우고 steam_1(알림 상태 포함)은 그대로 둔다
        self.assertEqual(deleted_ids(rows, set(), keep_ids={"steam_1"}), ["steam_2"])
        self.assertTrue(rows[0].notified)

    def test_일부만_읽은_결과면_목록에_없는_행도_지우지_않는다(self):
        self.assertEqual(deleted_ids([row("a"), row("b")], {"new"}, delete_missing=False), [])

    def test_보존이_오래_이어진_행은_지운다(self):
        # Given: 3일 넘게 갱신되지 않은 행(장애가 길게 이어짐)
        rows = [row("old", hours_ago=24 * 3 + 1), row("recent", hours_ago=24 * 3 - 1)]
        # Then: 일부만 읽은 결과여도, 상태를 확인 못 한 행이어도 오래된 것은 지운다
        self.assertEqual(deleted_ids(rows, set(), delete_missing=False), ["old"])
        self.assertEqual(deleted_ids(rows, set(), keep_ids={"old", "recent"}), ["old"])

    def test_이번에_받은_행은_오래됐어도_지우지_않는다(self):
        self.assertEqual(deleted_ids([row("a", hours_ago=24 * 30)], {"a"}, delete_missing=False), [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
