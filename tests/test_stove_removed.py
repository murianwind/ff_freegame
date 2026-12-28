"""BDD 스타일 검증: STOVE 출처 제거. 무료로 받을 수 있는 게임을 주는 페이지가 없어 수집 대상에서 뺐다."""
import ast
import contextlib
import os
import types
import unittest
from unittest import mock

from _stubs import load_logic, load_scraper

scraper = load_scraper()
logic = load_logic()

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _read(*parts):
    with open(os.path.join(ROOT, *parts), encoding="utf-8") as f:
        return f.read()


class 출처_목록에서_STOVE가_빠졌다(unittest.TestCase):
    def test_출처_이름_목록에_없다(self):
        self.assertNotIn("stove", logic.SOURCE_LABELS)

    def test_수집_함수_목록에_없다(self):
        self.assertNotIn("stove", scraper._SOURCE_FETCHERS)
        self.assertFalse(hasattr(scraper, "fetch_stove_free"))

    def test_설정_화면과_기본값에_STOVE_항목이_없다(self):
        self.assertNotIn("source_stove_enabled", _read("templates", "ff_freegame_main_setting.html"))
        self.assertNotIn("source_stove_enabled", logic.Logic.db_default)

    def test_목록_화면에_STOVE_표시가_없다(self):
        self.assertNotIn("stove", _read("templates", "ff_freegame_main_list.html").lower())


class _Query:
    def filter_by(self, **kwargs):
        return self

    def all(self):
        return []


class _Items:
    external_id = notified = is_free_period = None

    def __init__(self):
        self.replaced = {}

    def replace_source_items(self, source, items, **kwargs):
        self.replaced[source] = list(items)

    def ensure_schema(self):
        pass

    def delete_not_in_sources(self, sources):
        pass

    def mark_notified(self, items):
        pass


class _Settings:
    def __init__(self):
        self.values = {f"source_{s}_enabled": "True" for s in logic.SOURCE_LABELS}
        self.values["notify_enabled"] = "False"

    def get(self, key):
        return self.values.get(key, "")

    def set(self, key, value):
        self.values[key] = value


class _FetchLog:
    def __init__(self, *args):
        pass

    def save(self):
        pass


def _unused_imports(filename):
    tree = ast.parse(_read(filename))
    imported = []
    for node in tree.body:
        if isinstance(node, ast.Import):
            imported += [(a.asname or a.name).split(".")[0] for a in node.names]
        elif isinstance(node, ast.ImportFrom):
            imported += [a.asname or a.name for a in node.names]
    used = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)}
    return [name for name in imported if name not in used]


class 제거_뒤에_남는_코드가_없다(unittest.TestCase):
    def test_수집_코드와_로직에_쓰지_않는_import가_없다(self):
        for filename in ("scraper.py", "logic.py"):
            with self.subTest(filename=filename):
                self.assertEqual(_unused_imports(filename), [])


class 이전에_저장된_STOVE_행은_수집_때_지워진다(unittest.TestCase):
    def test_수집_한_번이면_STOVE_행이_비워진다(self):
        # Given: 예전에 STOVE 게임이 저장돼 있었고, 이번 수집 결과에는 STOVE가 없다
        results = {name: [] for name in logic.SOURCE_LABELS}
        items = _Items()
        fake_F = types.SimpleNamespace(
            app=types.SimpleNamespace(app_context=contextlib.nullcontext),
            db=types.SimpleNamespace(session=types.SimpleNamespace(query=lambda *a: _Query())),
        )
        with mock.patch.object(logic, "F", fake_F), \
                mock.patch.object(logic, "ModelFreeGameItem", items), \
                mock.patch.object(logic, "ModelSetting", _Settings()), \
                mock.patch.object(logic, "ModelFetchLog", _FetchLog), \
                mock.patch.object(logic, "_load_indiegala_seen", lambda: {}), \
                mock.patch.object(logic, "_save_indiegala_seen", lambda seen: None), \
                mock.patch.object(logic.scraper, "fetch_all", lambda *a: results, create=True):
            # When
            logic.Logic.scheduler_function(None)
        # Then: 더 이상 쓰지 않는 출처로 보고 남은 행을 지운다
        self.assertEqual(items.replaced.get("stove"), [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
