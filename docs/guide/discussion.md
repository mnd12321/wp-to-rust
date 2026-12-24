# 기사 댓글과 관리

- 공개된 기사의 승인 댓글만 사용한다. 첨부 댓글은 기존 피드와 연결 주소를 별도 대조한다. 사용자 번호, 이메일 열, IP, 브라우저 정보, 비공개·스팸 댓글은 가져오지 않는다. 이름·본문의 연락처 형태는 개발판에서 가린다.
- `python3 tools/transfer/comments.py`로 글별 수·부모·깊이를 대조한다. 부모가 미공개인 답글은 상위 글에 독립적으로 표시한다. 원래 부모 번호는 내부에만 둔다.
- 기사 이관 후 `--target disposable` 또는 `--target vultr`를 붙인다. 대상은 신규 비공개 개발 환경이다. 두 번째 이관에서 추가 0건을 확인한다. 원본이 바뀌면 중단하고 관리자 처리 이력과 증분을 대조한다.
- `python3 tools/transfer/discussion_diff.py YYYYMMDDTHHMMSSZ`로 저장한 공개 댓글 지문을 대조한다. 댓글 수가 같아도 본문·표시명·답글 원래 부모·시각의 변경과 글별 허용 상태를 구별한다. 변경·누락은 자동 삭제하지 않는다. 일치 시 0, 차이가 있으면 1, 잘못된 입력은 2를 반환한다.
- 입력은 `.local/dev/archive/refreshed/<UTC>-discussions.jsonl.gz`에 JSON 한 줄씩 쓴다. 공개 글은 `article, state, total`, 승인 댓글은 `id, article, digest`만 받는다. 지문은 UTF-8로 `댓글번호:글번호:원래부모:UTC시각:이름바이트수:` 다음에 표시명과 본문을 그대로 이어 SHA-256으로 계산한다. UTC 시각은 초 단위에 `Z`로 끝낸다.
- 기존 페이지는 상위 댓글 열 개씩 시간순이다. 답글은 3단계까지 표시한다. 최신순은 다섯 개씩 더 불러온다. 번호·본문·시간·기사 canonical·AMP·RSS는 `python3 tests/archive/verify_comments.py 4280`으로 확인한다.
- [추가 글 이관](continuation.md) 뒤에는 `python3 tests/archive/verify_comments.py 4280 --increment "$capture" "$proof" --comment-rss "$rss"`를 쓴다. 새 승인 댓글을 기존 스레드에 합쳐 모든 댓글 페이지를 대조한다. `--pages-only`와 `--rss-only`로 나눌 수 있다.
- `python3 -IB tests/archive/reply_trial.py`는 임시 DB에 가상의 댓글을 넣어 역순 답글, 이전 이관의 부모, 3단계 깊이, 비공개 부모 거부와 전체 취소·재시도를 시험한다. 기존 글의 추가 승인과 [신규 글의 댓글 0건 조건](continuation.md)을 구별한다.
- `rss-comments-UTC.json`은 해당 이관 폴더에 둔다. 50개 항목을 순서대로 `rss_record`로 변환한 JSON 배열이다. 링크·GUID·공개 표시명·UTC 시각·제목의 SHA-256만 들어간다. 공개 피드의 지문은 수집한 뒤 승인 목록과 대조한다.
- 일반·AMP와 최신순에서 화면에 보이는 글쓴이, 시각, 댓글 본문에 기존 [Comment](https://schema.org/Comment) 마이크로데이터를 붙인다. 공개된 답글은 해당 부모에 연결한다. [Google 안내](https://developers.google.com/search/docs/appearance/structured-data/discussion-forum)에 따라 언론사의 기사는 NewsArticle을 유지하고 댓글 총수는 승인된 전체 수로 계산한다.
- 새 익명 댓글은 검토 후 공개한다. `/desk/comments`에서 승인·보류·스팸·휴지통·복원한다. 상위 댓글이나 기사가 숨겨지면 하위 댓글도 숨긴다. 숨김을 해제해도 별도 스팸 판정을 되돌리지 않는다.
- `ECON_TEST_BROWSER=1 tests/dev/check.sh`는 4281 격리 프로젝트에서 합성 댓글 접수와 관리 화면을 검사한다. 공개 전 역할별 접근 제어와 스팸·요청량 제한, 운영 직전 추가·삭제·승인 변경을 별도 검수한다.

## 접수 권한 분리

[접수 전용 시험](reader.md#댓글과-문의-전용-접수-시험)은 합성 데이터에서 익명 댓글·답글의 사전 검토와 재시도를 검사한다. 요청을 거절할 때 미발행·철회·없는 기사를 구별해 노출하지 않는다.
