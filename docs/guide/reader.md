# 공개 화면 전용 계정 시험

실계정이나 운영 도메인 없이 [복원한 개발 DB](import.md)에서 실행한다. [후보 SQL](../../infra/reader/schema.sql)은 서버 시작 시 실행되는 마이그레이션에서 제외한다.

```bash
site/ops/build.sh
python3 -IB tests/archive/reader_scope.py
python3 -IB tests/archive/https_trial.py --offline "$dump" --projected --stories
```

- 첫 시험은 합성 원고의 임시본·예약·철회·댓글·사진·직원·문의 접근을 구분한다. 추가 권한·누락된 뷰 경계·다른 스키마·기본 쓰기 설정은 시작 단계에서 거부한다.
- 두 번째는 우선 기본 앱 출력을 저장한다. 익명 복사본에만 전용 계정을 적용하고 소켓의 운영체제 계정 매핑과 HTTPS 응답·압축·ETag·파일 범위·사이트맵을 대조한다. `--stories`는 일반·AMP 문서 전체를 양쪽 계정으로 만들어 해시를 비교한다.
- [읽기 실행 파일](../../site/src/bin/public_reader.rs)은 네트워크를 분리한 임시 컨테이너에서만 실행한다. 외부 포트·발행기·편집실·메일·광고 요청은 열지 않는다. SQL 기본 읽기 전용 설정과 별개로 표·열·함수 권한을 검사한다.
- 실제 공개 환경은 계정과 저장 공간, 댓글·문의 접수, 편집자 로그인, 캐시 갱신 및 복구를 함께 검증해야 한다. 화면 비교 통과만으로 외부에 공개하지 않는다.

## Search Console 회귀 시험

`python3 tests/archive/verify_coverage.py "$capture_number"`는 `.local/gsc/`에 보관한 익명 경로와 기존 리디렉션 목적지를 사용한다. 내보낸 원본의 질의 문자열은 AMP 표시만 허용한다. 새 서버의 4280 터널에서 301 한 번으로 도착한 화면의 대표 주소, RSS 파싱, 남겨야 할 404·410과 관리자 경로 차단을 확인한다. 이 시험에는 색인 요청이나 운영 사이트 접근이 없다.
