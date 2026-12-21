"""테스트 공용: FlaskFarm 의존성을 가짜 모듈로 바꿔 logic 모듈을 불러온다."""
import importlib
import os
import sys
import types

PLUGIN_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class RecordingLogger:
    """호출된 로그를 (레벨, 완성된 메시지) 목록으로 남긴다."""

    def __init__(self):
        self.records = []

    def _log(self, level):
        def _inner(msg, *args, **kwargs):
            self.records.append((level, msg % args if args else str(msg)))
        return _inner

    def __getattr__(self, level):
        return self._log(level)

    def text(self):
        return "\n".join(message for _, message in self.records)


def load_logic():
    for name in list(sys.modules):
        if name == "ffpkg" or name.startswith("ffpkg."):
            del sys.modules[name]
    pkg = types.ModuleType("ffpkg")
    pkg.__path__ = [PLUGIN_DIR]
    sys.modules["ffpkg"] = pkg

    P = types.SimpleNamespace(logger=RecordingLogger(), package_name="ff_freegame")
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


def load_scraper():
    """requests를 가짜 모듈로 바꿔 scraper 모듈만 불러온다(네트워크 없음)."""
    for name in list(sys.modules):
        if name == "ffscr" or name.startswith("ffscr."):
            del sys.modules[name]
    pkg = types.ModuleType("ffscr")
    pkg.__path__ = [PLUGIN_DIR]
    sys.modules["ffscr"] = pkg
    sys.modules["requests"] = types.ModuleType("requests")
    return importlib.import_module("ffscr.scraper")
