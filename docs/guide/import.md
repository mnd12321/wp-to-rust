# 전체 기사와 증분 이관

공개된 글·첨부·기자 주소와 승인된 스냅숏만 사용한다. 로그인 계정과 비공개 글은 대상에서 제외한다. 기존 서버에는 기록하지 않는다.

## 준비

1. [이미지](images.md) 목록과 원문, 주소, 공개 메타, 사이트맵을 같은 기준 시각에 맞춘다. 변경·삭제·주소 충돌은 자동 덮어쓰기 대상에서 뺀다.
2. 처음 확인한 추가 글은 `node tools/blocks/rehearsal.mjs --delta`로 별도 변환한다. `python3 tools/transfer/publication.py`로 블록 출처·경로·기자·태그·사진을 대조한다.
3. `python3 infra/vultr/restore_check.py`로 개발 DB와 편집 사진·등록 영상의 복원 시험을 한다. 임시 DB에만 복원하고 외부 송출과 예약 작업자는 시작하지 않는다. 기존 WP 사진 전체의 독립 백업은 별도로 필요하다.

## 반영과 재검사

- `python3 tools/transfer/press.py --target vultr --verify-only`로 원본 영수증과 새 서버의 모든 필수 파일 크기·해시를 확인한다. 정상일 때 `--verify-only`를 빼고 두 차례 실행한다.
- 2억 미만의 원래 ID를 보존한다. 새 글은 2억부터 쓴다. 200건씩 처리하며 충돌한 묶음은 전부 취소한다. 재실행 시 첫 판과 원문을 대조한다. 편집자가 만든 후속 판·예약·발행 이력과 사진 설명은 유지한다.
- 과거 글 이름은 기존 301 응답과 도착지가 확인된 것만 `python3 tools/transfer/aliases.py --target vultr`로 추가한다. `python3 tests/archive/verify_aliases.py 4280`으로 일반·AMP·캠페인 주소를 대조한다.
- 새로 추가된 글과 사진이 두 번째에 모두 0건이어야 한다. `python3 tests/archive/verify_sitemaps.py combined 4280`과 `python3 tests/archive/verify_feeds.py --combined --port 4280`으로 대조한다. [안내와 영상](discovery.md) 및 [광고](channels.md) 검사를 잇는다.
- `tests/archive/press_replay.py`는 열 편의 표본을 불러온 4281 임시 프로젝트에서만 실행한다. 전체 자료의 관계 검증용 가상 파일 기록을 만든다. 이 DB를 배포하거나 파일 검증 근거로 쓰지 않는다.

검수 표식은 자동 승인하지 않는다. 편집자 검수와 실제 운영 직전의 최종 변경분 대조는 별도 절차다.
