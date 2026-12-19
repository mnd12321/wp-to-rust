use econmingle::domain::{Document, article_path, clean_html, schedule_time};
use jiff::Timestamp;
use serde_json::json;
fn doc(v: serde_json::Value) -> Document {
    serde_json::from_value(v).expect("test input")
}

#[test]
fn copied_toolbar_links_are_inert_in_both_block_types() {
    let source = r#"<a href="https://econmingle.com/wp-admin/post.php?post=7&amp;action=clear-breeze-cache&amp;_wpnonce=test">여기</a> <a href="/wp-%61dmin/post.php">문구</a> <a href="https://econmingle.com/car/example/#more-7">다음</a>"#;
    for clean in [clean_html, econmingle::domain::clean_preserved] {
        let out = clean(source);
        assert_eq!(out.matches("href=").count(), 1);
        assert!(out.contains("여기") && out.contains("문구") && out.contains("example/#more-7"));
        assert!(
            !out.contains("post.php")
                && !out.contains("_wpnonce")
                && !out.contains("clear-breeze-cache")
        );
        assert_eq!(clean(&out), out);
    }
}

#[test]
fn article_categories_allow_a_secondary_headline() {
    let mut d = doc(json!({"category":"biz","categories":["headline"]}));
    assert!(d.prepare(false).is_ok());
    assert_eq!(d.categories, ["biz", "headline"]);
}
#[test]
fn preserved_data_table_has_no_scripting_surface() {
    let source = "<table onclick=\"x()\"><caption>성과</caption><tbody><tr><th>연령</th><td>153</td></tr></tbody></table><script>evil</script><iframe src='https://example.com'></iframe>";
    let mut d = doc(json!({"blocks":[{"kind":"legacy","sourceKey":"a".repeat(64),"html":source}]}));
    d.prepare(false).unwrap();
    let out = &d.blocks[0].html;
    assert!(out.contains("<table>") && out.contains("<td>153</td>"));
    for marker in ["script", "evil", "onclick", "iframe", "example.com"] {
        assert!(!out.contains(marker))
    }
    let first = out.clone();
    d.prepare(false).unwrap();
    assert_eq!(first, d.blocks[0].html)
}
#[test]
fn draft_is_allowed_to_be_incomplete_but_publication_requires_content() {
    let mut blank = doc(json!({}));
    assert!(blank.prepare(false).is_ok());
    assert!(blank.prepare(true).is_err());
    let mut good = doc(
        json!({"title":"  서울 경제 전망  ","slug":"서울-경제","category":"economy","blocks":[{"kind":"paragraph","html":"경기 <strong>변화</strong>"}]}),
    );
    good.prepare(true).unwrap();
    assert_eq!(good.title, "서울 경제 전망");
    assert_eq!(
        good.path(),
        "/economy/%ec%84%9c%ec%9a%b8-%ea%b2%bd%ec%a0%9c/"
    );
}
#[test]
fn preserve_original_url_escape_and_block_unknown_paths() {
    assert_eq!(
        article_path("car", "EV-%ec%84%9c").unwrap(),
        "/car/EV-%ec%84%9c/"
    );
    for bad in [
        "x/other", "%2f", "%252f", "..", ".", "x y", "x?amp=1", "a#b", "%FF", "a\nb",
    ] {
        assert!(article_path("car", bad).is_err(), "{bad}");
    }
    assert!(article_path("../admin", "foo").is_err());
}
#[test]
fn format_is_retained_but_untrusted_elements_are_excluded() {
    let result = clean_html(
        r#"<strong>제목</strong><script>run()</script><a href="javascript:bad()">링크</a><img src="bad"><span onclick="bad()">본문</span>"#,
    );
    assert!(result.contains("<strong>제목</strong>"));
    for x in ["run()", "<script", "bad()", "<img", "onclick"] {
        assert!(!result.contains(x), "{result}")
    }
}
#[test]
fn retired_markers_are_rejected_including_revisions_but_regular_words_remain() {
    for text in [
        "[aifaq_calculator slug=\"car-cost-calculator\"]",
        "<!-- wp:ai-faq-generator/quiz-block -->",
        "<div class=\"ai-faq-box\">FAQ</div>",
        "<span class=\"ai-chatbot-box\">질문</span>",
    ] {
        let mut d = doc(json!({"blocks":[{"kind":"paragraph","html":text}]}));
        assert!(d.prepare(false).is_err());
    }
    let mut d = doc(json!({"blocks":[{"kind":"paragraph","html":"퀴즈, 계산기, 일반 FAQ 기사"}]}));
    d.prepare(false).unwrap();
}
#[test]
fn deduplicates_terms_preserving_order_and_requires_media() {
    let mut d = doc(
        json!({"tags":[" 물가","환율","물가 "],"blocks":[{"kind":"image","asset":5},{"kind":"image","asset":3}],"featured":5}),
    );
    d.prepare(false).unwrap();
    assert_eq!(d.tags, vec!["물가", "환율"]);
    assert_eq!(d.media_ids(), vec![3, 5]);
    let mut bad = doc(json!({"blocks":[{"kind":"image"}]}));
    assert!(bad.prepare(false).is_err());
}
#[test]
fn kst_wire_dates_preserve_leap_days_and_truncate_fractional_seconds() {
    let now = "2028-02-28T14:59:59.999999Z".parse().unwrap();
    let leap = schedule_time("2028-02-29T00:00", now).unwrap();
    assert_eq!(econmingle::render::iso(now), "2028-02-28T23:59:59+09:00");
    assert_eq!(econmingle::render::iso(leap), "2028-02-29T00:00:00+09:00");
    assert_eq!(econmingle::render::date(leap), "2028.02.29 00:00");
    assert_eq!(serde_json::to_value(leap).unwrap(), "2028-02-28T15:00:00Z");
    for input in [
        "2029-02-29T12:00",
        "2028-04-31T00:00",
        "2028-02-29T24:00",
        "2028-12-31T00:00+09:00",
        "2028-03-03T23:59:00",
    ] {
        assert!(schedule_time(input, now).is_err());
    }
}
#[test]
fn kst_scheduling_checks_time_and_rejects_past() {
    let now = "2026-12-19T08:00:00Z".parse::<Timestamp>().unwrap();
    assert_eq!(
        schedule_time("2026-12-20T09:00", now).unwrap().to_string(),
        "2026-12-20T00:00:00Z"
    );
    assert!(schedule_time("2026-12-19T17:00", now).is_err());
    assert!(schedule_time("2026-12-20T09:00Z", now).is_err());
}
#[test]
fn legacy_heading_and_selected_image_size_survive_reopening() {
    let path = "/wp-content/uploads/2025/12/seoul-1024x640.png";
    let mut d = doc(
        json!({"blocks":[{"kind":"heading","level":5,"html":"과거 문서"},{"kind":"image","asset":4,"variant":path}]}),
    );
    d.prepare(false).unwrap();
    assert_eq!(d.blocks[0].level, 5);
    assert_eq!(d.blocks[1].variant.as_deref(), Some(path));
    for bad in [
        "https://example.com/unsafe",
        "/wp-content/uploads/../x.png",
        "/wp-content/uploads/x.png?secret=123",
    ] {
        d.blocks[1].variant = Some(bad.into());
        assert!(d.prepare(false).is_err());
    }
}
