use econmingle::{
    domain::Document,
    render::{Photos, Story, article, description},
};
use jiff::Timestamp;
use serde_json::{Value, json};

fn example() -> Story {
    let doc: Document = serde_json::from_value(json!({
     "title":"자동차 & 경제 <현장>", "category":"car","slug":"today","author":"편집국",
     "tags":["경기","금리"], "blocks":[{"kind":"paragraph","html":"<b>취재</b> &amp; 분석"}]
    }))
    .unwrap();
    let t = "2025-03-31T21:00:00+09:00".parse::<Timestamp>().unwrap();
    Story {
        id: 10,
        doc,
        path: "/car/today/".into(),
        published: t,
        updated: t,
    }
}
#[test]
fn exact_title_and_social_image_contract() {
    let story = example();
    let origin = "https://econmingle.com/car/today/";
    for amp in [false, true] {
        let html = article(&story, &Photos::new(), amp, false);
        let plain = "자동차 &amp; 경제 &lt;현장&gt;";
        assert!(html.contains(&format!("<title>{plain}</title>")));
        for key in ["og:title", "twitter:title"] {
            assert!(html.contains(&format!(r#""{key}" content="{plain}""#)));
        }
        assert!(html.contains(r#"property="og:image:height" content="630""#));
        assert!(html.contains("이콘밍글-설명.jpg"));
        assert!(html.contains(r#"property="article:tag" content="금리""#));
        let fragments = html
            .split(r#"<script type="application/ld+json">"#)
            .skip(1)
            .map(|s| serde_json::from_str::<Value>(s.split("</script>").next().unwrap()).unwrap())
            .collect::<Vec<_>>();
        let item = &fragments[0];
        assert_eq!(item["@id"], format!("{origin}#richSnippet"));
        assert_eq!(item["mainEntityOfPage"]["@id"], format!("{origin}#webpage"));
        assert_eq!(item["mainEntityOfPage"]["url"], origin);
        assert_eq!(item["image"]["width"], 1200);
        assert_eq!(item["datePublished"], "2025-03-31T21:00:00+09:00");
        assert!(fragments.iter().any(|s| s["@type"] == "BreadcrumbList"));
    }
}
#[test]
fn metadata_uses_retained_text_and_respects_explicit_values() {
    let mut story = example();
    let d = &mut story.doc;
    for value in ["", "  %excerpt%", "%excerpt% %excerpt%"] {
        d.seo_description = value.to_string();
        assert_eq!(description(d), "취재 & 분석");
    }
    d.excerpt = "수동 발췌".into();
    assert_eq!(description(d), "수동 발췌");
    d.seo_description = "검토한 설명".into();
    assert_eq!(description(d), "검토한 설명");
    d.seo_title = "기존 별도 제목".into();
    let html = article(&story, &Photos::new(), false, false);
    assert!(html.contains("<title>기존 별도 제목</title>"));
    assert!(html.contains("<h1>자동차 &amp; 경제 &lt;현장&gt;</h1>"));
}
#[test]
fn focus_snippet_uses_visible_text_and_preserves_explicit_metadata() {
    let mut d: Document = serde_json::from_value(json!({
        "title":"새 교통망","category":"car","slug":"infrastructure","focus":"  수도권 GTX, 서울",
        "blocks":[{"kind":"paragraph","html":"<a href=\"https://example.org/GTX\">서울</a> 교통망이 바뀝니다."},
                  {"kind":"heading","html":"수도권 GTX 승객"},
                  {"kind":"paragraph","html":"<b>수도권</b> gtx가 &amp; 환승 구간을 발표했습니다."},
                  {"kind":"paragraph","html":"수도권 GTX 추가 내용"}]
    })).unwrap();
    d.prepare(false).unwrap();
    assert_eq!(description(&d), "수도권 gtx가 & 환승 구간을 발표했습니다.");
    d.focus = ".* , 수도권 GTX".into();
    assert_eq!(description(&d), "서울 교통망이 바뀝니다.");
    d.focus = "GTX".into();
    assert_eq!(description(&d), "수도권 gtx가 & 환승 구간을 발표했습니다.");
    d.excerpt = "보존한\r\n\r\n발췌".into();
    assert_eq!(description(&d), "보존한 발췌");
    d.seo_description = "  직접\n\n쓴  2%~3.5% 설명  ".into();
    assert_eq!(description(&d), "직접 쓴 2%~3.5% 설명");
    assert!(d.seo_description.contains("\n\n"));
}

#[test]
fn structured_headlines_and_all_sections_preserve_legacy_semantics() {
    let mut s = example();
    s.doc.title = "기획\u{0008}보도\u{001d} 오늘\u{001f}도".into();
    s.doc.categories = vec!["car".into(), "economy".into()];
    for brand in [false, true] {
        s.doc.seo_title = if brand {
            format!("{} - 이콘밍글", s.doc.title)
        } else {
            "별도 검색 제목".into()
        };
        for amp in [false, true] {
            let page = article(&s, &Photos::new(), amp, false);
            let raw = page
                .split(r#"<script type="application/ld+json">"#)
                .nth(1)
                .unwrap();
            let story: Value =
                serde_json::from_str(raw.split("</script>").next().unwrap()).unwrap();
            let expected = if brand {
                "기획보도 오늘도 - 이콘밍글"
            } else {
                "기획보도 오늘도"
            };
            assert_eq!(story["headline"], expected);
            assert_eq!(story["name"], expected);
            assert_eq!(story["articleSection"], "경제, 자동차");
            assert!(page.contains(r#"property="article:section" content="자동차""#));
        }
    }
}

#[test]
fn preserve_editor_keywords_and_independent_article_tags() {
    let mut story = example();
    for amp in [false, true] {
        for focus in ["자동차 & 반도체,서울", "", "   "] {
            story.doc.focus = focus.to_owned();
            let html = article(&story, &Photos::new(), amp, false);
            let graph = html
                .split(r#"<script type="application/ld+json">"#)
                .nth(1)
                .unwrap();
            let item: Value =
                serde_json::from_str(graph.split("</script>").next().unwrap()).unwrap();
            assert!(html.contains(r#"<meta property="article:tag" content="경기">"#));
            assert!(html.contains(r#"<meta property="article:tag" content="금리">"#));
            if focus.trim().is_empty() {
                assert!(!html.contains(r#"name="keywords""#));
                assert!(item.get("keywords").is_none());
            } else {
                assert_eq!(item["keywords"], focus);
                assert!(html.contains(r#"name="keywords" content="자동차 &amp; 반도체,서울""#));
            }
        }
    }
}

#[test]
fn manual_description_keeps_explicit_nonbreaking_spaces_across_lines() {
    let mut d = example().doc;
    d.seo_description = "  수동 설명\u{a0}\n둘째 줄\u{a0} ".into();
    assert_eq!(description(&d), "수동 설명\u{a0} 둘째 줄\u{a0}");
    d.seo_description = "\u{a0}".into();
    d.excerpt = " \u{a0}직접 지정한 발췌문 ".into();
    assert_eq!(description(&d), "\u{a0}직접 지정한 발췌문");
}

#[test]
fn a_line_break_must_not_join_words_or_numbers_in_search_descriptions() {
    let mut d = example().doc;
    for br in ["<br>", "<br/><br/>", "<BR />", "<br class='break'>"] {
        d.blocks[0].html = format!("12{br}34 그리고 다음{br}문장");
        assert_eq!(description(&d), "12 34 그리고 다음 문장");
    }
    d.blocks[0].html = "한글&lt;br&gt;예문 <strong>자동</strong>차".into();
    assert_eq!(description(&d), "한글<br>예문 자동차");
}

#[test]
fn never_cut_an_ordinary_korean_word_in_half() {
    let mut d = example().doc;
    d.blocks[0].html = "가".repeat(157) + " 마지막 문장";
    assert_eq!(description(&d), "가".repeat(157));
    d.blocks[0].html = "가".repeat(200);
    assert_eq!(description(&d).chars().count(), 160);
}

#[test]
fn article_outline_follows_headings_without_modifying_other_stories() {
    use econmingle::render::body;
    let mut doc: Document = serde_json::from_value(
        json!({"title":"목차 예시","category":"car","slug":"fixture",
       "blocks":[{"kind":"toc"},{"kind":"paragraph","html":"입력"},
        {"kind":"heading","level":2,"html":"<strong>가격</strong> &amp; 제원"},
        {"kind":"heading","level":3,"html":"<a href=\"https://example.org\">추가 사항</a>"},
        {"kind":"heading","level":2,"html":"가격 &amp; 제원"},
        {"kind":"heading","level":3,"html":"<br>"}]}),
    )
    .unwrap();
    doc.prepare(true).unwrap();
    let photos = Photos::new();
    let ordinary = body(&doc, &photos, false, false);
    let amp = body(&doc, &photos, true, false);
    assert_eq!(ordinary, amp);
    let nav = ordinary.split("</nav>").next().unwrap();
    assert!(nav.starts_with(r#"<nav class="article-toc" aria-label="이 기사 목차">"#));
    assert_eq!(nav.matches("<a ").count(), 3);
    assert_eq!(nav.matches("가격 &amp; 제원").count(), 2);
    assert!(nav.contains("추가 사항") && !nav.contains("https://") && !nav.contains("<strong>"));
    let mut targets = std::collections::HashSet::new();
    for link in nav.split("href=\"#").skip(1) {
        let anchor = link.split('"').next().unwrap();
        assert!(anchor.starts_with("section-") && targets.insert(anchor.to_string()));
        assert_eq!(ordinary.matches(&format!("id=\"{anchor}\"")).count(), 1);
    }
    assert_eq!(targets.len(), 3);
    let feed = body(&doc, &photos, false, true);
    assert_eq!(
        feed.matches("href=\"https://econmingle.com/car/fixture/#section-")
            .count(),
        3
    );
    let toc = doc.blocks.remove(0);
    assert!(!body(&doc, &photos, false, false).contains("section-"));
    doc.blocks = vec![toc.clone()];
    assert!(doc.prepare(true).is_err());
    assert!(doc.prepare(false).is_ok());
    assert!(body(&doc, &photos, false, false).is_empty());
    doc.blocks.push(toc);
    assert!(doc.prepare(false).is_err());
}

#[test]
fn discoverable_feeds_shortlinks_and_reading_time_use_current_visible_copy() {
    let mut story = example();
    story.doc.author = "강 & 박 <기자>".into();
    for (count, label) in [(199, "1분 미만"), (200, "1분"), (399, "1분"), (400, "2분")] {
        story.doc.blocks[0].html = format!(
            r#"<a href="https://example.com/">0123</a> Ⅱ ② ½ {}"#,
            "한글 123 ".repeat(count)
        );
        for amp in [false, true] {
            let html = article(&story, &Photos::new(), amp, false);
            for tag in [
                r#"<link rel="shortlink" href="https://econmingle.com/?p=10">"#,
                r#"href="https://econmingle.com/comments/feed/""#,
                r#"href="https://econmingle.com/car/today/feed/""#,
                r##"name="theme-color" content="#0b2536""##,
                r#"name="twitter:site" content="@econmingle""#,
                r#"name="twitter:creator" content="@econmingle""#,
                r#"name="twitter:data1" content="강 &amp; 박 &lt;기자&gt;""#,
                &format!(r#"name="twitter:data2" content="{label}""#),
            ] {
                assert_eq!(html.matches(tag).count(), 1, "{tag}");
            }
        }
    }
}
