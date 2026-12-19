# 비공개 편집 도구

WordPress의 글 도구 6개를 같은 편집 권한과 저장 검사에 연결한다. 기본 상태에는 전용 키가 없다. 관리자 로그인과 자동 초안용 키는 사용할 수 없다.

| 대상 | 사용법 |
|---|---|
| 목록과 입력 형식 | `GET /wp-json/wp-abilities/v1/abilities`. 쓰기 권한이 없으면 4개만 제공한다. |
| 읽기 | `GET /wp-json/wp-abilities/v1/mcp/{이름}/run`. `input` 값은 URL 인코딩한 JSON이다. 목록·단건·검색·분류는 `list-posts`, `get-post`, `search-posts`, `list-categories`다. |
| 쓰기 | 같은 주소에 `POST`로 `create-post` 또는 `update-post`를 호출한다. JSON의 `input`에 변경할 값만 담고 `X-Econ-Job`에 작업 UUID, 수정 시 `X-Econ-Base`에 현 작업판 번호를 넣는다. |
| MCP | `POST /wp-json/mcp/mcp-adapter-default-server`에서 2025-11-25 JSON 응답 방식으로 초기화하고 `tools/list`, `tools/call`을 사용한다. 이름은 `mcp-get-post` 형식이다. 쓰는 경우 `arguments.request_id`와 수정 시 `arguments.version`을 사용한다. |

## 확인 기준

- 패스키 전용 모드에서만 별도 Bearer 키를 허용한다. 키 발급 계정의 최신 권한과 키의 범위를 모두 만족해야 한다. Origin, 세션 쿠키, 편집실 헤더가 있는 요청은 거절한다. 복원본에는 전용 키를 넣지 않는다.
- 조회는 **작업판** 기준이다. `version`과 `live_version`이 다르면 비공개 수정이 있다. 기존 글에서 `status`를 생략하면 초안을 저장하고 공개판을 유지한다. 명시적 `publish`와 두 발행 권한이 있어야 발행된다. 예약·미완 자동화·사진 또는 보존 블록이 있는 본문 교체는 편집실에서 한다.
- 재시도에는 같은 키·작업 번호·입력·기준판을 유지한다. 다른 입력이나 오래된 판은 409로 중단하고 먼저 다시 조회한다. MCP는 도구 실행 오류를 `isError`로 표시한다. 운영 클라이언트는 인증과 요청 번호를 적용한 후 합성 데이터로 검증한다.
- `tests/dev/check.sh`의 합성 계정과 격리 DB에서 권한 회수, 총계, 중복, 동시 저장, 발행 검사를 실행한다. 운영 인증 정보 입력이나 외부 호출은 없다.

## 관련주

- 별도 `stocks` 권한이 있는 키만 `/wp-json/related-stocks/v1/lookup`, `/themes`와 관련주 메타를 사용한다. 조회에는 `theme_key`, `alias`, `stock_code`, `run_id` 중 하나만 보낸다. 테마 목록은 페이지당 기본 50개, 최대 100개다.
- `meta`의 `_related_stocks_` 접두사 뒤에 `content_type`, `theme_key`, `theme_aliases`, `stock_code`, `run_id`, `version`을 쓴다. 이름은 유니코드 NFKC·소문자·공백을 통일한다. 국내 종목은 6자리이며 맨 앞 0을 지킨다.
- 본문과 메타를 같은 판에 기록한다. 일부만 수정하면 나머지는 유지한다. 작업판·공개판·예약판과 휴지통의 이름·별칭·코드를 예약한다. 중복은 409로 글 전체를 취소한다. DB 잠금이 끝나지 않으면 503을 반환한다.
- 한 문단에 `[tradingview_chart symbol="KRX:000123" name="표시명"]`을 쓴다. 비공개 화면·AMP·피드에는 출처 링크만 넣는다. 공개 후보의 일반판에서만 위젯 코드를 생성한다. 외부 호출 전 사용 조건과 정책을 확인한다.
