# 이콘밍글 Rust 전환

한국어 뉴스 사이트와 편집실을 같은 Rust 서비스에서 운영하기 위한 **비공개 검증용 구현**이다. 기사와 이미지의 기존 주소를 보존하면서 편집·즉시 발행·예약 발행을 한 번에 이전한다.

[개발 및 테스트](docs/guide/development.md) · [사진 이관](docs/guide/images.md) · [검색 및 편집](docs/guide/editorial.md) · [검색 공개·광고](docs/guide/channels.md) · [전환 계획](docs/guide/plan.md) · [작업 인덱스](AGENTS.md)

| 영역 | 코드 |
|---|---|
| 서버 렌더링, AMP, 피드, 사이트맵 | [Rust · Axum](site/src) |
| Gutenberg 편집실과 미디어 보관함 | [편집기](site/ui) |
| 글 판본, 예약, 주소, 파일 무결성 | [PostgreSQL](site/migrations) |
| 오프라인 본문 변환, 이미지 중복 제거 | [블록](tools/blocks) · [이관](tools/transfer) |
| 격리된 발행·장애 복구 시험 | [통합 테스트](tests/dev/check.sh) |

개발 서버는 루프백으로만 열리고 검색 색인과 캐시를 차단한다. 접근 설정이 있는 소유자는 `infra/vultr/tunnel.sh`를 실행해 [뉴스 홈](http://127.0.0.1:4280/)과 [편집실](http://127.0.0.1:4280/desk)을 확인할 수 있다. 공개 배포와 운영 전환은 별도의 검수 단계다.

저장소에는 실제 기사·사진, 비공개 실사, 운영 데이터베이스, 개인별 접속 설정을 포함하지 않는다. 샘플 없이도 [합성 데이터 시험](docs/guide/development.md)을 재현할 수 있다.
