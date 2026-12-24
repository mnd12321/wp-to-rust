# 이콘밍글 작업 인덱스

[전환 순서](docs/guide/plan.md)를 먼저 읽고, 이번 작업에 필요한 문서만 연다.

| 작업 | 안내 |
|---|---|
| 실행·테스트·배포 | [개발 환경](docs/guide/development.md) |
| 주소·썸네일·중복·보관 | [이미지 이관](docs/guide/images.md) · [사진 복구](docs/guide/library.md) |
| 전체 기사·증분·복원 시험 | [일괄 이관과 복구](docs/guide/import.md) · [추가 글](docs/guide/increment.md) · [누적 이관](docs/guide/continuation.md) |
| 원고·발행·편집·SEO | [기사 규칙](docs/guide/editorial.md) |
| 이관 사진·배치·설명 확인 | [검색 문구·공유 사진](docs/guide/snippets.md) · [검수함](docs/guide/review.md) |
| 패스키·역할·예약 권한 | [편집실 인증](docs/guide/staff.md) |
| 댓글·답글·검토·스팸 | [댓글 이관과 관리](docs/guide/discussion.md) |
| RSS·Atom·제휴·제외·만료 | [피드 관리](docs/guide/feeds.md) |
| 합성 트래픽·동시 편집 | [성능 시험](docs/guide/performance.md) |
| 이전 주소·301·404 확인 | [주소 관리](docs/guide/redirects.md) |
| 응답 시간·오류·예약·메모리 캐시 | [운영 상태](docs/guide/operations.md) |
| 갱신·IndexNow·재시도 | [발행 알림](docs/guide/delivery.md) · [Cloudflare 캐시](docs/guide/cache.md) |
| 사이트맵·유입·안내 | [검색과 구독](docs/guide/discovery.md) · [독자 계정·검색·추천 시험](docs/guide/reader.md) |
| 글 조회·수정·MCP | [편집 도구](docs/guide/abilities.md) |
| n8n·REST·자동 초안·늦은 사진 | [자동 초안](docs/guide/automation.md) |
| 문의·스팸·모의 알림 | [문의함](docs/guide/inquiries.md) |
| 공개 검색·분석·광고·푸시 | [매체 설정](docs/guide/channels.md) |
| 플러그인 기능·검수·전환 | [계획](docs/guide/plan.md) |
| 소유자 전용 실사·복구·결정 이력 | 로컬에 있을 때 `docs/local-index.md` |

- 저장된 자료와 새 비공개 개발 환경을 쓴다. 사용자가 별도 승인한 이관 작업에 한해 기존 서버에서 필요한 공개 자료만 읽는다. 기존 서버의 데이터·설정·코드는 변경하지 않는다.
- `.env`는 파일을 열거나 출력하지 않는다. 실행 환경에 주입된 변수만 쓴다. 자격증명·기사·원본·로그를 커밋하거나 외부에 전송하지 않는다.
- 이미지·기사 URL과 편집 이력을 보존한다. AI 요약·퀴즈·AI FAQ·계산기는 제거한다.
- 실송출, 외부 저장소 쓰기, 유료 자원, DNS 전환은 현재 작업에 포함되지 않는다.
