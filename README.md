# ff_freegame

FlaskFarm용 `freegame` 플러그인이다.

현재 포함된 범위:

- 수집 주기 설정
- 수동 1회 실행
- 무료정보 출처 on/off
- Discord / Telegram 알림 설정
- 기본 목록 조회

## 브랜치

- `dev`: 개발 브랜치입니다. PR은 `dev`로 올립니다.
- `main`: 배포 브랜치입니다. `dev`에 머지되면 테스트를 통과한 내용이 GitHub Actions로 자동 반영되며, `.github`(Dependabot 설정 `.github/dependabot.yml`만 남김)와 `tests` 폴더는 빠집니다. FlaskFarm은 `main`을 설치하고 업데이트합니다. 직접 커밋하지 않습니다.
- `main`의 최신 커밋이 배포 커밋(`publish: `로 시작)이 아니면, 즉 `main`에 직접 들어간 커밋이 있으면 덮어쓰지 않고 반영이 멈춥니다. 그때는 그 변경을 `dev`로 옮긴 뒤 아래를 실행하고, 최신 `dev`의 publish-main 실행을 다시 돌려 주세요.

```bash
git switch main && git pull --ff-only
git rm -rq --ignore-unmatch .github tests
git commit --allow-empty -m "publish: 직접 변경을 dev로 옮김"
git push origin main
```

## 원작자

이 프로젝트는 [javara999/ff_freegame](https://github.com/javara999/ff_freegame)에서 시작했으며, 현재는 별도 저장소로 따로 관리한다.
