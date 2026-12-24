# 검색 공개 규칙과 광고·분석

## 세 가지 검사

1. `python3 tools/transfer/channels.py`로 저장해 둔 일반 기사·AMP·홈·목록·안내의 공개 식별자와 판매자 파일 두 사본을 대조한다. 원본 스크립트는 실행하거나 저장하지 않는다. 검증 뒤 `--target disposable` 또는 `--target vultr`로 등록한다. 같은 값은 재실행 가능하고 다른 값은 중단한다.
2. 개발 HTTP는 항상 `noindex`와 크롤링 차단을 유지한다. `/ads.txt`와 `/ads`는 동일한 판매자 파일을 제공한다. 분석·광고·푸시 스크립트는 실행하지 않는다. 공개 후보는 `--reader-proof`, `--release-proof`, `--figure-proof`, `--release-archive` 검사 프로세스 안에서만 생성한다. 출력에는 실제 매체 설정이 들어 있으므로 터미널·로그·Git에 남기지 않는다.
3. `python3 tests/archive/verify_channels.py vultr`로 비공개 터널과 프로세스 출력을 검사한다. Chrome은 모든 외부 요청에 모의 응답을 반환한다. `tests/archive/check.sh --release-amp | node tests/amp/archive.mjs --release`로 전체 기사 일반·AMP 출력과 AMP 규칙을 확인한다. 저장된 기준 자료가 필요하다.

## 공개 HTTP 예행연습

- [격리 HTTPS](https.md)로 복원된 읽기 전용 DB 앞에 임시 프록시를 둔다. 전체 하위 XML, 원본·gzip·304 및 대표 사진 표본을 HTTP/1.1과 HTTP/2에서 비교한다.
- `python3 tests/archive/verify_origin.py`는 새 서버의 `--reader-proof` 프로세스 안에서 GET·HEAD 요청을 재생한다. 수신 포트를 열지 않고, 스크립트도 실행하지 않는다. 개발용 서버와 프로세스 캐시를 공유하지 않는다.
- 일반·AMP·저자·분류·태그·날짜·안내의 검색 규칙, www·이전 번호의 301, 404·410, XML·피드·이미지 조건부 요청, 광고와 워커 응답을 확인한다. 사이트맵 인덱스에 있던 `noindex`가 기사나 이미지로 번지면 실패한다.
- `python3 tests/archive/verify_origin_xml.py`로 저장된 인덱스의 모든 자식 문서, 스타일, 위치 파일과 피드를 두 환경에서 대조한다. 공개 HTTP에서 GET, HEAD, 304와 잘못된 분할 번호를 확인한다.
- 일반 HTML은 [frame-ancestors](https://developer.mozilla.org/en-US/docs/Web/HTTP/Reference/Headers/Content-Security-Policy/frame-ancestors)와 X-Frame-Options로 다른 출처의 화면 삽입을 막는다. 성공한 AMP 문서는 외부 뷰어를 위해 예외로 둔다. Chrome에서 같은 출처의 양식과 외부 모의 광고 영역을 별도로 확인한다.
- 개발용 편집실·미리보기·비공개 사진·인증 API는 공개 경로에서 제공하지 않는다. 실제 DNS·TLS·캐시와 외부 수신 검증은 별도로 진행한다.
- `ECON_TEST_BROWSER=1 tests/dev/check.sh`는 임시 DB로 익명 댓글과 문의를 시험한다. Rust 통합 시험에서 출처·형식·크기·중복·공개 전 보류를 검증하고, Chrome에서는 서버가 만든 화면과 자바스크립트를 재생해 동의·재시도·우회 전송 방지를 확인한다. 공개 후보의 명령행 검사에는 쓰기 기능이 없다.

## 운영 태그와 워커의 읽기 전용 대조

- `python3 tests/archive/verify_tag_sources.py`는 저장된 일반 기사만 조사한다. `--read-public-scripts vultr`를 명시하면 기존 공개 GTM 스크립트의 JSON과 두 서비스워커를 GET으로 읽고, 실행·저장 없이 집계한다. 관리 콘솔 내보내기와 실제 실행 측정은 별도다.
- `python3 tests/archive/verify_analytics.py --read-public-tags --target vultr`로 공개 GA4·GTM 로더만 읽어 격리된 Chrome에서 세 가지 로딩 순서를 재현한다. `mcr.microsoft.com/playwright:v1.66.0-noble` 이미지와 로컬 Playwright가 필요하다. 기사 이벤트는 기존 GA4로 `send_to`를 명시한다. 네트워크를 끈 상태에서 조회와 기사 이벤트 요청 수만 확인한다. `--compare`로 기존 방식과 단일 로더도 비교할 수 있다.
- `--interactions`를 붙이면 모바일·PC에서 태그 로딩 순서를 바꿔 스크롤·댓글 노출·공유·추천 노출·클릭 요청을 센다. 화면의 추천 목록이 만들어진 직후 모바일 표식을 붙이고 나중에 읽기 스크립트가 창 크기 변화를 반영한다. GTM에서 DOM 변화 감시를 사용하지 않아 표식을 늦게 붙이면 초기 노출이 누락될 수 있다.
- `--interactions --full-page`는 공개 후보의 홈과 기사 전체, 실제 읽기 스크립트를 사용한다. 저장된 광고·추천·푸시 로더 주소와 배치 순서, 조회 URL과 기사 작성자도 확인한다. 광고·푸시 응답은 빈 스크립트다. 첫 추천 링크만 보여서는 목록 단위의 노출 조건을 충족하지 못할 수 있어 목록 중앙까지 스크롤한 뒤 첫 링크를 누른다.
- 여기에 `--conditions`를 추가하면 두 화면에서 GTM만 실패, Google 스크립트 전체 실패, 지연, 뒤로가기 관련 이벤트와 모의 동의 상태를 더 시험한다. GTM만 남겨두는 반례도 비교한다. 무응답은 15초 대기 중의 표본이며, 저장소 거부 시 [쿠키 없는 요청](https://developers.google.com/tag-platform/security/concepts/consent-mode)까지 세므로 쿠키를 남기지 않는 것과 요청 자체가 없는 것을 구분한다. 이것으로 운영 동의 여부를 결정하지 않는다.
- 기존 [이벤트 이름 규칙](https://support.google.com/analytics/answer/13316687?hl=ko)에 어긋나는 항목은 실제 수신 보고서에서 확인한다. 임의로 새 이름의 이벤트를 한 번 더 보내지 않는다.
- 공유 버튼 `#ssb-share-btn`과 댓글 `#comments`를 유지한다. 추천 목록은 한 벌로 만들고 767px 이하에서만 `.rel-mobile`로 표시한다. 원본에는 `.bottom-rel-content-wrap`이 있다. GTM에서 찾는 `.rel-content-wrap`과 일치하지 않아 임의로 데스크톱 집계를 늘리지 않는다.
- `/sw.js`는 공개 후보 응답에만 담는다. 개발 HTTP는 두 워커 모두 404다. 과거 Firebase 워커는 클라이언트 상태·기존 공급자·종료 계획 확인 전까지 복제·교체·해제하지 않는다. 구독 토큰을 옮기지 않는다.
- Chrome에서 최초 로더와 인라인 스크립트를 모의 응답과 보고 전용 CSP로 검사한다. 광고·푸시 로더가 추가 호출하는 주소와 동의 흐름은 이 시험으로 보장할 수 없다.

- `--conditions --additional-returns 24`는 홈·기사의 모의 복귀를 각 24번 더 수행한다. 마지막 두 값은 GA 쿠키 존재와 `pageshow` 이후 추가 조회다. 각 첫 방문의 수집 주소와 기사 작성자를 복귀 전에 확인하고 복귀 때 조회 0~1회, 기사 이벤트 추가 0회로 분리한다. 첫 조회 누락이나 중복은 복귀해도 실패한다. `node tests/browser/tag_counts.test.mjs`로 경계를 검사한다. [이벤트 모의 시험](https://web.dev/articles/bfcache)은 실제 브라우저 캐시 진입이나 수집 증명이 아니다.

- `--interactions --full-page --history-rounds 24`는 모의 복귀와 분리해 홈·기사에서 각 24번 같은 사이트의 빈 화면으로 갔다가 실제 뒤로 가기를 한다. Chromium에서 원문서 요청이 한 번이고 문서의 시간 기준이 같으며 신뢰된 `pagehide`·`pageshow`에 `persisted`가 있을 때만 [뒤로 가기 캐시](https://web.dev/articles/bfcache) 복원으로 센다. 첫 조회와 복귀 후 추가 조회를 구분한다.
- `--conditions`의 모의 복귀와 `--history-rounds`의 실제 복귀를 [요청 출처 검사](../../tests/browser/tag_probe.mjs)로 대조한다. 문서의 GTM 삽입·시작·로드는 각각 한 번이어야 한다. Google 태그와 GTM 요청을 구분하며, 복귀 시 조회 요청은 발신 스크립트별로 집계한다. 재요청·출처 미상·다른 측정 대상·기사 이벤트 중복은 조사한다. URL이나 측정 값은 기록하지 않는다.
- 전체 화면 검사에는 공개 라우터의 본문·캐시·보안 응답 헤더를 사용한다. 쿠키나 다른 문서가 섞이면 중단한다. [GA 자동 조회](https://developers.google.com/analytics/devguides/collection/ga4/views)에 수동 이벤트를 더하지 않는다.

## 공개 시 확인할 항목

- 홈·기사·기자와 분류·태그·검색의 색인 규칙을 구분한다. 개발 안내, 편집 링크, 개발용 차단 헤더가 공개 화면에 남지 않아야 한다. 편집·미리보기·API는 별도 인증으로 차단한다.
- GA4 기본 조회 한 번, GTM 웹 컨테이너 한 번, 기사별 `view_post` 한 번을 확인한다. GTM 내부 태그와 실제 수신 이벤트 중복은 별도로 확인한다.
- 첫 유효 문단 뒤 AdSense 한 칸, 본문 뒤 Taboola 한 칸, 웹푸시 로더를 확인한다. AMP는 기존 광고 단위·추천 배치와 식별자를 유지한다. 일반 웹 GTM을 AMP에 복사하지 않는다.
- 공개 전 동의 조건, 웹푸시 서비스워커·기존 구독, 태그 정책, 외부 허용 범위와 응답 헤더를 검사한다. 승인된 운영 환경에서만 광고 요청과 실수신, 모바일 레이아웃 이동, 판매자 파일 인식을 확인한다.
