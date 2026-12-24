# 사이트맵과 안내 페이지

| 대상 | 원칙 |
|---|---|
| `/sitemap_index.xml` | 검증된 목록만 연결한다. 글은 201개 단위로 나누고 첫 목록에 홈을 둔다. |
| `/news-sitemap.xml` | 원 발행 시각 기준 최근 48시간과 1,000건 단위를 지킨다. 공개 전 글·미래 시각과 임시본은 제외한다. [상위 색인의 수정일](https://developers.google.com/search/docs/crawling-indexing/sitemaps/large-sitemaps)은 뉴스 파일에서 생략한다. 각 기사에는 원 발행일을, 각 XML 응답에는 실제 내용으로 계산한 ETag를 쓴다. |
| `/author-sitemap.xml` | 증빙된 기자 경로와 공개본의 최종 변경일을 사용한다. 로그인 계정과 구별한다. |
| `/page-sitemap.xml` | 홈과 안내 문서 6개를 대조한다. 매체 소개의 본문·사이트맵·공유 이미지별 표기를 보존한다. |
| `/local-sitemap.xml` | `/locations.kml`의 장소·좌표·변경일을 원본과 대조한다. 개발판의 스타일시트는 같은 호스트에서 읽는다. |
| `/video-sitemap.xml` | 원문과 연결한 영상 블록이 현 공개본에 있을 때만 노출한다. 영상 공개일과 기사 날짜를 구분한다. 외부 재생기는 공개 후보에서만 사용한다. 개발용 일반·AMP는 자체 포스터로 대체한다. |
| [구독·제휴](feeds.md) | RSS·Atom·기자·태그·분류·제휴 피드의 원래 경로, 식별자와 순서를 검사한다. 사진 제휴는 설명이 200자 이상인 서로 다른 본문 사진 4개 이상이 필요하다. |

## 기사와 댓글의 검색 표시

- [Google 토론 포럼 지침](https://developers.google.com/search/docs/appearance/structured-data/discussion-forum)에 따라 기사는 `NewsArticle`, 독자 댓글은 `Comment`로 작성한다. `verify_public.py`는 각 기사에 노출한 댓글의 작성자·본문·작성일과 전체 승인 수를 확인한다.
- [Discover 이미지](https://developers.google.com/search/docs/appearance/google-discover)는 대표 사진 원본 규격과 OG·Twitter의 공유용 이미지 규격을 각각 확인한다. 작은 공유 사진이 있는 경우에도 원래 URL을 유지하고 구조화 데이터에는 큰 대표 사진을 쓴다. 편집자가 직접 대표 사진을 바꾸면 두 형식을 함께 갱신한다.

## 기사 검색

- 현재 발행된 판에서 제목·작성자·요약·태그·문단·사진 설명을 찾는다. 하나 또는 두 글자는 NFC로 정규화한 낱글자와 이웃 글자 색인을 쓴다. 그보다 길면 기존 부분 문자열 검색을 쓴다. `%`와 `_`도 문자 그대로 찾는다.
- `python3 tests/archive/verify_search.py 4280`으로 직접 찾은 결과와 일반·AMP의 첫 페이지·마지막 페이지·순서·내비게이션·색인 제외를 대조한다. 임시 DB에는 `4281`을 지정한다. 실제 방문자의 검색어를 쓰지 않는다.

## 대표 사진

- 검색 키워드는 편집자가 입력한 내용을 `keywords` 메타와 `NewsArticle`에 같이 싣는다. 기사의 태그는 `article:tag`에 하나씩 넣고 목록과 피드에서 유지한다. 본문 줄바꿈 앞뒤 단어와 숫자는 붙이지 않는다.
- [원래 검색 설명과 공유 사진](snippets.md)을 발행판과 대조한다. 소셜 미리보기에 별도 사진이 설정된 경우 기사 구조화 데이터의 대표 사진과 구분한다.

- 일반·AMP에서 대표 사진의 JSON-LD URL·식별자·규격을 확인한다. 공유 메타는 기존 Open Graph·Twitter와 대조한다. 대표 사진이 없는 과거 글은 저장한 공유 카드를 기준으로 검사한다. 새로운 사진을 임의 배정하지 않는다.
- 큰 미리보기 허용과 사진 규격은 [Discover](https://developers.google.com/search/docs/appearance/google-discover) 노출을 보장하지 않는다. 공개 전에는 [사진 구도](editorial.md), 본문 연관성, 너무 많은 글자·로고와 외부 접근을 확인한다.

## 기사·목록 공유

- [Google 즐겨찾기](https://developers.google.com/search/docs/appearance/favorites?hl=ko)는 기사 일반·AMP 제목 아래에서 제공한다. 별도 외부 스크립트 없이 독자가 누를 때만 이동한다.
- `verify_publisher.py`로 기존 데스크톱·휴대폰 로고 파일, 하단 13개 분류와 발행사 SNS 2곳을 비교한다. 기자 소개의 공통 로고는 이관한 512px 파일을 사용한다. 기자 개인 사진과 구별한다.
- 기사와 안내는 원래 WordPress 번호의 `/?p=번호`를 짧은 주소로 쓴다. 기존 `/?page_id=번호`와 AMP도 최종 경로로 연결한다. 임시글·내려간 글은 노출하지 않는다.
- 일반·AMP의 공유 작성자는 서명과 일치시킨다. 읽을 시간은 공개 본문·사진 설명·출처에서 연속된 글자를 세고 200개당 1분으로 다시 계산한다. 숫자·로마 숫자·비활성 광고 코드·HTML 표기·제거한 AI 문구를 단어로 세지 않는다. 옛 추정치와 차이가 날 수 있다.
- `tests/archive/verify_public.py`로 기사별 공유 태그·구독 경로를, `tests/archive/verify_lists.py`로 분류·태그·기자별 공개 건수·페이지 연결을 확인한다.
- `python3 -IB tests/archive/verify_lists.py --target vultr --resume`은 일반·AMP 목록 약 1천 건마다 통과한 수와 지문만 Mac에 남긴다. 끊기면 같은 명령으로 다시 실행한다. 실행 빌드·공개 세대·검사 코드·전체 요청과 기대값이 달라지면 처음부터 읽고 성공하면 중간 기록을 지운다. `--sample`은 별도다.

## 검증

- `python3 tools/transfer/publisher.py`로 보관한 33개 페이지의 발행사·대표 연락처·소재지·공식 계정과 로고를 비교한다. 512×512 로고 이관 후 `--target vultr`로 적용한다. `python3 tests/archive/verify_publisher.py`로 실제 파일, 홈, 안내와 기자 연결을 검사한다. 기자 개인 연락처·로그인 정보는 포함하지 않는다.
- 공개 일반·AMP 페이지의 [사이트 아이콘](https://developers.google.com/search/docs/appearance/favicon-in-search) 32·192px, Apple 180px, Windows 270px와 `/favicon.ico`의 기존 302를 확인한다. 위 발행사 검사에서 33개 원본과 그림 크기·해시·조건부 응답을 비교한다. 개발용 탭은 자체 아이콘을 유지한다.
- 원본 증빙이 있는 환경에서 `python3 tools/transfer/info.py`로 공개된 안내 문서와 지도·이미지를 대조한다. 원본 HTML에서 허용한 요소와 메타데이터만 추출한다.
- 해당 사진을 먼저 등록하고 `--target disposable`로 검증한다. 승인된 비공개 개발 대상은 `--target vultr`다. 재실행 시 기존 행과 충돌하면 전체 묶음을 중단한다.
- `python3 tests/archive/verify_info.py disposable`로 본문·제목·메타·예전 주소·미디어·지도·AMP를 확인한다. `tests/dev/check.sh`는 합성 자료로 경계 조건과 충돌을 검사한다.
- `python3 tools/transfer/videos.py`로 원본 블록·포스터·재생 주소와 MP4 해시를 검사한다. `ffprobe`가 필요하다. 해당 기사와 사진을 등록한 뒤에만 대상에 반영한다. `python3 tests/archive/verify_videos.py disposable`로 XML, 구조화 데이터, AMP와 실제 재생 구간을 검증한다.
- `tests/dev/news_check.py`로 기사 만료·철회와 1,000편 경계에서 뉴스 파일별 200·304 및 색인 구성을 검증한다. XML 원문에는 운영 도메인을 유지하고 [XSLT를 지원하지 않는 브라우저](https://developer.chrome.com/docs/web-platform/deprecating-xslt)에서도 읽을 수 있게 로컬 CSS를 적용한다. 기존 XSL 주소도 유지한다.
- 전체 자료를 넣고 `python3 tests/archive/verify_index.py 4280`으로 저장된 두 인덱스와 57개 하위 주소, XML 형식과 이름공간, UTC, 응답 헤더와 범위 밖 주소를 대조한다. 홈은 첫 글 목록과 페이지 목록에서 각각 한 번 포함한다.
- 정식 XML 규격도 확인하려면 [색인](https://www.sitemaps.org/schemas/sitemap/0.9/siteindex.xsd)·[사이트맵](https://www.sitemaps.org/schemas/sitemap/0.9/sitemap.xsd)·[뉴스](https://www.google.com/schemas/sitemap-news/0.9/sitemap-news.xsd)·[이미지](https://www.google.com/schemas/sitemap-image/1.1/sitemap-image.xsd)·[동영상](https://www.google.com/schemas/sitemap-video/1.1/sitemap-video.xsd) XSD 원본을 한 폴더에 저장하고 위 명령에 `--schemas "$folder"`를 붙인다. [체크섬](../../tests/archive/sitemap_schema.py)을 대조한 뒤 `xmllint --nonet`으로 본문을 검사한다. 검사기에 사이트 데이터를 업로드하지 않는다.
- [뉴스가 0건](https://developers.google.com/search/docs/crawling-indexing/sitemaps/news-sitemap)이면 첫 뉴스 파일만 빈 목록을 허용한다. 파일당 1,000편씩 나누고 원 발행 시각·번호 내림차순으로 주소, 날짜, 분할 위치를 대조한다. 영상은 썸네일·제목·설명부터 규격 순서로 출력한다. 저장된 원본의 필드만 재배열하고 새 XML의 순서와 값, 반복 태그·속성을 그대로 대조한다.
- `python3 tests/archive/verify_landings.py 4280`으로 보관한 Search Console 검색·디스커버 유입 행과 반대쪽 일반·AMP 문서를 신규 터널에서 재생한다. 홈과 기자·안내 경로도 포함한다. 주소, 기사 제목, canonical과 AMP 연결을 대조한다. 실제 노출이나 Google 재수집을 뜻하지 않는다.
- `python3 tests/archive/verify_links.py 4280`으로 본문의 내부 목적지·분류 변경·댓글 및 본문 앵커를 확인한다. 원문에 섞인 관리 동작은 재생하지 않는다. 편집 API의 현재·최초 버전에서도 해당 링크의 실행 정보를 숨긴다.
- [문의함](inquiries.md)은 예시 접수와 모의 알림만 사용한다. 실제 개인정보를 입력하지 않는다. 제휴 수신과 공개 색인 결과는 별도 검수 대상이다.
