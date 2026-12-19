# 기사 댓글과 관리

- 공개된 기사의 승인 댓글만 사용한다. 첨부 댓글은 기존 피드와 연결 주소를 별도 대조한다. 사용자 번호, 이메일 열, IP, 브라우저 정보, 비공개·스팸 댓글은 가져오지 않는다. 이름·본문의 연락처 형태는 개발판에서 가린다.
- `python3 tools/transfer/comments.py`로 글별 수·부모·깊이를 대조한다. 부모가 미공개인 답글은 상위 글에 독립적으로 표시한다. 원래 부모 번호는 내부에만 둔다.
- 기사 이관 후 `--target disposable` 또는 `--target vultr`를 붙인다. 대상은 신규 비공개 개발 환경이다. 두 번째 이관에서 추가 0건을 확인한다. 원본이 바뀌면 중단하고 관리자 처리 이력과 증분을 대조한다.
- 기존 페이지는 상위 댓글 열 개씩 시간순이다. 답글은 3단계까지 표시한다. 최신순은 다섯 개씩 더 불러온다. 번호·본문·시간·기사 canonical·AMP·RSS는 `python3 tests/archive/verify_comments.py 4280`으로 확인한다.
- 일반·AMP와 최신순에서 화면에 보이는 글쓴이, 시각, 댓글 본문에 기존 [Comment](https://schema.org/Comment) 마이크로데이터를 붙인다. 공개된 답글은 해당 부모에 연결한다. [Google 안내](https://developers.google.com/search/docs/appearance/structured-data/discussion-forum)에 따라 언론사의 기사는 NewsArticle을 유지하고 댓글 총수는 승인된 전체 수로 계산한다.
- 새 익명 댓글은 검토 후 공개한다. `/desk/comments`에서 승인·보류·스팸·휴지통·복원한다. 상위 댓글이나 기사가 숨겨지면 하위 댓글도 숨긴다. 숨김을 해제해도 별도 스팸 판정을 되돌리지 않는다.
- `ECON_TEST_BROWSER=1 tests/dev/check.sh`는 4281 격리 프로젝트에서 합성 댓글 접수와 관리 화면을 검사한다. 공개 전 역할별 접근 제어와 스팸·요청량 제한, 운영 직전 추가·삭제·승인 변경을 별도 검수한다.
