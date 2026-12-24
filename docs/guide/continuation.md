# 앞선 추가 글이 있는 누적 이관

[첫 추가](increment.md) 뒤 같은 최초 기준선부터 새로 수집한 자료에 쓴다. 기존 공개 글·수정판을 덮어쓰거나 글을 삭제하지 않는다. 대상은 고정된 비공개 개발 서버다.

## 입력과 중단 조건

- `previous`, `oldproof`는 직전 이관과 당시 개발판·공개 모의 출력의 일반·AMP 대조 기록이다. `capture`, `proof`, `feeds`는 [추가 글 증빙](increment.md)과 같은 UTC 형식이다. HTML·XML 대조 후 다시 읽은 공개 메타와 승인 지문 시각을 `meta`, `discussions`로 둔다. 최신 기사나 사진이 XML에 아직 없다면 새 증빙 시각에 다시 검사한다.
- 모든 증빙은 `.local/dev/archive/increments/$capture/` 안에 있다. `published-delta.json`은 최초 자료 이후 이미 넣은 글까지 포함한다. 두 시점에 걸친 글·경로·태그·첨부 정보·댓글 설정은 동일해야 한다. 새 글의 댓글은 0건만 지원한다.
- 검색 설명이 없고 이전 공개 설명이 160자 경계에 딱 맞는 마지막 한 단어를 생략한 경우만 첫 판의 기본값으로 쓴다. 본문과 대조하고 저장한 원고·직접 입력한 설명은 바꾸지 않는다. 같은 첨부의 검증된 공유 사진은 경로와 규격을 별도 기록한다. 대표 사진은 유지한다. [문구 복원 원칙](snippets.md)을 따른다.
- 새 파일은 원본 첨부 정보 `new-uploads.json`, 경로·크기·해시·소유자 목록 `upload-ledger.json`, `upload-bytes/해시`로 확인한다. 기존 경로 재지정과 소유자 없는 일반 파일을 거부한다. WebP는 주소를 보존하고 동일 크기·작은 전송량·디코딩 검증을 통과한 때만 대체 형식으로 등록한다.
- 최초 글의 새 승인 댓글과 답글은 `approved-additions.json`으로 대조한다. `discussion-stamp.txt`는 처음 읽은 승인 지문의 UTC 시각이다. 모든 댓글 지문·개수·열림 상태를 재구성한다. 부모 댓글은 같은 기사에 이미 공개돼 있거나 이번 자료에서 함께 확인해야 한다. 3단계 초과·시간 역전·누락·잘못된 부모, 기존 댓글 수정·삭제·승인 변경, 이름과 URL이 충돌하는 태그는 자동 반영하지 않는다.
- [네 가지 기사 화면 대조](increment.md#추가-후-전수-대조)에서 승인 댓글이 늘어난 기존 글은 `NewsArticle.commentCount`가 원장과 맞아야 한다. 이 값 하나만 이전 수로 바꿔 계산한 JSON-LD 전체 지문이 최초 지문과 같아야 한다. 이전 검사에서 이 증빙을 만들지 않았다면 최초 자료를 유지하고 해당 증분의 두 화면 검사와 `compare_stories.py`를 다시 실행한다.

## 실행 순서

```bash
set -euo pipefail
umask 077
args=(--dump "$dump" --previous "$previous" "$oldproof" --capture "$capture"
      --proof "$proof" --feeds "$feeds" --meta "$meta" --discussions "$discussions")
python3 infra/vultr/continue_public.py "${args[@]}"
python3 infra/vultr/continue_public.py "${args[@]}" --target vultr
```

1. 첫 명령은 복원 DB에서 취소, 고의 오류, 발행 시점 충돌, 두 번 저장, 응답 유실과 전체 해시를 검사한다. 발행 시각·사이트맵·일반·AMP·뉴스·피드도 대조한다. 같은 이관 시각에 대해 형식이 올바르고 다른 지문이 반환될 때만 충돌로 인정한다. 조회 실패·잘못된 형식은 시험을 중단한다.
2. 두 번째는 파일을 올리지 않고 비공개 DB에서 실행 후 취소한다. 배포 직후 확인한 백업과 모든 표·시퀀스가 같은지 확인한다.
3. 비공개 이관 승인이 있을 때만 두 번째 명령에 `--commit`을 붙인다. 격리 복원 시험을 다시 통과하면 새 파일을 먼저 확인한다. URL·태그·글·승인 댓글·완료 표지는 같은 트랜잭션으로 등록한다. 파일만 저장된 경우 URL이 생기지 않는다.
4. 응답 유실 시 같은 인자로 `--commit` 대신 `--status`를 사용한다. 이관 잠금이 풀린 뒤 같은 시각과 자료 해시가 DB에 있는지, 공개 목록·태그·댓글·첨부 바이트가 맞는지 확인한다. 기록이 없으면 백업·DB와 대조한다. 확인할 수 없거나 다르면 중단한다.
5. 사진이 추가됐으면 [추가 사진 검사](images.md#추가-사진-검사) 뒤 [전수 대조](increment.md#추가-후-전수-대조), `python3 tools/transfer/storage_audit.py --target vultr --increment "$capture"`와 [독립 복구](library.md)를 다시 실행한다. 운영 전환이나 외부 통지는 수행하지 않는다.
