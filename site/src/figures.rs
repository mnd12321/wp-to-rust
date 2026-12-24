//! Only frozen, source-bound layout data can supply original image references.
//! No author HTML, remote downloads or transparent fallback to a similar name.
use crate::{
    Fault, Result,
    domain::escape as e,
    render::{ORIGIN, Story},
};
use deadpool_postgres::GenericClient;
use serde::Deserialize;
use std::{collections::BTreeMap, fmt::Write};

const EXTERNAL: &str = "https://car.withnews.kr/wp-content/uploads/";
const LOCAL: &str = "/wp-content/uploads/";
#[derive(Default)]
pub struct Figures {
    pub layouts: BTreeMap<String, Figure>,
    pub(crate) captions: crate::captions::Marks,
}
pub struct Figure(Vec<Part>);

#[derive(Deserialize)]
#[serde(tag = "type", rename_all = "lowercase", deny_unknown_fields)]
enum Part {
    Text {
        body: String,
    },
    Photo {
        original: String,
        src: String,
        width: u32,
        height: u32,
        caption: String,
        alt: String,
        observed: Option<String>,
        key: Option<String>,
        target: Option<String>,
        digest: Option<String>,
    },
}

fn source(value: &str, prefix: &str) -> bool {
    let Some(rest) = value.strip_prefix(prefix) else {
        return false;
    };
    if rest.chars().any(|c| c.is_control() || c.is_whitespace())
        || rest.len() > 3000
        || rest.contains(['\\', '?', '#', '<', '>', '"', '\u{27}'])
    {
        return false;
    }
    let fields: Vec<_> = rest.split('/').collect();
    if fields.len() != 3
        || fields[0].len() != 4
        || !fields[0].starts_with("20")
        || !fields[0].bytes().all(|b| b.is_ascii_digit())
        || fields[1].len() != 2
        || !fields[1].bytes().all(|b| b.is_ascii_digit())
        || !matches!(fields[1].parse::<u32>(), Ok(1..=12))
    {
        return false;
    }
    let Ok(name) = percent_encoding::percent_decode_str(fields[2]).decode_utf8() else {
        return false;
    };
    !name.starts_with('.')
        && !name.contains(['/', '\\', '?', '#'])
        && !name.chars().any(char::is_control)
        && name.rsplit_once('.').is_some_and(|(_, ext)| {
            matches!(
                ext.to_ascii_lowercase().as_str(),
                "jpg" | "jpeg" | "png" | "webp" | "gif" | "avif"
            )
        })
}

impl Part {
    fn valid(&self) -> bool {
        match self {
            Self::Text { body } => !body.trim().is_empty() && body.chars().count() <= 12000,
            Self::Photo {
                original,
                src,
                width,
                height,
                alt,
                caption,
                observed,
                key,
                target,
                digest,
            } => {
                if !(1..=16384).contains(width)
                    || !(1..=16384).contains(height)
                    || alt.len() > 48000
                    || caption.len() > 48000
                {
                    return false;
                }
                match observed {
                    Some(at) => {
                        crate::domain::rfc3339(at)
                            && original == src
                            && source(src, EXTERNAL)
                            && key.is_none()
                            && target.is_none()
                            && digest.is_none()
                    }
                    None => {
                        source(src, LOCAL)
                            && original.strip_prefix(ORIGIN).is_some_and(|s| {
                                source(s, LOCAL)
                                    && percent_encoding::percent_decode_str(s)
                                        .eq(percent_encoding::percent_decode_str(src))
                            })
                            && [key, target, digest]
                                .iter()
                                .all(|v| v.as_deref().is_some_and(crate::transfer::valid_sha))
                    }
                }
            }
        }
    }
}

impl Figure {
    fn parse(input: serde_json::Value) -> Result<Figure> {
        let parts: Vec<Part> = serde_json::from_value(input)?;
        if !(1..=16).contains(&parts.len()) || !parts.iter().all(Part::valid) {
            return Err(Fault::not_found());
        }
        Ok(Figure(parts))
    }

    pub fn html(&self, amp: bool, release: bool, absolute: bool) -> String {
        let mut out = String::new();
        for part in &self.0 {
            match part {
                Part::Text { body } => write!(out, "<p>{}</p>", e(body)).unwrap(),
                Part::Photo {
                    src,
                    width,
                    height,
                    alt,
                    caption,
                    observed,
                    ..
                } => {
                    let prefix = if absolute && observed.is_none() {
                        ORIGIN
                    } else {
                        ""
                    };
                    let src = format!("{prefix}{}", e(src));
                    let alt = e(alt);
                    out.push_str(r#"<figure class="preserved-photo">"#);
                    if observed.is_some() && !release {
                        write!(out,r#"<a href="{src}" rel="noopener noreferrer" target="_blank">외부 사진 원본 보기 · {width} × {height}</a>"#).unwrap()
                    } else if amp {
                        write!(out,r#"<amp-img src="{src}" width="{width}" height="{height}" alt="{alt}" layout="responsive"></amp-img>"#).unwrap()
                    } else {
                        write!(out,r#"<img src="{src}" width="{width}" height="{height}" alt="{alt}" loading="lazy" decoding="async" referrerpolicy="no-referrer">"#).unwrap()
                    }
                    write!(out, "<figcaption>{}</figcaption></figure>", e(caption)).unwrap()
                }
            }
        }
        out
    }
}

pub async fn load(db: &impl GenericClient, stories: &[Story]) -> Result<Figures> {
    let ids: Vec<_> = stories
        .iter()
        .filter(|s| {
            s.doc
                .blocks
                .iter()
                .any(|b| b.kind == "legacy" && !b.html.is_empty())
        })
        .map(|s| s.id)
        .collect();
    let mut figures = Figures {
        captions: crate::captions::load(db, stories).await?,
        ..Figures::default()
    };
    if !ids.is_empty() {
        for row in db
            .query(
                "SELECT token,parts FROM wp_figure_blocks WHERE article_id=ANY($1)",
                &[&ids],
            )
            .await?
        {
            figures
                .layouts
                .insert(row.get(0), Figure::parse(row.get(1))?);
        }
    }
    Ok(figures)
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn only_fixed_paths_and_escaped_output() {
        let original = format!("{EXTERNAL}2025/10/서울.jpg");
        let mut photo = json!({"type":"photo","original":original,"src":original,"width":1600,"height":900,
            "alt":"\" onerror=<X>","caption":"<b>credit</b>","observed":"2025-01-01T00:00:00Z"});
        let block = Figure::parse(json!([{"type":"text","body":"before & after"},photo])).unwrap();
        let html = block.html(false, false, false);
        assert!(
            html.contains("before &amp; after")
                && html.contains("noopener noreferrer")
                && !html.contains("<img")
        );
        for amp in [true, false] {
            let out = block.html(amp, true, false);
            assert!(!out.contains("<b>credit") && !out.contains("<X>") && out.contains(&original));
            assert_eq!(amp, out.contains("<amp-img"));
        }
        for src in [
            "https://example.test/img.png",
            "javascript:bad",
            "2025/10/..%2fdir.jpg",
            "2025/10/a.jpg?token=x",
            "2025/10/a%00.jpg",
            "2025/10/other.svg",
            "2025/00/a.png",
        ] {
            photo["src"] = json!(format!("{EXTERNAL}{src}"));
            photo["original"] = photo["src"].clone();
            assert!(Figure::parse(json!([photo])).is_err());
        }
    }
}
