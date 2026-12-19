# 발행 직후 캐시 검증

[발행 알림](delivery.md)과 [원본의 내부 캐시](operations.md)는 별개다. CDN 갱신 요청이 실패해도 홈과 뉴스 목록은 바로 최신판을 보여야 한다. 아래는 공개 전 시험안이다. 운영 영역에 적용하지 않았다.

## 원본

- 개발 터널에서는 모든 응답에 `no-store`와 `noindex`를 붙인다. 실도메인에 연결하지 않는다.
- 별도 공개 후보에서 HTML·AMP·XML·RSS·제휴 피드·리디렉션·광고 파일·워커·오류·독자 API·새 첨부는 `Cloudflare-CDN-Cache-Control: no-store`를 보낸다. XML은 브라우저가 ETag로 재검증할 수 있다.
- 경로만 보고 사진을 허용하지 않는다. DB에 등록된 과거 공개 파일이고 쿼리·응답 쿠키가 없는 200·304만 Cloudflare에 최대 한 시간 보관을 허용한다. 원래 주소는 유지하며 브라우저는 재검증한다. 부분 응답, 오류와 새 편집 사진은 제외한다.
- [응답 검사](../../tests/dev/reader_http_check.py)에서 발행·철회한 사진과 과거 자료의 GET·HEAD·304·Range를 나눠 확인한다. `python3 tests/archive/verify_origin_xml.py`로 공개 후보 XML 원문·HEAD·304를 비교한다. 전환 전 [검색 주소](discovery.md)를 확인한다.

## Cloudflare 전환안

1. 운영 설정과 복구 절차를 비공개로 보관한다. 새 경로를 쓰는 별도 시험 영역에서 WordPress APO, 전체 강제 TTL, 오래된 응답 대체 기능과 헤더 재설정 규칙의 간섭을 제거한다. 브라우저 TTL은 [원본 헤더 존중](https://developers.cloudflare.com/cache/how-to/edge-browser-cache-ttl/set-browser-ttl/)을 쓴다.
2. 두 공개 호스트에서 기본은 우회한다. 주 호스트의 쿼리 없는 `/wp-content/uploads/` GET·HEAD만 캐시 후보로 허용하고 원본의 보관 여부와 시간을 따르게 한다. 인증 헤더·Range·관리 경로는 우회한다. [규칙 순서](https://developers.cloudflare.com/cache/how-to/cache-rules/order/)상 충돌하는 속성은 마지막 규칙이 이긴다. [강제 TTL](https://developers.cloudflare.com/cache/concepts/cdn-cache-control/)이 남으면 원본의 금지 지시가 무효가 될 수 있다.
3. `tests/dev/freshness_check.py`는 `tests/dev/check.sh` 안에서 실제 예약 처리, 제목 수정과 철회를 시험한다. 기존 피드 6개와 XML 3개에 이전 ETag를 보내고 최신 GET·HEAD와 비교한다. 응답이 바뀌면 새 내용과 200, 같으면 빈 304를 확인한다.
4. 설정 변경 승인 후 오래된 응답을 정리하고 승인된 시험 글로 발행·수정·이동·철회를 검증한다. 홈, 일반·AMP, 목록, 뉴스·사이트맵 전체, 구독, 독자 폼, 새 사진·구 사진을 포함한다. 갱신 작업을 일부러 지연한 경우도 시험한다.
5. 서로 다른 두 접속 지점에서 원본과 응답 코드·최신 기사·본문 해시·이전 ETag 재검증을 대조한다. [캐시 상태](https://developers.cloudflare.com/cache/concepts/cache-responses/)와 Age를 기록한다. DYNAMIC도 정상 우회일 수 있다. MISS 한 번으로 통과시키지 않는다. 관리자·철회본 노출, 지연, 5xx, 대역폭·부하 기준 초과 시 전환을 보류한다.
