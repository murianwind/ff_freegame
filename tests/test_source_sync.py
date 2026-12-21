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
    return sorted(r.external_id for r in source_sync.rows_to_delete(rows, incoming, **kwargs))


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

    def test_남겨_둔_행은_오래_갱신되지_않아도_지우지_않는다(self):
        # Given: 소스 전체 실패로 4일 동안 갱신되지 않은 행
        rows = [row("steam_1", hours_ago=24 * 4), row("ig_1", hours_ago=24 * 4)]
        # When/Then: 복구 뒤 첫 수집에서 상세 조회가 실패했거나 일부만 읽었어도 남긴다
        self.assertEqual(deleted_ids(rows[:1], set(), keep_ids={"steam_1"}), [])
        self.assertEqual(deleted_ids(rows[1:], set(), delete_missing=False), [])

    def test_소스가_다시_다_읽히면_결과에_없는_행은_정리된다(self):
        rows = [row("ended", hours_ago=24 * 4), row("still_free", hours_ago=24 * 4)]
        self.assertEqual(deleted_ids(rows, {"still_free"}), ["ended"])

    def test_표시_기간이_지난_행은_일부만_읽은_결과여도_지운다(self):
        # Given: 처음 본 지 14일이 지난 IndieGala 행과 아직 기간 안의 행
        rows = [row("ig_old"), row("ig_recent")]
        # When/Then
        self.assertEqual(deleted_ids(rows, set(), delete_missing=False, expired_ids={"ig_old"}), ["ig_old"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
