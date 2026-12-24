use jiff::Timestamp;
use serde::{Deserialize, Serialize};
use std::collections::{BTreeSet, HashSet};
use std::fmt::Write;
use std::sync::LazyLock;

pub type Check<T> = Result<T, &'static str>;
pub const SECTIONS: &[(&str, &str)] = &[
    ("economy", "경제"),
    ("car", "자동차"),
    ("realestate", "부동산"),
    ("society", "사회"),
    ("military", "밀리터리"),
    ("news", "뉴스"),
    ("finance", "금융"),
    ("international", "국제"),
    ("entertainment", "연예"),
    ("biz", "비즈"),
    ("headline", "헤드라인"),
    ("ai", "AI"),
    ("uncategorized", "Uncategorized"),
];
pub fn section(code: &str) -> Option<&'static str> {
    SECTIONS
        .iter()
        .find_map(|(slug, title)| (*slug == code).then_some(*title))
}
static INLINE: LazyLock<ammonia::Builder<'static>> = LazyLock::new(|| sanitizer(false));
static PRESERVED: LazyLock<ammonia::Builder<'static>> = LazyLock::new(|| sanitizer(true));
// Imported HTML can contain links copied from a WordPress toolbar.
// Preserve their visible text, never the action or its query string.
pub(crate) fn has_editor_link(value: &str) -> bool {
    let v = percent_encoding::percent_decode_str(value)
        .decode_utf8_lossy()
        .to_ascii_lowercase();
    v.contains("/wp-admin/") || v.contains("_wpnonce=") || v.contains("action=clear-breeze-cache")
}

fn sanitizer(legacy: bool) -> ammonia::Builder<'static> {
    let mut config = ammonia::Builder::default();
    config
        .tags(
            [
                "b", "i", "em", "strong", "s", "a", "code", "br", "sup", "sub", "u", "mark", "del",
            ]
            .into_iter()
            .collect(),
        )
        .url_schemes(["https", "http", "mailto"].into_iter().collect())
        .attribute_filter(|tag, attr, value| {
            if tag == "a" && attr == "href" && has_editor_link(value) {
                None
            } else {
                Some(std::borrow::Cow::Borrowed(value))
            }
        })
        .generic_attributes(HashSet::new())
        .link_rel(Some("noopener noreferrer"));
    if legacy {
        config.add_tags([
            "p",
            "ul",
            "ol",
            "li",
            "blockquote",
            "cite",
            "figure",
            "figcaption",
            "table",
            "caption",
            "thead",
            "tbody",
            "tfoot",
            "tr",
            "td",
            "th",
            "h1",
            "h2",
            "h3",
            "h4",
            "h5",
            "h6",
        ]);
        config
            .add_tag_attributes("th", ["colspan", "rowspan", "scope"])
            .add_tag_attributes("td", ["colspan", "rowspan"]);
    }
    config
}
static PLAIN: LazyLock<ammonia::Builder<'static>> = LazyLock::new(ammonia::Builder::empty);
// HTML fragments still go through the sanitizer. For ordinary text avoid
// building a DOM unless parsing or serialization could change its bytes.
fn cleaned(html: &str, sanitizer: &LazyLock<ammonia::Builder<'static>>) -> String {
    if !html.contains(['<', '>', '&', '\0', '\r', '\u{00a0}']) {
        return html.to_owned();
    }
    sanitizer.clean(html).to_string()
}
pub fn clean_preserved(html: &str) -> String {
    cleaned(html, &PRESERVED)
}
pub fn clean_html(html: &str) -> String {
    cleaned(html, &INLINE)
}
pub fn plain(html: &str) -> String {
    cleaned(html, &PLAIN)
}
pub fn escape(text: &str) -> String {
    text.replace('&', "&amp;")
        .replace('<', "&lt;")
        .replace('>', "&gt;")
        .replace('"', "&quot;")
        .replace('\'', "&#39;")
}
// WordPress and the editor use the same fixed Korean offset. Keep absolute
// instants in Postgres, and convert to local wall time only at the boundary.
pub const KST: jiff::tz::Offset = jiff::tz::offset(9);
pub fn kst(at: Timestamp) -> jiff::civil::DateTime {
    KST.to_datetime(at)
}
// The archive accepts RFC 3339 with explicit seconds and a numeric offset or Z.
// Timestamp also understands named zones and short dates, which are not wire formats here.
pub(crate) fn rfc3339(value: &str) -> bool {
    let raw = value.as_bytes();
    if raw.len() < 20
        || !value.is_ascii()
        || raw[4] != b'-'
        || raw[7] != b'-'
        || !matches!(raw[10], b'T' | b't' | b' ')
        || raw[13] != b':'
        || raw[16] != b':'
    {
        return false;
    }
    let tail = if matches!(raw.last(), Some(b'Z' | b'z')) {
        raw.len() - 1
    } else if raw.len() >= 25
        && matches!(raw[raw.len() - 6], b'+' | b'-')
        && raw[raw.len() - 3] == b':'
    {
        raw.len() - 6
    } else {
        return false;
    };
    (tail == 19 || (tail > 20 && raw[19] == b'.' && raw[20..tail].iter().all(u8::is_ascii_digit)))
        && value.parse::<Timestamp>().is_ok()
}

#[test]
fn timestamp_metadata_needs_seconds_and_an_explicit_offset() {
    for at in [
        "2026-12-20T03:00:00+09:00",
        "2026-12-19T18:00:00.123456Z",
        "2026-12-20 03:00:00+09:00",
    ] {
        assert!(rfc3339(at));
    }
    for at in [
        "",
        "2026-12-20",
        "2026-12-20T18:00Z",
        "2026-02-29T18:00:00Z",
        "2026-12-20T03:00:00",
        "2026-12-20T03:00:00+0900",
        "2026-12-20T03:00:00+09:00[Asia/Seoul]",
    ] {
        assert!(!rfc3339(at));
    }
}

pub fn schedule_time(input: &str, now: Timestamp) -> Check<Timestamp> {
    let invalid = "예약할 한국 날짜와 시간을 확인해 주세요.";
    const FORM: &str = "%Y-%m-%dT%H:%M";
    if input.len() != 16 || !input.is_ascii() {
        return Err(invalid);
    }
    let time = jiff::civil::DateTime::strptime(FORM, input).map_err(|_| invalid)?;
    if time.strftime(FORM).to_string() != input {
        return Err(invalid);
    }
    let utc = KST.to_timestamp(time).map_err(|_| invalid)?;
    if utc <= now {
        return Err("미래 시각으로 예약해 주세요.");
    }
    Ok(utc)
}
pub fn article_path(category: &str, slug: &str) -> Check<String> {
    let invalid = "주소에는 한글·영문·숫자·하이픈·밑줄을 사용할 수 있습니다.";
    if section(category).is_none()
        || slug.is_empty()
        || slug.len() > 640
        || matches!(slug, "." | "..")
    {
        return Err(invalid);
    }
    let mut raw = Vec::new();
    let mut bytes = slug.bytes();
    while let Some(c) = bytes.next() {
        if c == b'%' {
            let high = char::from(bytes.next().ok_or(invalid)?)
                .to_digit(16)
                .ok_or(invalid)?;
            let low = char::from(bytes.next().ok_or(invalid)?)
                .to_digit(16)
                .ok_or(invalid)?;
            if high < 8 {
                return Err(invalid);
            }
            raw.push((high * 16 + low) as u8)
        } else if !c.is_ascii() || c.is_ascii_alphanumeric() || b"._-".contains(&c) {
            raw.push(c)
        } else {
            return Err(invalid);
        }
    }
    let decoded = std::str::from_utf8(&raw).map_err(|_| invalid)?;
    if decoded.chars().any(|c| c.is_control() || c.is_whitespace()) {
        return Err(invalid);
    }
    let mut path = format!("/{category}/");
    for byte in raw {
        if byte.is_ascii() {
            path.push(byte as char)
        } else {
            write!(path, "%{byte:02x}").unwrap()
        }
    }
    path.push('/');
    if path.len() > 900 {
        return Err(invalid);
    }
    Ok(path)
}
pub fn retired(input: &str) -> bool {
    if !input.contains(['-', '[']) {
        return false;
    }
    let x = input.to_ascii_lowercase();
    [
        "ai-faq-generator/",
        "ai-faq-box",
        "ai-chatbot-box",
        "ai-quiz-box",
        "ai-summary-box",
        "[aifaq_calculator",
        "summary-modal-panel",
    ]
    .iter()
    .any(|m| x.contains(m))
}
#[derive(Clone, Debug, Default, Serialize, Deserialize, PartialEq)]
#[serde(default, rename_all = "camelCase", deny_unknown_fields)]
pub struct Block {
    pub kind: String,
    pub html: String,
    pub level: u8,
    pub asset: Option<i64>,
    pub variant: Option<String>,
    pub alt: String,
    pub caption: String,
    pub credit: String,
    pub source_key: Option<String>,
}
impl Block {
    // These retired ad placeholders were imported as ordinary paragraphs.
    // Do not interpret quoted examples or remove anything from saved revisions.
    pub(crate) fn archived_ad(&self) -> bool {
        self.kind == "paragraph"
            && self.source_key.is_some()
            && matches!(
                self.html.trim_matches([' ', '\t', '\n', '\r']),
                r#"[with_ad type="1"]"# | r#"[with_ad type="2"]"#
            )
    }
}
#[derive(Clone, Debug, Default, Serialize, Deserialize, PartialEq)]
#[serde(default, rename_all = "camelCase", deny_unknown_fields)]
pub struct Document {
    pub title: String,
    pub category: String,
    pub categories: Vec<String>,
    pub slug: String,
    pub author: String,
    pub excerpt: String,
    pub tags: Vec<String>,
    pub seo_title: String,
    pub seo_description: String,
    pub focus: String,
    pub featured: Option<i64>,
    pub blocks: Vec<Block>,
}
fn unique_trim(values: &mut Vec<String>) {
    let mut set = HashSet::new();
    for v in values.iter_mut() {
        *v = v.trim().to_string()
    }
    values.retain(|x| !x.is_empty() && set.insert(x.clone()));
}
// Historical captions can exceed the general metadata limit. They must round-trip
// through the library and a new article without truncation.
pub const MAX_CAPTION: usize = 12000;
pub fn validate_text(text: &str, max: usize) -> Check<()> {
    if text.chars().count() > max || text.contains('\0') {
        return Err("글자 수 또는 입력 형식을 확인해 주세요.");
    }
    if retired(text) {
        return Err("사용하지 않는 요약·퀴즈·문답·계산기 블록이 포함돼 있습니다.");
    }
    Ok(())
}
impl Document {
    pub fn path(&self) -> String {
        article_path(&self.category, &self.slug).unwrap_or_default()
    }
    pub fn media_ids(&self) -> Vec<i64> {
        self.blocks
            .iter()
            .filter_map(|b| b.asset)
            .chain(self.featured)
            .collect::<BTreeSet<_>>()
            .into_iter()
            .collect()
    }
    pub fn prepare(&mut self, release: bool) -> Check<()> {
        self.title = self.title.trim().to_owned();
        self.slug = self.slug.trim().to_owned();
        self.author = self.author.trim().to_owned();
        for (s, n) in [
            (&self.title, 300),
            (&self.slug, 640),
            (&self.author, 80),
            (&self.seo_title, 300),
            (&self.seo_description, 1000),
            (&self.excerpt, 2000),
            (&self.focus, 400),
        ] {
            validate_text(s, n)?
        }
        if self.category.is_empty() {
            self.category = "economy".into()
        }
        if section(&self.category).is_none() {
            return Err("주 카테고리를 확인해 주세요.");
        }
        self.categories.insert(0, self.category.clone());
        unique_trim(&mut self.categories);
        unique_trim(&mut self.tags);
        if self.categories.iter().any(|k| section(k).is_none()) || self.tags.len() > 100 {
            return Err("카테고리 또는 태그 수를 확인해 주세요.");
        }
        for t in &self.tags {
            validate_text(t, 80)?
        }
        if !self.slug.is_empty() {
            article_path(&self.category, &self.slug)?;
        }
        if self.blocks.len() > 800 {
            return Err("블록 수가 너무 많습니다.");
        }
        if self.featured.is_some_and(|id| id <= 0) {
            return Err("대표 이미지를 확인해 주세요.");
        }
        let mut content = false;
        let mut toc = false;
        for b in &mut self.blocks {
            validate_text(&b.caption, MAX_CAPTION)?;
            for field in [&b.alt, &b.credit] {
                validate_text(field, 2000)?;
            }
            validate_text(&b.html, 120000)?;
            if b.source_key
                .as_ref()
                .is_some_and(|k| k.len() != 64 || !k.bytes().all(|c| c.is_ascii_hexdigit()))
            {
                return Err("기존 블록 식별자가 올바르지 않습니다.");
            }
            if let Some(path) = &b.variant {
                if b.kind != "image"
                    || !path.starts_with("/wp-content/uploads/")
                    || path.len() > 1800
                    || path.contains("..")
                    || path.contains("//")
                    || path.contains(['?', '#', '\\'])
                    || !path.bytes().all(|x| x.is_ascii_graphic())
                {
                    return Err("기존 이미지의 주소를 확인해 주세요.");
                }
            }
            match b.kind.as_str() {
                "heading" | "paragraph" | "quote" | "list" => {
                    if b.asset.is_some() {
                        return Err("텍스트와 이미지는 각각의 블록에 담아 주세요.");
                    }
                    b.html = clean_html(&b.html);
                    validate_text(&b.html, 120000)?;
                    if release && !content && !b.archived_ad() {
                        content = !plain(&b.html).replace("&nbsp;", " ").trim().is_empty();
                    }
                    if b.kind == "heading" && !matches!(b.level, 2..=6) {
                        b.level = 2;
                    }
                }
                "image" => {
                    if !b.asset.is_some_and(|id| id > 0) {
                        return Err("업로드가 끝난 사진을 선택해 주세요.");
                    }
                    b.html.clear();
                    content = true;
                }
                "toc" => {
                    if toc
                        || !b.html.is_empty()
                        || b.asset.is_some()
                        || b.source_key.is_some()
                        || b.level != 0
                        || !b.caption.is_empty()
                        || !b.alt.is_empty()
                        || !b.credit.is_empty()
                    {
                        return Err("본문에는 목차 블록을 한 번만 추가할 수 있습니다.");
                    }
                    toc = true;
                }
                "divider" => {
                    b.html.clear();
                    b.asset = None;
                }
                "legacy" => {
                    if b.source_key.is_none() {
                        return Err("원본이 없는 보존 블록입니다.");
                    }
                    b.html = clean_preserved(&b.html);
                    if release && !content {
                        content = !plain(&b.html).trim().is_empty();
                    }
                }
                _ => return Err("지원하지 않는 블록이 있습니다."),
            }
        }
        if release && (self.title.is_empty() || !content) {
            return Err("제목과 본문을 입력한 다음 발행해 주세요.");
        }
        Ok(())
    }
}

#[cfg(test)]
mod text_paths {
    use super::*;
    #[test]
    fn text_optimization_matches_serializers() {
        let plain_text = ammonia::Builder::empty();
        let mut samples = vec![
            "한국어와 영어 “test”".to_owned(),
            "'' &amp; \" \u{A0} 3 < 5 > 4".to_owned(),
            "\r\n줄바꿈\n다시".to_owned(),
            "<a href=\"/wp-admin/\">유지</a>".to_owned(),
            "<table><tr><td colspan=\"2\">표</td></tr></table>".to_owned(),
            "<!-- /wp:paragraph -->  <문자>".to_owned(),
            "정책 👍🏻,\u{3000}숫자 1.34%".to_owned(),
            String::new(),
        ];
        samples.extend((0..=255u8).map(|c| format!("앞{}뒤", char::from(c))));
        for input in samples {
            assert_eq!(
                plain(&input),
                plain_text.clean(&input).to_string(),
                "{input:?}"
            );
            assert_eq!(
                clean_html(&input),
                INLINE.clean(&input).to_string(),
                "{input:?}"
            );
            assert_eq!(
                clean_preserved(&input),
                PRESERVED.clean(&input).to_string(),
                "{input:?}"
            );
            let baseline = input.to_ascii_lowercase();
            assert_eq!(
                retired(&input),
                [
                    "ai-faq-generator/",
                    "ai-faq-box",
                    "ai-chatbot-box",
                    "ai-quiz-box",
                    "ai-summary-box",
                    "[aifaq_calculator",
                    "summary-modal-panel"
                ]
                .iter()
                .any(|v| baseline.contains(v))
            );
        }
    }
    #[test]
    fn both_editor_profiles_keep_links_in_html_only() {
        let sample = r#"<svg><set href="/ignored"></set></svg><a href="/guide/">안내</a>"#;
        for output in [clean_html(sample), clean_preserved(sample)] {
            assert!(!output.contains("<svg") && !output.contains("<set"));
            assert!(!output.contains("/ignored"));
            assert!(output.contains(r#"href="/guide/""#) && output.contains("안내"));
        }
    }

    #[test]
    fn every_removed_feature_stays_out() {
        for x in [
            "AI-FAQ-Generator/",
            "ai-faq-box",
            "Ai-Chatbot-Box",
            "ai-quiz-box",
            "AI-SUMMARY-box",
            "[AIFAQ_calculator]",
            "summary-modal-panel",
        ] {
            assert!(retired(x));
        }
    }
}
