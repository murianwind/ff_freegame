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
- `main`: 배포 브랜치입니다. `dev`에 머지되면 테스트를 통과한 내용이 GitHub Actions로 자동 반영되며, `.github`와 `tests` 폴더는 빠집니다. FlaskFarm은 `main`을 설치하고 업데이트합니다. 직접 커밋하지 않습니다.

## 원작자

이 프로젝트는 [javara999/ff_freegame](https://github.com/javara999/ff_freegame)에서 시작했으며, 현재는 별도 저장소로 따로 관리한다.
