"""BDD 스타일 검증: dev 내용을 배포 브랜치(main)로 옮기는 스크립트(.github/scripts/publish_main.sh)."""
import os
import pathlib
import shutil
import subprocess
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPT = os.path.join(ROOT, ".github", "scripts", "publish_main.sh")
GIT_ENV = dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@example.com",
               GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@example.com")


def git(cwd, *args):
    return subprocess.run(["git", "-C", cwd, *args], check=True, capture_output=True, text=True,
                          env=GIT_ENV).stdout.strip()


def write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


@unittest.skipUnless(shutil.which("git") and shutil.which("bash") and shutil.which("tar"), "git, bash, tar 필요")
class main_반영(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.origin = os.path.join(self.tmp, "origin.git")
        subprocess.run(["git", "init", "-q", "--bare", self.origin], check=True)
        seed = os.path.join(self.tmp, "seed")
        subprocess.run(["git", "clone", "-q", self.origin, seed], check=True, capture_output=True)
        write(os.path.join(seed, "logic.py"), "v1\n")
        write(os.path.join(seed, ".github", "workflows", "test.yml"), "ci\n")
        write(os.path.join(seed, "tests", "test_a.py"), "t\n")
        write(os.path.join(seed, ".gitignore"), "*.db\n")
        write(os.path.join(seed, "seed.db"), "data\n")
        git(seed, "add", "-A", "-f")
        git(seed, "commit", "-qm", "v1")
        git(seed, "push", "-q", "origin", "HEAD:main", "HEAD:dev")
        self.seed = seed

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def clone(self, name, branch, *extra, url=None):
        path = os.path.join(self.tmp, name)
        subprocess.run(["git", "clone", "-q", *extra, "--branch", branch, url or self.origin, path], check=True,
                       capture_output=True)
        return path

    def advance_dev(self, text):
        write(os.path.join(self.seed, "logic.py"), text)
        git(self.seed, "commit", "-qam", text.strip())
        git(self.seed, "push", "-q", "origin", "HEAD:dev")
        return git(self.seed, "rev-parse", "HEAD")

    def publish(self, sha):
        # 워크플로처럼 작업 폴더를 상대 경로로 넘긴다.
        self.runs = getattr(self, "runs", 0) + 1
        src = self.clone(f"src-{self.runs}", "dev")
        dst = self.clone(f"dst-{self.runs}", "main")
        git(src, "fetch", "-q", "origin", sha)
        return subprocess.run(["bash", SCRIPT, os.path.basename(src), os.path.basename(dst), sha],
                              cwd=self.tmp, capture_output=True, text=True, env=GIT_ENV)

    def main_files(self):
        return sorted(git(self.origin, "ls-tree", "-r", "--name-only", "main").splitlines())

    def test_dev_내용을_빼야_할_폴더_없이_main에_새_커밋으로_올린다(self):
        # Given: 설치본이 main을 얕게 clone해 둔 상태에서 dev가 앞서 나갔다
        # 일반 경로의 로컬 clone은 --depth를 무시하므로 file:// 주소로 얕게 clone한다.
        install = self.clone("install", "main", "--depth", "1", url=pathlib.Path(self.origin).as_uri())
        self.assertEqual(git(install, "rev-parse", "--is-shallow-repository"), "true")
        sha = self.advance_dev("v2\n")
        # When
        result = self.publish(sha)
        # Then: .github와 tests만 빠지고, 강제 추적 파일은 남고, 설치본은 fast-forward로 받는다
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.main_files(), [".gitignore", "logic.py", "seed.db"])
        self.assertEqual(git(self.origin, "show", "main:logic.py"), "v2")
        git(install, "pull", "-q", "--ff-only")
        self.assertFalse(os.path.exists(os.path.join(install, "tests")))

    def test_최신_dev가_아닌_커밋은_main에_올리지_않는다(self):
        # Given: 예전 실행의 커밋(v2) 뒤로 dev가 v3까지 나갔다
        old_sha = self.advance_dev("v2\n")
        self.advance_dev("v3\n")
        before = git(self.origin, "rev-parse", "main")
        # When: 예전 실행을 다시 돌린다
        result = self.publish(old_sha)
        # Then
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(git(self.origin, "rev-parse", "main"), before)

    def test_바뀐_것이_없으면_커밋하지_않는다(self):
        first = self.publish(git(self.seed, "rev-parse", "HEAD"))
        self.assertEqual(first.returncode, 0, first.stderr)
        before = git(self.origin, "rev-parse", "main")
        again = self.publish(git(self.seed, "rev-parse", "HEAD"))
        self.assertEqual(again.returncode, 0, again.stderr)
        self.assertEqual(git(self.origin, "rev-parse", "main"), before)


if __name__ == "__main__":
    unittest.main(verbosity=2)
