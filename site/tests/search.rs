use chrono::DateTime;
use econmingle::{
    domain::Document,
    render::{Photos, Story, article, description},
};
use serde_json::{Value, json};

fn example() -> Story {
    let doc: Document = serde_json::from_value(json!({
     "title":"자동차 & 경제 <현장>", "category":"car","slug":"today","author":"편집국",
     "tags":["경기","금리"], "blocks":[{"kind":"paragraph","html":"<b>취재</b> &amp; 분석"}]
    }))
    .unwrap();
    let t = DateTime::parse_from_rfc3339("2025-03-31T21:00:00+09:00")
        .unwrap()
        .to_utc();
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
fn never_cut_an_ordinary_korean_word_in_half() {
    let mut d = example().doc;
    d.blocks[0].html = "가".repeat(157) + " 마지막 문장";
    assert_eq!(description(&d), "가".repeat(157));
    d.blocks[0].html = "가".repeat(200);
    assert_eq!(description(&d).chars().count(), 160);
}
