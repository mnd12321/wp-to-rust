//! Offline check on the full public snapshot. Rehearse the editor and two SSR
//! formats. Sizes come from the original catalog, not from invented images.
use econmingle::{
    Channels,
    domain::{Document, escape, retired},
    render::{self, Photo, Photos, Story},
};
use jiff::Timestamp;
use serde::Deserialize;
use sha2::{Digest, Sha256};
use std::{
    collections::HashMap,
    io::{self, BufRead, IsTerminal},
};

#[derive(Deserialize)]
struct Entry {
    id: i64,
    path: String,
    doc: Document,
    source: Vec<String>,
    hash: String,
    hold: bool,
    guid: String,
    published: Timestamp,
    modified: Timestamp,
    dimensions: HashMap<String, (i32, i32)>,
}
fn run(
    mut e: Entry,
    export: bool,
    heads: bool,
    blocks_only: bool,
    channels: Option<&Channels>,
) -> Result<(usize, bool), String> {
    if e.source.len() != e.doc.blocks.len() {
        return Err("block count".into());
    }
    let mut digest = Sha256::new();
    for (i, (raw, b)) in e.source.iter().zip(e.doc.blocks.iter()).enumerate() {
        if retired(raw) {
            return Err("retired raw block".into());
        }
        digest.update(raw.as_bytes());
        let content = format!("{}/{i}/{raw}", e.id);
        let token = format!("{:x}", Sha256::digest(content.as_bytes()));
        if b.source_key.as_deref() != Some(&token) {
            return Err("source token".into());
        }
    }
    if format!("{:x}", digest.finalize()) != e.hash {
        return Err("body hash".into());
    }
    e.doc.prepare(true)?;
    let before = e.doc.clone();
    e.doc.prepare(true)?;
    if before != e.doc {
        return Err("non-idempotent edit projection".into());
    }
    if e.doc.path() != e.path || e.guid != format!("https://econmingle.com/?p={}", e.id) {
        return Err("URL drift".into());
    }
    let mut map = Photos::new();
    for b in &e.doc.blocks {
        if b.kind != "image" {
            continue;
        }
        let id = b.asset.ok_or("image id")?;
        let path = b.variant.as_ref().ok_or("legacy path")?;
        let &(width, height) = e.dimensions.get(path).ok_or("image dimensions")?;
        if width < 1 || height < 1 {
            return Err("invalid dimensions".into());
        }
        map.entry(id)
            .or_insert_with(|| Photo {
                id,
                path: path.clone(),
                width,
                height,
                thumb: path.clone(),
                alt: b.alt.clone(),
                caption: b.caption.clone(),
                credit: String::new(),
                description: String::new(),
                filename: String::new(),
                mime: String::new(),
                webp: HashMap::new(),
                variants: HashMap::new(),
            })
            .variants
            .insert(path.clone(), (width, height));
    }
    let story = Story {
        id: e.id,
        doc: e.doc,
        published: e.published,
        updated: e.published.max(e.modified),
        path: e.path,
    };
    let canonical = format!(
        r#"rel="canonical" href="https://econmingle.com{}""#,
        story.path
    );
    for amp in [false, true] {
        let html = if let Some(c) = channels {
            let text = render::proof_article(&story, &map, amp, c);
            let has_ad = story.doc.blocks.iter().any(|b| {
                b.kind == "paragraph"
                    && !render::text_only(&econmingle::domain::clean_html(&b.html))
                        .trim()
                        .is_empty()
            });
            if text.contains("noindex")
                || text.contains("href=\"/desk")
                || text.contains("127.0.0.1")
                || !text.contains("max-image-preview:large")
                || text
                    .matches(if amp {
                        "<amp-ad "
                    } else {
                        "<ins class=\"adsbygoogle\""
                    })
                    .count()
                    != usize::from(has_ad)
                || text
                    .matches(if amp {
                        "<amp-embed "
                    } else {
                        "id=\"taboola-below-article-thumbnails\""
                    })
                    .count()
                    != 1
                || text.matches("gtag('event','view_post'").count() != usize::from(!amp)
            {
                return Err("release rendering".into());
            }
            text
        } else {
            render::article(&story, &map, amp, false)
        };
        if !html.contains(&canonical)
            || html.contains("<html amp") != amp
            || retired(&html)
            || html.contains("[econ_ad")
            || html.contains("cdn.jsdelivr.net/npm/chart.js")
        {
            return Err("output contract".into());
        }
        if story.id == 80246 && (!html.contains("<table>") || !html.contains("<td>1369</td>")) {
            return Err("chart projection".into());
        }
        for path in e.dimensions.keys() {
            if !html.contains(&format!("src=\"{}\"", escape(path))) {
                return Err("missing photo in SSR".into());
            }
        }
        if heads {
            let head = html.split_once("<style").ok_or("head structure")?.0;
            println!(
                "{}",
                serde_json::json!({"id":story.id,"amp":amp,"html":head})
            );
        }
        if amp && export {
            println!("{}", serde_json::json!({"id":story.id,"html":html}))
        }
    }
    if blocks_only {
        println!(
            "{}",
            serde_json::json!({"id":story.id,"blocks":story.doc.blocks})
        );
    }
    Ok((e.source.len(), e.hold))
}
fn main() {
    let mut failures = HashMap::<String, Vec<i64>>::new();
    let (mut posts, mut blocks, mut review) = (0, 0, 0);
    let mut lines = io::stdin().lock().lines();
    let release = std::env::args().any(|s| s == "--release-amp");
    let channels = if release {
        let envelope = lines
            .next()
            .expect("missing profile")
            .expect("failed to read profile");
        let input = serde_json::from_str(&envelope).expect("invalid profile envelope");
        Some(Channels::parse(input).expect("invalid profile"))
    } else {
        None
    };
    let export = release || std::env::args().any(|s| s == "--amp");
    let heads = std::env::args().any(|s| s == "--heads");
    let blocks_only = std::env::args().any(|s| s == "--blocks");
    assert!(!(heads && export));
    if blocks_only {
        assert!(!heads && !export && !io::stdout().is_terminal());
    }
    for line in lines {
        let e: Entry = serde_json::from_str(&line.unwrap()).expect("invalid offline record");
        let id = e.id;
        match run(e, export, heads, blocks_only, channels.as_ref()) {
            Ok((n, hold)) => {
                posts += 1;
                blocks += n;
                review += i32::from(hold)
            }
            Err(msg) => failures.entry(msg).or_default().push(id),
        }
    }
    eprintln!(
        "Checked {posts} posts, {blocks} blocks, {} HTML/AMP renderings, {review} held for editorial review",
        posts * 2
    );
    for (msg, ids) in &failures {
        eprintln!(
            "{} failures: {} first {:?}",
            ids.len(),
            msg,
            &ids[..ids.len().min(5)]
        )
    }
    let expected = if std::env::args().any(|s| s == "--combined") {
        10389
    } else {
        10388
    };
    if posts != expected || !failures.is_empty() {
        std::process::exit(1)
    }
}
