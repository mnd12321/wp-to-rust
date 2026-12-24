# 기준 시점 이후 추가 글 시험

기존 글·댓글의 차이가 없고 새 글만 생긴 **첫 추가**에 적용한다. 이미 추가한 글이 있는 경우 [누적 이관](continuation.md)을 따른다. [최초 이관](import.md)과 [검색 자료](snippets.md)는 덮어쓰지 않는다. 작업 디렉터리는 저장소 루트이며 `capture`와 `proof`는 각각 공개 메타와 공개 페이지를 수집한 UTC 시각(`YYYYMMDDTHHMMSSZ`)이다.

## 증빙 준비

- 비공개 `.local/dev/archive/refreshed/`에 새 메타를 두고 `snapshot_diff.py`로 추가 번호만 확인한다.
- 같은 보관소 `increments/$capture/`에 확인된 공개 글의 메타와 원문을 담은 `published-delta.json`, 글별 댓글 개수·허용 상태 `changes.json`, 첨부 정보 `confirmed-attachments.jsonl.gz`를 둔다. 비공개 글·계정·인증 정보는 제외한다.
- 추가 비교용 `feeds-$feeds/`에는 같은 추가 글을 반영한 공개 피드 `feed.xml`, `atom.xml`, `csfeed.xml`, `mdfeed.xml`, `car.xml`을 모은다. `$feeds`도 UTC 시각이다. 본문과 광고·통계 스크립트는 저장소에 올리지 않는다.
- 하위 `$proof/`에는 새 글을 포함하는 `post-sitemapN.xml`, `news-sitemap.xml`과 실제 기사의 `head.json`을 둔다. 여러 편은 `head-번호.json`을 쓴다. 머리말은 [허용한 검색 정보](../../tools/transfer/search_reference.py)와 [JSON-LD 항목 해시](../../tests/archive/story_facts.py)의 쌍이다. 캐시가 오래된 경우 이전 자료를 보존하고 새 시각으로 다시 수집한다.

## 실행

```bash
set -euo pipefail
umask 077
node tools/blocks/rehearsal.mjs --increment "$capture"
python3 tools/transfer/increment.py "$capture" --proof "$proof"
python3 tests/archive/verify_increment.py "$capture" --proof "$proof"
python3 infra/vultr/rehearse_increment.py "$dump" "$capture" "$proof" --feeds "$feeds"
```

- 첫 단계는 시각별 한 번만 실행한다. 중복 번호·주소와 경로 이탈을 거부한다. 두 번째와 세 번째에서 `--proof`를 생략하면 사이트맵이 갱신되기 전의 예비 검사다. 세 번째는 비공개 터널에서 이미지 전체 바이트와 파일 원장·길이·MIME·ETag를 비교한다.
- 마지막 단계는 [복원 시험](import.md)으로 확인한 덤프의 파일명만 받는다. 로컬 빌드와 로컬 AMP 검사기가 필요하다. 외부 접속 없이 임시 DB에 두 번 적용한다. 처음 발행 시각·기존 판·댓글·통지·사진 순서·48시간 경계와 재실행 뒤 전체 테이블·시퀀스를 확인한다.
- [증분 묶음](../../tools/transfer/bundle.py)은 첨부·기사·댓글 설정 순서로 같은 트랜잭션에서 처리한다. 기본 동작은 취소다. 복원 DB에서 정상 취소와 마지막 단계의 고의 오류를 모두 시험하고 모든 테이블과 번호를 대조한 뒤 적용을 시험한다.
- 첫 이관과 누적 이관의 [임시 복원 시험](../../infra/vultr/rehearse_increment.py)은 댓글 불일치와 발행 시점 충돌을 오류 원인별로 확인한다. [psql 종료값 3](https://www.postgresql.org/docs/17/app-psql.html#APP-PSQL-EXIT-STATUS)과 [잠금 거절](https://www.postgresql.org/docs/17/sql-lock.html)이 확인된 임시 DB에서만 대기 후 최대 두 번 더 시도한다. 연결 끊김·알 수 없는 오류·대상 서버 쓰기에는 이 재시도를 적용하지 않는다.
- 사진 설명 뷰가 생기기 전의 백업은 증분 리허설의 별도 독자 DB에만 [039](../../site/migrations/039_captions.sql)를 적용한다. 원래 덤프와 대조용 복원 DB는 유지한다. 이미 있는 뷰의 읽기 권한과 보안 설정이 틀리면 중단한다.
- 기사·댓글 일괄문은 `psql`의 조건 분기를 쓴다. 실제 추가가 있을 때만 쓰기 문을 실행한다. 0행짜리 문도 캐시를 비울 수 있어 재실행 때 발행 버전·캐시 번호·시퀀스까지 비교한다. 새 기사 때는 번호가 반드시 증가해야 한다.
- 모든 기사 사이트맵을 실제 수정 시각·번호 순서대로 다시 구성해 주소·사진·공개 갱신일을 대조한다. 뉴스는 시험 시점의 48시간을 기준으로 한다. `--feeds`를 생략하면 저장한 피드와의 항목별 비교만 건너뛴다.
- 복원 DB의 앱 로그인은 계속 비활성이다. 별도 DB에는 필요한 표만 복사하고, 읽기만 허용한 임시 계정으로 Rust가 GET·HEAD를 처리한다. 발행기·송출기·공개 포트를 열지 않는다. 임시 볼륨은 종료 시 정리한다.

## 비공개 개발 DB에만 추가

복원 증빙용 백업은 대상 배포·스키마 적용 **후** 새로 만들고 [복구 시험](import.md)을 거친다. 같은 스키마를 재적용해도 읽기 캐시의 갱신 번호가 바뀌면 이전 백업의 전체 지문과 달라진다. 다를 때는 차이를 확인한 뒤 새 증빙으로 재시작한다.

`meta`, `discussions`는 HTML·XML 확인 뒤 다시 수집한 공개 메타와 승인 댓글 지문의 UTC 시각이다. 이 시각까지의 확정본만 반영한다. 운영 서버와 통신하거나 이후 변경을 자동으로 따라가지 않는다.

```bash
args=(--target vultr --dump "$dump" --capture "$capture" --proof "$proof"
      --feeds "$feeds" --meta "$meta" --discussions "$discussions")
python3 infra/vultr/append_public.py "${args[@]}"
```

- 기본 실행은 항상 되돌린다. 기존 4개 화면의 전수 비교 기록, 동결된 공개 글과 댓글, 개발 DB와 복구 증빙, 이미지 본문, 활성 편집자·발행 예약·대기 송출 0건을 확인한다.
- 비공개 개발판 입력 시에만 위 명령 끝에 `--commit`을 붙인다. 격리 복원을 다시 시험하고, 저장 직전에 발행 상태·기사 및 첨부 번호를 같은 트랜잭션에서 확인한다. 다른 쓰기가 진행 중이면 중단한다.
- 저장 이후 통신이 끊기거나 대조에 실패하면 먼저 목적지 이력을 확인한다. 이미 반영된 자료는 다시 넣지 않는다. 다음 증분은 앞선 추가 글까지 기준 자료에 포함해 준비한다.

## 추가 후 전수 대조

추가 전 `--evidence` 양쪽이 통과한 경우에만 기존 대조 자료와 비교할 수 있다. 다음은 추가한 글까지 등록된 비공개 목적지에서 수행한다. 기존 경로의 결과 파일은 그대로 둔다.

```bash
set -euo pipefail
umask 077
scope=(--increment "$capture" "$proof")
python3 tests/archive/verify_public.py 4280 --evidence "${scope[@]}" |
  node tests/amp/archive.mjs --combined --private-http "${scope[@]}"
python3 tests/archive/verify_release.py --evidence "${scope[@]}" |
  node tests/amp/archive.mjs --combined --release --server "${scope[@]}"
python3 tests/archive/compare_stories.py "${scope[@]}"
python3 tests/archive/verify_sitemaps.py combined 4280 "${scope[@]}"
python3 tests/archive/verify_index.py 4280 "${scope[@]}"
python3 tests/archive/verify_links.py 4280 "${scope[@]}"
python3 tests/archive/verify_landings.py 4280 "${scope[@]}"
python3 tests/archive/verify_review.py 4280 "${scope[@]}"
python3 tests/archive/verify_routes.py --combined --port 4280 "${scope[@]}"
python3 tests/archive/verify_feeds.py --combined --port 4280 "${scope[@]}" --feeds "$feeds"
```

두 형식의 검증 기록은 추가 글의 증빙 폴더에만 둔다. 신규 번호 누락, 기존 기사 메타·구조화 데이터의 변경은 별도 확인한다.

## 중단 기준

누락·수정된 글이나 댓글, 미확인 필자·태그, 변환으로 본문이 바뀐 글, 주소·설명·사진·발행일 차이는 분리해 검토한다. 자동 승계 범위는 댓글 0건, 이미 대조한 이미지, 원문이 바뀌지 않은 신규 기사에 한한다. 운영 전환에는 최종 동결 시점의 공개 자료와 편집 이력이 모두 필요하다.
