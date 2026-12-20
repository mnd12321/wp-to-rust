# 전체 기사와 증분 이관

공개된 글·첨부·기자 주소와 승인된 스냅숏만 사용한다. 로그인 계정과 비공개 글은 대상에서 제외한다. 기존 서버에는 기록하지 않는다.

## 준비

1. [이미지](images.md) 목록과 원문, 주소, 공개 메타, 사이트맵을 같은 기준 시각에 맞춘다. 변경·삭제·주소 충돌은 자동 덮어쓰기 대상에서 뺀다.
2. 처음 확인한 추가 글은 `node tools/blocks/rehearsal.mjs --delta`로 별도 변환한다. `python3 tools/transfer/publication.py`로 블록 출처·경로·기자·태그·사진을 대조한다.
3. `python3 infra/vultr/restore_check.py`로 개발 DB와 편집 사진·등록 영상의 복원 시험을 한다. 임시 DB의 앱 계정은 로그인 불가로 만들고 발행기·송출기를 시작하지 않는다. 미디어는 DB 소켓과 네트워크가 없는 컨테이너에서 확인한다. `--include-candidates`를 붙이면 기존 사본 중 원본·검수 후보의 경로, 크기, 소유 관계와 해시를 복원한 DB와 대조한다. 개발 서버에서 해당 파일만 소유자 폴더에 추가로 복사하고 별도 임시 볼륨에서 다시 검사한다. 일반 사진과 공유 중인 파일도 복원에 포함한다. 보관 정책·주소·원본은 바꾸지 않는다. 기존 WP 사진 전체는 [독립 복구](library.md)에서 별도로 검사한다.
4. 복원에 성공하면 같은 폴더에 `.verified.json`을 남긴다. `python3 infra/vultr/restore_check.py --offline <확인된-파일명.dump>`로 원격 접속 없이 같은 범위를 다시 복원한다. 덤프, 검증 기록과 `objects`를 함께 보호한다. 테이블별 전체 행 해시와 등록된 파일의 길이·해시를 대조한다. 자동화·도구 인증 키와 미사용 초대는 복원 시 0건이어야 한다. 이 검사는 저장 매체의 신뢰성이나 운영 전환 후 변경분 복구를 보증하지 않는다.

## 마지막 증분 확인

- 승인된 읽기 전용 조회로 같은 형식의 공개 글 메타만 `.local/dev/archive/refreshed/<UTC>.jsonl.gz`에 별도 보관한다. 원래 내보내기는 교체하지 않는다.
- `python3 tools/transfer/snapshot_diff.py YYYYMMDDTHHMMSSZ`로 최초·추가 글과 대조한다. 종료값 0은 일치, 1은 차이, 2는 비교 불가다. `--ids`로 변경 유형별 글 번호만 로컬에서 확인할 수 있다. 변경·누락은 조사 후 별도 승인한다.
- 본문은 제거 정책 적용 전 원문 해시, 댓글 수는 이관한 승인 원장을 기준으로 한다. 댓글 내용·상태, 사진, 안내, 기자 소개, 예약과 비공개 글은 이 검사로 판단할 수 없다.

이후 새 글을 따로 검증할 때는 [추가 글 시험](increment.md)을 따른다.

## 복구 안전성

- `python3 tests/archive/recovery_check.py`는 잘못된 목록과 경로, 백업 권한과 금지된 인증 정보가 있을 때 중단되는지 본다.
- `python3 tests/archive/recovery_drill.py`는 임시 DB에서 덤프 뒤 취소·권한 회수·추가 발행·댓글·알림을 만든다. 발급 번호만 증가한 경우와 복원된 과거 상태를 구별한다. 앱은 로그인할 수 없으며 외부 연결 없이 파일까지 다시 검증한다.
- `python3 -IB tests/archive/wal_drill.py`는 네트워크와 호스트 파일 연결이 없는 PostgreSQL 17에서 합성 데이터의 [시점 복구](https://www.postgresql.org/docs/17/continuous-archiving.html)를 두 번 시험한다. 기본 백업과 WAL, 변경 뒤의 데이터·권한·송출 이력, 복구 지점 이후 제외, 별도 객체 무결성, 발급 번호 역행 여부를 확인한다.
- 물리 백업에는 인증 정보도 포함된다. 실제 백업은 별도 보관·접근 통제·복구 키 관리가 필요하다. 이 시험에는 가짜 키와 모의 파일만 쓰며 읽기 전용 복구 지점에서 끝낸다.
- 복구 시에는 오래된 예약·권한·대기열을 자동 재개하지 않는다. DB 밖에서 보관한 최종 상태를 대조하고 승인된 변경분을 재적용해야 한다.

## 반영과 재검사

- `python3 tools/transfer/press.py --target vultr --verify-only`로 원본 영수증과 새 서버의 모든 필수 파일 크기·해시를 확인한다. 정상일 때 `--verify-only`를 빼고 두 차례 실행한다.
- 2억 미만의 원래 ID를 보존한다. 새 글은 2억부터 쓴다. 200건씩 처리하며 충돌한 묶음은 전부 취소한다. 재실행 시 첫 판과 원문을 대조한다. 편집자가 만든 후속 판·예약·발행 이력과 사진 설명은 유지한다.
- 과거 글 이름과 분류가 바뀐 주소는 기존 301 응답과 도착지가 확인된 것만 `python3 tools/transfer/aliases.py --target vultr`로 추가한다. `python3 tests/archive/verify_aliases.py 4280`으로 일반·AMP·캠페인 주소를 대조한다.
- 새로 추가된 글과 사진이 두 번째에 모두 0건이어야 한다. `python3 tests/archive/verify_sitemaps.py combined 4280`과 `python3 tests/archive/verify_feeds.py --combined --port 4280`으로 대조한다. [안내와 영상](discovery.md) 및 [광고](channels.md) 검사를 잇는다.
- `tests/archive/press_replay.py`는 열 편의 표본을 불러온 4281 임시 프로젝트에서만 실행한다. 전체 자료의 관계 검증용 가상 파일 기록을 만든다. 이 DB를 배포하거나 파일 검증 근거로 쓰지 않는다.

## 출력 전수 비교

- `set -o pipefail` 후 `tests/archive/check.sh --blocks --combined | node tests/browser/archive-blocks.mjs`로 Rust에서 검증한 전체 블록을 네트워크가 없는 Chrome의 Gutenberg로 변환한다. 문단 하나를 바꾼 뒤 다른 블록, 출처 키, 사진·캡션 값이 유지되는지 검사한다. 중간 출력은 기사 내용이므로 저장하거나 화면에 출력하지 않는다.
- `tests/browser/archive-edit.sh`는 비공개 표본 10편을 4281에 두 번 적재한다. Chrome에서 문단 하나를 편집하고 임시본 격리, 발행, 일반·AMP의 본문과 이미지 주소, 첫 판 복원 후 현재 발행본을 비교한다. 시험 결과와 복사본은 운영으로 옮기지 않는다.
- `tests/archive/check.sh --heads --combined | python3 tests/archive/search.py --combined`로 기본·증분 기사 두 형식의 메타 정보와 저장된 비교 자료를 검사한다.
- `tests/archive/check.sh --release-amp --combined | node tests/amp/archive.mjs --release --combined`는 저장된 매체 설정으로 발행 후보 AMP를 검사한다. 단독 실행해 HTML을 출력하거나 외부에 보내지 않는다.
- `python3 tests/archive/verify_public.py 4280 | node tests/amp/archive.mjs --combined --private-http`는 영상·댓글까지 등록한 터널에서 두 형식과 본문 사진·기자·검색 정보를 비교한다. `set -o pipefail`로 양쪽 실패를 확인한다. `python3 tests/archive/verify_routes.py --combined --port 4280`은 숫자형 기존 글 주소와 AMP 이동을 확인한다.
- `python3 tests/archive/verify_release.py | node tests/amp/archive.mjs --combined --release --server`는 [사진·레이아웃](review.md)까지 반영한 신규 서버에서 공개 후보를 생성하고 각 기사의 제목·대표 사진·검색 정보·매체 식별자·광고 횟수·AMP 유효성을 검사한다. 외부 요청 없이 로컬 검증기로만 전달한다. 위 명령과 함께 `set -o pipefail`을 사용한다.
- 4281 임시 이관 시험에서 영상 실물이 없으면 `verify_public.py 4281 --without-video`를 쓴다. 이 결과는 영상 검증에서 제외한다.

검수 표식은 자동 승인하지 않는다. 편집자 검수와 실제 운영 직전의 최종 변경분 대조는 별도 절차다.
