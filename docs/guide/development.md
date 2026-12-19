# 개발 환경

## 합성 데이터로 검사

Docker Compose v2, Bash, Python 3.11 이상, Node.js 22 이상과 npm이 필요하다. 아래 명령은 저장소 루트에서 실행한다.

```sh
docker pull rust:1-slim-bookworm
docker pull postgres:17-bookworm
docker pull caddy:2.10-alpine
npm --prefix site/ui ci --ignore-scripts
npm --prefix tools/blocks ci --ignore-scripts
npm --prefix site/ui test
npm --prefix tools/blocks test
npm --prefix site/ui run build
python3 -m unittest discover -s tools/transfer
python3 tools/storage/test_savings.py
site/ops/cargo.sh fetch --locked
python3 -IB tools/check_locks.py
site/ops/cargo.sh test --locked --offline -j 2
site/ops/build.sh
tests/dev/check.sh
```

`tools/check_locks.py`는 로컬 Rust 패키지의 출처·체크섬, Linux용 의존성, 프로젝트의 unsafe 금지 설정과 npm 4개 잠금 파일의 출처·무결성 필드를 확인한다. `cargo tree`와 빌드 결과를 함께 본다. `serde_with`가 선택 기능으로 선언한 `chrono`는 잠금 파일에 남아도 서버 의존성에서 제외해야 한다.

- 새 배포 전 `cargo audit --file site/Cargo.lock`과 네 npm 디렉터리의 `npm audit --package-lock-only --ignore-scripts` 결과를 별도로 확인한다. [RustSec](https://rustsec.org/)·[npm](https://docs.npmjs.com/cli/v11/commands/npm-audit/) 공지의 갱신 시각, 실제로 빌드한 대상과 선택 의존성을 구분한다. 인프라·설정·로그인 권한은 이 검사 범위 밖이다.

`check.sh`는 4281 포트와 프로세스별 임시 프로젝트를 사용한다. 종료 시 자신이 만든 볼륨만 정리한다. 실서버·개인 스냅숏·클라우드 계정이 필요 없다. 의존성을 받은 뒤 Rust 빌드에는 네트워크를 붙이지 않는다.

## 직접 보기

4280을 쓰는 터널이 없는 환경에서 `site/ops/restart.sh`를 실행하면 [홈](http://127.0.0.1:4280/)과 [새 글](http://127.0.0.1:4280/desk/new)이 열린다. `site/ops/compose.sh stop`으로 종료한다. 데이터 볼륨을 삭제하지 않는다.

## 소유자 개발 서버

고정된 개발 호스트 키와 전용 SSH 설정을 로컬에 둔다. `infra/vultr/backup-dev.sh`로 DB를 보관하고 `python3 infra/vultr/deploy.py --manifest`로 배포 목록을 검토한다. `--deploy`는 개발 호스트 확인, 잠긴 의존성으로 네이티브 빌드, 임시 테스트 통과 후에만 교체한다. `infra/vultr/tunnel.sh`로 연결한다. DB 백업은 미디어 원본을 포함하지 않는다.

PostgreSQL은 로컬 소켓을 사용한다. 앱은 권한을 제한한 역할로 실행한다. 지금은 개발용 SSH 터널이 접근 경계다. [패스키와 권한](staff.md)은 별도 격리 시험에서 활성화한다. 실제 전용 호스트·계정과 권한 검증 전에는 공개하지 않는다.

## 뉴스 화면 회귀 검사

기존 비공개 표본이 등록된 환경에서 `python3 tests/dev/reader_check.py --sample 4280 --directory`로 일반·AMP·기자·태그를 대조한다. 표본용 웹 검사는 Chrome과 `npm --prefix tests/browser ci --ignore-scripts`가 필요하다. `npm --prefix tests/browser test -- 4280`으로 8개 화면 폭과 접근성, 검색 및 읽기 도구를 확인한다. 외부 요청은 차단하며 실제 클립보드와 인쇄 장치는 사용하지 않는다. 별도의 표본 프로젝트를 검사할 때는 포트 4281을 사용한다.

## 편집실 쓰기 검사

앱과 UI를 빌드한 뒤 Chrome과 `tests/browser` 의존성이 있는 환경에서 `tests/browser/editor.sh`를 실행한다. 4281에 별도 임시 프로젝트를 만들고 연결 대상을 대조한다. 기사와 사진은 합성 자료로 만든다. 외부 요청과 개발 서버 쓰기는 차단한다.

사진 6장 중 1장 실패·재시도, 커서 앞뒤 보존, 대표 이미지·캡션·출처, 검색 설명, 미리보기, 발행, 한국 시간 예약·취소, 두 편집 창 충돌, 복원, 비공개·휴지통과 모바일 목록을 검사한다. 편집기의 AMP 탭은 외부 스크립트를 로드하지 않는 정적 미리보기다. 실제 AMP 문법은 별도 검사를 거친다.
