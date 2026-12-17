"""BDD 스타일 검증: 예정(미공개) 무료 게임 알림 / 공개 전환 시 재알림."""
import importlib
import os
import sys
import types
import unittest

# 실행: python -m unittest discover -s tests  (저장소 루트에서)
PLUGIN_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _load_logic():
    for name in list(sys.modules):
        if name == "ffpkg" or name.startswith("ffpkg."):
            del sys.modules[name]
    pkg = types.ModuleType("ffpkg")
    pkg.__path__ = [PLUGIN_DIR]
    sys.modules["ffpkg"] = pkg

    class _Logger:
        def __getattr__(self, _):
            return lambda *a, **k: None

    P = types.SimpleNamespace(logger=_Logger(), package_name="ff_freegame")
    stub_setup = types.ModuleType("ffpkg.setup"); stub_setup.P = P
    stub_model = types.ModuleType("ffpkg.model")
    stub_model.ModelFetchLog = stub_model.ModelFreeGameItem = stub_model.ModelSetting = object
    stub_scraper = types.ModuleType("ffpkg.scraper")
    stub_plugin = types.ModuleType("plugin"); stub_plugin.PluginModuleBase = object
    stub_framework = types.ModuleType("framework"); stub_framework.F = object
    stub_requests = types.ModuleType("requests")
    stub_flask = types.ModuleType("flask")
    stub_flask.jsonify = stub_flask.render_template = lambda *a, **k: None
    for n, m in {"ffpkg.setup": stub_setup, "ffpkg.model": stub_model, "ffpkg.scraper": stub_scraper,
                 "plugin": stub_plugin, "framework": stub_framework, "flask": stub_flask,
                 "requests": stub_requests}.items():
        sys.modules[n] = m
    return importlib.import_module("ffpkg.logic")


logic = _load_logic()


def epic(title, free_now, price=0.0, ext="e1"):
    return {"external_id": ext, "platform": "epic", "title": title,
            "is_free_period": free_now, "current_price": price}


class 예정_무료_게임_필터(unittest.TestCase):
    def test_가격_0인_예정_Epic_항목은_알림_대상이_아니다(self):
        # Given: Epic이 가격 0으로 내려주는 아직 열리지 않은 Mystery Game
        grouped = logic._split_source_payload({"epic": [epic("Mystery Game 3", free_now=False)]})
        # Then
        self.assertEqual(grouped["epic"], [])

    def test_지금_무료인_Epic_게임은_대상이다(self):
        grouped = logic._split_source_payload({"epic": [epic("Sandrock", free_now=True)]})
        self.assertEqual([g["title"] for g in grouped["epic"]], ["Sandrock"])

    def test_다른_스토어의_가격_0_항목은_기존처럼_대상이다(self):
        item = {"external_id": "s1", "platform": "steam", "title": "X", "is_free_period": False, "current_price": 0.0}
        grouped = logic._split_source_payload({"steam": [item]})
        self.assertEqual(len(grouped["steam"]), 1)


class 알림_대기_판정(unittest.TestCase):
    def pending(self, item, existing):
        return logic._is_pending_notification(item, existing)

    def test_처음_보는_게임은_대기(self):
        self.assertTrue(self.pending(epic("A", True), None))

    def test_이미_알림_나간_무료_게임은_대기_아님(self):
        self.assertFalse(self.pending(epic("A", True), (True, True)))

    def test_저장만_되고_알림_못_받은_게임은_대기(self):
        self.assertTrue(self.pending(epic("A", True), (False, True)))

    def test_예정_상태로_알림이_나간_게임이_무료로_열리면_다시_대기(self):
        # Given: 예정 상태(was_free=False)로 이미 알림이 나갔던 Mystery Game
        # When: 이제 무료 진행 중
        self.assertTrue(self.pending(epic("Mystery", True), (True, False)))

    def test_예정_상태로_알림이_나간_게임이_아직_예정이면_대기_아님(self):
        self.assertFalse(self.pending(epic("Mystery", False), (True, False)))


class 다른_스토어_재알림_제한(unittest.TestCase):
    def test_다른_스토어는_is_free_period가_바뀌어도_이미_알린_게임을_다시_알리지_않는다(self):
        # Given: 가격 0이라 is_free_period=False로 저장되어 이미 알림이 나간 Steam 게임
        item = {"external_id": "s1", "platform": "steam", "title": "X",
                "is_free_period": True, "current_price": 0.0}
        # When/Then: 이후 is_free_period=True로 들어와도 Epic 전용 재알림 규칙은 적용되지 않는다
        self.assertFalse(logic._is_pending_notification(item, (True, False)))


if __name__ == "__main__":
    unittest.main(verbosity=2)
