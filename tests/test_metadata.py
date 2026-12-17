"""플러그인 메타데이터(info.yaml, README.md) 검증. 외부 의존성 없이 실행된다."""
import os
import re
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OWN_REPO = "murianwind/ff_freegame"


def _read_bytes(name):
    with open(os.path.join(ROOT, name), "rb") as f:
        return f.read()


def _info_value(key):
    text = _read_bytes("info.yaml").decode("utf-8")
    match = re.search(r'^%s:\s*"([^"]*)"' % re.escape(key), text, re.MULTILINE)
    return match.group(1) if match else None


class 플러그인_메타데이터(unittest.TestCase):
    def test_홈페이지와_더보기_주소는_내_저장소를_가리킨다(self):
        for key in ("home", "more"):
            with self.subTest(key=key):
                self.assertIn(OWN_REPO, _info_value(key) or "")

    def test_README는_깨진_바이트_없이_UTF8로_읽힌다(self):
        data = _read_bytes("README.md")
        self.assertNotIn(b"\x00", data)
        data.decode("utf-8")


if __name__ == "__main__":
    unittest.main(verbosity=2)
