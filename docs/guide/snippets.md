# 이전 검색 설명·공유 사진 대조

## 적용 순서

1. [최초 이관](import.md)과 기본 검사를 마친다. 원문, 공개 일시, 기사 번호와 대표 사진이 다른 판을 섞지 않는다.
2. 비공개 `.local/dev/archive/`에 두 자료를 준비한다. `guest-meta.jsonl`은 공개 캐시, `public-guest-meta.jsonl`은 보충한 공개 화면이다. 행은 `[기사 번호, 출처 표시, head의 허용 항목 사전 또는 null]` 형식이다. [필드 목록](../../tools/transfer/search_reference.py)만 사용한다. 원 HTML, 스크립트, 인증 정보와 쿠키를 가져오지 않는다.
3. `tests/archive/check.sh --heads --combined` 출력을 gzip으로 압축하여 같은 폴더의 `focused-heads.jsonl.gz`에 둔다. `python3 tools/transfer/search_reference.py`로 전체 대조한다. 기존 주소·공개 시각·식별자·제목·소셜 값 또는 수량이 다르면 중지한다.
4. `--target disposable` 또는 비공개 개발 대상 `--target vultr`에 한 번에 적용하고 다시 실행해 추가 0건을 확인한다. [초기판](../../site/migrations/036_search_reference.sql)의 표시값만 보완한다. 수정판·기사 이력·발행일·송출은 바꾸지 않는다.
5. [검수함](review.md)에서 보류 문구를 검토한다. `verify_public.py`, `verify_release.py`, `verify_review.py`로 원래 페이지와 발행 후보·개발판·검수 목록을 대조한다. 자료가 바뀌면 이전 증빙과 차이를 먼저 검토한다.

## 공백과 제목

- 제목·수동 설명의 줄바꿈 방지 공백은 보존한다. 공백만 입력한 값은 비어 있는 것으로 취급한다. 기사 제목과 검색용 제목이 다를 때는 기존 공개 페이지의 메타와 기사 구조화 데이터를 따로 확인한다.
- 자동 설명의 [줄바꿈](../../tools/transfer/line_breaks.py)은 원문 지문과 편집 메타가 일치하고 직접 입력이 없을 때만 비교한다. 첫 문단에서 정확히 `<br>` 위치에만 한 칸씩 추가할 수 있다. 문단 전체가 맞아야 한다. 숫자·단위·영문 단어 분리나 잘린 문장은 별도 검수한다.
- 기사의 제목과 공유용 제목, 설명과 OG·Twitter·JSON-LD가 판별 기준을 충족하는지 확인한다. 수동 문구는 공백 전체를 없앤 결과로 합격시키지 않는다.

## 구조화 데이터 대조

- 같은 시점의 공개본에서 [24개 항목](../../tests/archive/story_facts.py)을 추출한다. `facts-old.jsonl`은 기사 번호·출처·대조용 해시(주소, 제목, 항목별 해시)만 가진다. 상대 참조를 푼 뒤 일시는 UTC, 글자는 유니코드와 공백, 키워드는 집합으로 맞춘다. 탐색 순번은 세 주소가 순서대로 일치할 때만 문자와 수를 같게 본다.
- 기존 영상 자료를 등록한 뒤 `facts-details.jsonl`에서 공개 주소·제목 해시와 영상의 두 식별자, 키워드 사용 여부를 확인한다. `python3 tools/transfer/video_schema.py`로 확인하고 위의 대상 옵션을 이용해 이관한다. [식별자](../../site/migrations/037_video_schema.sql)는 기사와 영상의 연결에 쓴다. 빈 키워드 예외는 최초 이관판에만 적용한다.
- 과거 공개본과 새 사이트의 차이는 검수 대상 검색 설명만 허용한다. 네 화면 사이에서는 JSON-LD 원문을 파싱한 전체 객체와 메타 값도 별도로 비교한다. 성공해도 색인 결과는 공개 뒤 확인한다.

## 네 가지 출력의 일치

전체 대조가 끝나면 아래 순서로 비공개 일반·AMP, 공개 후보 일반·AMP를 확인한다. 한 단계라도 실패하면 이전 결과를 쓰지 않는다. AMP는 로컬 검증기에만 전달한다.

```bash
set -euo pipefail
umask 077
python3 tests/archive/test_parity.py
python3 tests/archive/test_story_facts.py
python3 tests/archive/test_body_text.py
python3 tests/archive/verify_public.py 4280 --evidence | node tests/amp/archive.mjs --combined --private-http
python3 tests/archive/verify_release.py --evidence | node tests/amp/archive.mjs --combined --release --server
python3 tests/archive/parity.py
python3 tests/archive/compare_stories.py
```

`--evidence`는 이관한 블록과 각 화면의 문단·소제목 수준·줄바꿈·사진과 영상의 주소·설명 쌍, 기존 레이아웃 문구를 순서대로 대조한다. 인용·정정·표·목록·강조의 범위와 내부·외부 링크가 걸린 글자 및 대상을 확인한다. 검사 중 외부 주소를 열지 않는다. 갤러리는 원본의 사진과 문단으로 풀어 비교한다. 이관 표식만 있는 옛 광고 문단 두 종류는 제외한다. 내용과 지문은 이 검사에서 별도로 저장하지 않는다.

중복된 제목·canonical·설명·공유 태그는 실패다. 검색 정보와 구조화 데이터, 구독 경로의 해시를 비교한다. 환경별로 달라야 하는 robots, 광고·검증 태그와 일반판에만 있는 AMP 연결은 각 검사에서 따로 확인한다. 대조 파일은 비공개 폴더에 번호와 해시만 보관한다.

## 복원 원칙

- 직접 쓴 설명, 발췌, 첫 핵심 키워드를 담은 문단, 첫 문단 순으로 사용한다. `%excerpt%`만 있는 필드는 자동 생성으로 분류한다. HTML 속성이나 제목에서 키워드를 찾지 않는다.
- 이전에 자동 생성된 검색 문구를 보존하려면 남은 본문 한 문단과 일치해야 한다. 긴 문단의 앞부분은 120자 이상이고 단어 경계에서 끝나는 경우만 허용한다. 공백, 엔티티, 한글 정규화를 고려한다. 숫자·부호가 바뀌거나 출처가 불분명하면 검수 대상으로 둔다. 줄바꿈 태그는 단어 경계로 처리한다.
- 잠긴 묶음은 원본·블록의 해시가 맞고 GenerateBlocks 컨테이너 안에 꾸밈 없는 문단이 하나만 있을 때 확인한다. 그 문단 전체가 보존된 본문과 공개 설명 양쪽에 정확히 일치해야 한다. 숨김 옵션·이미지·다른 요소가 있으면 승계하지 않는다. 배치 확인은 별도로 남긴다. 폐기한 문구는 새 DB에 저장하지 않는다.
- [사진 검증](../../tools/transfer/share_images.py)은 새 서버의 원본 경로·파일 크기·해시를 대조한다. 이전 표기가 1,024px인 축소 표시만 같은 첨부의 large 규격, 비율과 GIF·PNG 파일 내부의 실제 규격까지 맞을 때 보정한다. 기존 OG·Twitter 사진이 작은 경우에도 NewsArticle은 큰 원래 대표 사진을 가리킨다. 편집자가 대표 사진을 교체하면 새 발행 시점부터 공유 사진도 교체한다. 같은 원본을 공유하는 이미지의 URL은 변경하지 않는다.
- 모의 검사는 `python3 tools/transfer/test_search_reference.py`와 [격리 HTTP 시험](../../tests/dev/reference_check.py)을 참조한다. 실서버 색인 결과는 공개 뒤 확인한다.
