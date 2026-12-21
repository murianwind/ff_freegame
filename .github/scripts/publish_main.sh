#!/usr/bin/env bash
# dev의 한 커밋을 배포 브랜치(main)에 새 커밋으로 반영한다. .github와 tests는 빼고 올린다.
# 사용: publish_main.sh <dev 작업 폴더> <main 작업 폴더(origin이 저장소)> <반영할 dev 커밋>
# main 기록은 다시 쓰지 않으므로 기존 설치는 git pull(fast-forward)로 계속 받는다.
set -euo pipefail

# 아래에서 main 작업 폴더로 cd하므로, 상대 경로로 받아도 되게 절대 경로로 바꿔 둔다.
src=$(cd "$1" && pwd)
dst=$(cd "$2" && pwd)
source_sha=$3

# 예전 실행을 다시 돌려 옛 내용이 배포되지 않게, 지금 dev의 최신 커밋일 때만 반영한다.
latest=$(git -C "$dst" ls-remote origin refs/heads/dev | cut -f1)
if [ "$latest" != "$source_sha" ]; then
  echo "최신 dev(${latest:0:7})가 아니므로 건너뜁니다: ${source_sha:0:7}"
  exit 0
fi

cd "$dst"
# main의 추적 파일을 모두 지우고 dev 커밋의 추적 파일로 바꾼 뒤, 배포에서 뺄 폴더를 지운다.
git rm -rq --ignore-unmatch .
git -C "$src" archive --format=tar "$source_sha" | tar -x -C .
rm -rf ./.github ./tests
# dev에서 강제로 추적한 파일(.gitignore 대상)도 그대로 반영한다.
git add -A -f
if git diff --cached --quiet; then
  echo "main에 반영할 변경이 없습니다."
  exit 0
fi
git commit -q -m "publish: dev ${source_sha:0:7}"
git push -q origin HEAD:main
