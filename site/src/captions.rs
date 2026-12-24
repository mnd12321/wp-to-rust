//! Reapply an imported break, emphasis or source link only while the caption and
//! image are unchanged. Never render the archived HTML itself.
use crate::{
    Result,
    domain::{Block, escape as e, has_editor_link},
    render::Story,
};
use deadpool_postgres::GenericClient;
use std::collections::BTreeMap;

pub(crate) type Marks = BTreeMap<String, Mark>;

pub(crate) struct Mark {
    asset: i64,
    variant: String,
    caption: String,
    kind: String,
    start: i32,
    length: i32,
    href: Option<String>,
}

fn safe_source(href: &str) -> bool {
    // These are citation links. No fetches, arbitrary query parameters, or
    // script schemes. Keep the original HTTP(S) spelling.
    if href.len() > 2048
        || has_editor_link(href)
        || !href
            .bytes()
            .all(|c| c.is_ascii_alphanumeric() || b":/._@~?-=".contains(&c))
    {
        return false;
    }
    let Some((host, path)) = href
        .strip_prefix("https://")
        .or_else(|| href.strip_prefix("http://"))
        .and_then(|value| value.split_once('/'))
    else {
        return false;
    };
    if !host.contains('.')
        || host.contains(['@', ':'])
        || path.is_empty()
        || !host
            .bytes()
            .all(|b| b.is_ascii_alphanumeric() || b".-".contains(&b))
    {
        return false;
    }
    let Ok(parsed) = url::Url::parse(href) else {
        return false;
    };
    if !matches!(parsed.host(), Some(url::Host::Domain(_))) || has_editor_link(parsed.path()) {
        return false;
    }
    parsed.query().is_none_or(|q| {
        q.strip_prefix("idxno=")
            .is_some_and(|s| (1..=16).contains(&s.len()) && s.bytes().all(|b| b.is_ascii_digit()))
    })
}

impl Mark {
    fn html(&self, b: &Block) -> Option<String> {
        if b.kind != "image"
            || b.asset != Some(self.asset)
            || b.variant.as_ref() != Some(&self.variant)
            || b.caption != self.caption
            || !b.credit.is_empty()
        {
            return None;
        }
        // SQL counts characters, not UTF-8 bytes.
        let mut chars = b.caption.chars();
        let start = usize::try_from(self.start).ok()?;
        let length = usize::try_from(self.length).ok()?;
        let before = chars.by_ref().take(start).collect::<String>();
        let label = chars.by_ref().take(length).collect::<String>();
        if before.chars().count() != start || label.chars().count() != length {
            return None;
        }
        let mark = match (self.kind.as_str(), self.href.as_deref()) {
            ("br", None) if length == 0 => "<br>".to_string(),
            ("strong", None) if length > 0 => format!("<strong>{}</strong>", e(&label)),
            ("a", Some(url)) if length > 0 && safe_source(url) => format!(
                r#"<a href="{}" rel="noopener noreferrer">{}</a>"#,
                e(url),
                e(&label)
            ),
            _ => return None,
        };
        Some(format!("{}{mark}{}", e(&before), e(chars.as_str())))
    }
}

pub(crate) fn lookup(marks: &Marks, b: &Block) -> Option<String> {
    marks.get(b.source_key.as_ref()?)?.html(b)
}

pub(crate) async fn load(db: &impl GenericClient, stories: &[Story]) -> Result<Marks> {
    let ids: Vec<_> = stories
        .iter()
        .filter(|s| {
            s.doc
                .blocks
                .iter()
                .any(|b| b.kind == "image" && b.source_key.is_some() && !b.caption.is_empty())
        })
        .map(|s| s.id)
        .collect();
    let mut marks = Marks::new();
    if !ids.is_empty() {
        for row in db
            .query(
                "SELECT token,asset,variant,caption,mark,start_at,span_len,href
            FROM wp_caption_marks WHERE article_id=ANY($1)",
                &[&ids],
            )
            .await?
        {
            marks.insert(
                row.get(0),
                Mark {
                    asset: row.get(1),
                    variant: row.get(2),
                    caption: row.get(3),
                    kind: row.get(4),
                    start: row.get(5),
                    length: row.get(6),
                    href: row.get(7),
                },
            );
        }
    }
    Ok(marks)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn sample() -> (Block, Mark) {
        (
            Block {
                kind: "image".into(),
                asset: Some(2),
                variant: Some("/photo.jpg".into()),
                source_key: Some("a".repeat(64)),
                caption: "가🚙나 & 다".into(),
                ..Block::default()
            },
            Mark {
                asset: 2,
                variant: "/photo.jpg".into(),
                caption: "가🚙나 & 다".into(),
                kind: "strong".into(),
                start: 1,
                length: 2,
                href: None,
            },
        )
    }

    #[test]
    fn caption_markup_respects_scalar_offsets_and_escapes_text() {
        let (b, mut m) = sample();
        assert_eq!(
            m.html(&b).as_deref(),
            Some("가<strong>🚙나</strong> &amp; 다")
        );
        m.kind = "br".into();
        m.length = 0;
        assert_eq!(m.html(&b).as_deref(), Some("가<br>🚙나 &amp; 다"));
        m.start = 7;
        assert_eq!(m.html(&b).as_deref(), Some("가🚙나 &amp; 다<br>"));
        m.start = 8;
        assert!(m.html(&b).is_none());
        m.start = -1;
        assert!(m.html(&b).is_none());
    }

    #[test]
    fn caption_links_preserve_only_reviewed_web_targets() {
        let (b, mut m) = sample();
        m.kind = "a".into();
        for href in [
            "https://example.org/@public_name",
            "http://example.org/story/read.html?idxno=23",
        ] {
            m.href = Some(href.into());
            let actual = m.html(&b).unwrap();
            assert_eq!(
                actual,
                format!(r#"가<a href="{href}" rel="noopener noreferrer">🚙나</a> &amp; 다"#)
            );
        }
        for href in [
            "/path",
            "javascript:;",
            "https://example.org/a?ticket=test",
            "https://@example.org/a",
            "https://example.org/wp-admin/edit",
            "https://example.org/\" onclick=\"",
            "http://example.org/a\n",
            "https://example.org:8443/news",
            "https://localhost/news",
            "http://127.0.0.1/info",
            "https://example.org/%2f",
            "https://example.org/news?idxno=XYZ",
        ] {
            m.href = Some(href.into());
            assert!(m.html(&b).is_none());
        }
        m.kind = "span".into();
        assert!(m.html(&b).is_none());
    }

    #[test]
    fn caption_does_not_restore_after_text_or_asset_edits() {
        let (b, m) = sample();
        let mut marks = Marks::default();
        marks.insert("a".repeat(64), m);
        assert!(lookup(&marks, &b).is_some());
        for other in [
            Block {
                caption: "새 글".into(),
                ..b.clone()
            },
            Block {
                asset: Some(3),
                ..b.clone()
            },
            Block {
                source_key: None,
                ..b.clone()
            },
            Block {
                variant: Some("/new.jpg".into()),
                ..b.clone()
            },
            Block {
                credit: "새 출처".into(),
                ..b.clone()
            },
            Block {
                source_key: Some("c".repeat(64)),
                ..b.clone()
            },
        ] {
            assert!(lookup(&marks, &other).is_none());
        }
    }
}
