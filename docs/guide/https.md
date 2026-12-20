# 격리된 HTTPS 전환 시험

[비공개 복원 시험](import.md)을 통과한 덤프와 로컬 검증 기록을 사용한다. 배포 스위치는 없다. DNS·시스템 인증서·실계정·운영 설정을 바꾸지 않는다.

```sh
set -eu
umask 077
site/ops/build.sh
site/ops/cargo.sh build --locked --offline --example tls_reader -j 2
python3 -IB tests/archive/https_trial.py --offline "$dump"
```

- `dump`는 로컬에서 검증한 파일명이다. [Chrome 격리 시험](channels.md)과 같은 Node 포함 이미지, PostgreSQL 17과 Caddy 2.10 컨테이너가 로컬에 있어야 한다. 공개 포트나 시스템 신뢰 저장소를 사용하지 않는다.
- 원본 사본은 앱 로그인 금지 상태다. 복원 자료·시퀀스·사진 목록 검증 후 별도 DB에 읽기용 표만 복제한다. 사진은 영수증에서 골라 재검증한다. 직원·인증·문의·알림 테이블은 빈 상태다. 임시 원본은 읽기 전용이며 GET과 HEAD만 허용한다.
- [시험 전용 프로그램](../../site/examples/tls_reader.rs)은 네트워크가 차단된 컨테이너의 루프백에서만 5분간 동작한다. [Caddy 설정](../../tests/archive/Caddyfile.trial)의 임시 CA 공개 인증서만 클라이언트에 넘긴다. SNI·호스트·인증서 체인을 검증한다. 정상·오류 응답 모두 원래 상태와 헤더를 대조한다.
- HTTP/1.1·HTTP/2별로 일반·AMP·기자·홈·이전 주소·비공개 경로와 전체 하위 XML·스타일·피드, 판매자 파일, 이미지 표본 등을 확인한다. 본문을 직접 생성한 응답과 대조한다. gzip은 복원 후 비교하고 조건부 요청에는 [ETag와 Vary](https://www.rfc-editor.org/rfc/rfc9110.html#section-15.4.5)를 확인한다.
- [Caddy 응답 헤더](https://caddyserver.com/docs/caddyfile/directives/header)에서 원래 Vary가 없으면 Accept-Encoding을 기본값으로 둔다. 새 협상 항목이 생기면 함께 보존한다. 전환 전에 실제 인증서·엣지·압축·기기별 결과와 [캐시 경계](cache.md)를 다시 확인한다. 이 내부 시험용 CA와 포트는 운영에 쓰지 않는다.
