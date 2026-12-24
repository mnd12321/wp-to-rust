use crate::{
    Result,
    channels::Channels,
    domain::{Document, clean_html, clean_preserved, escape as e, kst, plain},
    edition::{self, Context, Layout},
};
use jiff::Timestamp;
use serde_json::Value;
use std::{collections::HashMap, fmt::Write};
use tokio_postgres::Row;

pub const ORIGIN: &str = "https://econmingle.com";
pub type Photos = HashMap<i64, Photo>;
pub struct Photo {
    pub webp: HashMap<String, (String, i32, i32)>,
    pub variants: HashMap<String, (i32, i32)>,
    pub id: i64,
    pub path: String,
    pub thumb: String,
    pub width: i32,
    pub height: i32,
    pub alt: String,
    pub caption: String,
    pub credit: String,
    pub description: String,
    pub filename: String,
    pub mime: String,
}
pub struct Story {
    pub id: i64,
    pub path: String,
    pub doc: Document,
    pub published: Timestamp,
    pub updated: Timestamp,
}
// Home, archive and related cards need one image and at most the
// paragraph selected for the description. Never feed this projection back into an editor or feed.
fn card_document(mut doc: Document) -> Result<Document> {
    let mut blocks = std::mem::take(&mut doc.blocks);
    if doc.featured.is_none() {
        doc.featured = blocks
            .iter()
            .filter(|b| b.kind == "image")
            .find_map(|b| b.asset);
    }
    if doc.excerpt.trim().is_empty()
        && (doc.seo_description.trim().is_empty() || doc.seo_description.contains("%excerpt%"))
        && let Some((i, _)) = crate::search::preferred_paragraph(&blocks, &doc.focus)
    {
        doc.blocks.push(blocks.swap_remove(i))
    }
    doc.prepare(false)?;
    Ok(doc)
}
pub(crate) fn unpack_card(row: &Row) -> Result<Story> {
    let doc = row
        .try_get::<_, tokio_postgres::types::Json<Document>>("doc")?
        .0;
    Ok(Story {
        id: row.get("id"),
        path: row.get("path"),
        doc: card_document(doc)?,
        published: row.get("published_at"),
        updated: row.get("updated"),
    })
}
pub fn unpack(row: &Row) -> Result<Story> {
    let mut doc: Document = serde_json::from_value(row.get::<_, Value>("doc"))?;
    doc.prepare(false)?;
    Ok(Story {
        id: row.get("id"),
        path: row.get("path"),
        doc,
        published: row.get("published_at"),
        updated: row.get("updated"),
    })
}
pub async fn photos(
    db: &impl deadpool_postgres::GenericClient,
    stories: &[Story],
) -> Result<Photos> {
    let mut ids: Vec<i64> = stories.iter().flat_map(|s| s.doc.media_ids()).collect();
    let mut map = Photos::new();
    if ids.is_empty() {
        return Ok(map);
    }
    ids.sort_unstable();
    ids.dedup();

    // Covers also appear inline and on other cards. Query each media number
    // once and fetch the rendition map on the same connection or transaction.
    let (base,variants) = tokio::try_join!(
        db.prepare_cached("SELECT id,path,thumb,width,height,alt,caption,credit,description,filename,mime
          FROM media WHERE id=ANY($1)"),
        db.prepare_cached(
            "SELECT media_id,path,width,height,NULL::text FROM resolved_variants WHERE media_id=ANY($1)
             UNION ALL
             SELECT t.media_id,b.path,t.width,t.height,w.path FROM picture_sources t
             JOIN wp_image_routes b ON b.path_hash=t.original_hash
             JOIN wp_image_routes w ON w.path_hash=t.choice_hash AND w.path=b.path||'.webp'
             WHERE t.media_id=ANY($1)"
        )
    )?;
    let parameters: &[&(dyn tokio_postgres::types::ToSql + Sync)] = &[&ids];
    let (images, sizes) =
        tokio::try_join!(db.query(&base, parameters), db.query(&variants, parameters))?;
    for r in images {
        let p = Photo {
            webp: HashMap::new(),
            variants: HashMap::new(),
            id: r.get(0),
            path: r.get(1),
            thumb: r.get(2),
            width: r.get(3),
            height: r.get(4),
            alt: r.get(5),
            caption: r.get(6),
            credit: r.get(7),
            description: r.get(8),
            filename: r.get(9),
            mime: r.get(10),
        };
        map.insert(p.id, p);
    }
    for row in sizes {
        if let Some(photo) = map.get_mut(&row.get::<_, i64>(0)) {
            if let Some(path) = row.get::<_, Option<String>>(4) {
                photo
                    .webp
                    .insert(row.get(1), (path, row.get(2), row.get(3)));
            } else {
                photo.variants.insert(row.get(1), (row.get(2), row.get(3)));
            }
        }
    }
    Ok(map)
}
pub fn text_only(html: &str) -> String {
    plain(html)
        .replace("&nbsp;", " ")
        .replace("&lt;", "<")
        .replace("&gt;", ">")
        .replace("&quot;", "\"")
        .replace("&#39;", "'")
        .replace("&amp;", "&")
}
pub use crate::search::description;
pub fn main_image<'a>(d: &Document, p: &'a Photos) -> Option<&'a Photo> {
    d.featured
        .or_else(|| d.blocks.iter().find_map(|b| b.asset))
        .and_then(|key| p.get(&key))
}
pub fn iso(at: Timestamp) -> String {
    kst(at).strftime("%Y-%m-%dT%H:%M:%S+09:00").to_string()
}
pub fn date(at: Timestamp) -> String {
    kst(at).strftime("%Y.%m.%d %H:%M").to_string()
}
pub(crate) fn img(
    f: &Photo,
    alt: &str,
    variant: Option<&str>,
    amp: bool,
    absolute: bool,
    first: bool,
) -> String {
    let root = if absolute { ORIGIN } else { "" };
    let selected = variant.filter(|key| f.variants.contains_key(*key));
    let src = e(selected.unwrap_or(&f.path));
    let (width, height) = selected
        .and_then(|k| f.variants.get(k).copied())
        .unwrap_or((f.width, f.height));
    let attr = format!(
        r#"src="{root}{src}" width="{width}" height="{height}" alt="{}""#,
        e(alt)
    );
    if amp {
        return format!(r#"<amp-img {attr} layout="responsive"></amp-img>"#);
    }
    let extra = if first {
        r#"fetchpriority="high""#
    } else {
        r#"loading="lazy""#
    };
    let (sources, choice) = responsive(
        f,
        selected.unwrap_or(&f.path),
        width,
        height,
        root,
        "(max-width: 800px) 92vw, 758px",
    );
    picture(
        format!(r#"<img {attr}{sources} {extra} decoding="async">"#),
        choice,
    )
}
fn responsive(
    f: &Photo,
    main: &str,
    width: i32,
    height: i32,
    root: &str,
    sizes: &str,
) -> (String, String) {
    use std::collections::BTreeMap;
    let mut group = BTreeMap::new();
    let same_ratio = |w: i32, h: i32| {
        w > 0
            && h > 0
            && ((i64::from(w) * i64::from(height)) - (i64::from(h) * i64::from(width))).abs()
                <= i64::from(width.max(height))
    };
    for (path, &(w, h)) in &f.variants {
        if w < 240 || w > width || !same_ratio(w, h) || path.contains([',', ' ']) {
            continue;
        }
        if path.to_ascii_lowercase().ends_with(".webp")
            && !main.to_ascii_lowercase().ends_with(".webp")
        {
            continue;
        }
        let key = path.as_str();
        // Multiple sizes can share a width. Keep the wire output deterministic.
        group
            .entry(w)
            .and_modify(|x: &mut &str| *x = key.min(*x))
            .or_insert(key);
    }
    if f.thumb != main
        && width > 480
        && width >= height
        && f.thumb.ends_with("-480.webp")
        && !f.variants.contains_key(&f.thumb)
    {
        group.insert(480, &f.thumb);
    }
    group.insert(width, main);
    if main.contains([',', ' ']) {
        return (String::new(), String::new());
    }
    // A partial set could make a phone request a much larger file. Keep all
    // widths intact and only advertise an alternative when every slot has one.
    let multiple = group.len() > 1;
    let mut alternate = Vec::new();
    if root.is_empty() && !f.webp.is_empty() {
        for (&w, &path) in &group {
            let Some((webp, x, y)) = f.webp.get(path) else {
                break;
            };
            let expected = if path == main {
                Some((width, height))
            } else {
                f.variants.get(path).copied()
            };
            if expected != Some((*x, *y)) || *x != w || webp.contains([',', ' ']) {
                break;
            }
            alternate.push(if multiple {
                format!("{} {w}w", e(webp))
            } else {
                e(webp)
            });
        }
    }
    let choice = if alternate.len() == group.len() {
        let set = alternate.join(", ");
        let attr = if multiple {
            format!(r#" sizes="{sizes}""#)
        } else {
            String::new()
        };
        format!(r#"<source type="image/webp" srcset="{set}"{attr}>"#)
    } else {
        String::new()
    };
    if !multiple {
        return (String::new(), choice);
    }
    let set = group
        .into_iter()
        .map(|(w, path)| format!("{root}{} {w}w", e(path)))
        .collect::<Vec<_>>()
        .join(", ");
    (format!(r#" srcset="{set}" sizes="{sizes}""#), choice)
}
fn picture(img: String, source: String) -> String {
    if source.is_empty() {
        img
    } else {
        format!("<picture>{source}{img}</picture>")
    }
}
pub(crate) fn card_image(f: &Photo, kind: &str, amp: bool, priority: bool) -> String {
    let large = kind == "lead";
    let src = e(&f.path);
    let (width, height) = (f.width, f.height);
    if amp {
        return format!(
            r#"<amp-img src="{src}" alt="" width="{width}" height="{height}" layout="responsive"></amp-img>"#
        );
    }
    let sizes = match kind {
        "lead" => "(max-width: 860px) 92vw, (max-width: 1220px) 57vw, 700px",
        "tile" => "(max-width: 660px) 92vw, (max-width: 1220px) 30vw, 375px",
        "row" => "(max-width: 660px) 32vw, 260px",
        _ => "(max-width: 660px) 31vw, 144px",
    };
    let (sources, choice) = responsive(f, &f.path, width, height, "", sizes);
    let extra = if priority {
        r#"fetchpriority="high""#
    } else if large {
        ""
    } else {
        r#"loading="lazy""#
    };
    // The linked headline already describes these decorative thumbnails.
    picture(
        format!(
            r#"<img src="{src}" width="{width}" height="{height}" alt=""{sources} {extra} decoding="async">"#
        ),
        choice,
    )
}
// Generate anchors only for articles that opt into a table of contents.
// Reordering an unrelated paragraph or heading should not break a shared link.
fn outline(d: &Document, absolute: bool) -> (String, HashMap<usize, String>) {
    let mut links = String::new();
    let mut anchors = HashMap::new();
    if !d.blocks.iter().any(|b| b.kind == "toc") {
        return (links, anchors);
    }
    let prefix = if absolute {
        format!("{ORIGIN}{}", d.path())
    } else {
        String::new()
    };
    let mut counts = HashMap::<String, usize>::new();
    for (index, block) in d.blocks.iter().enumerate() {
        if block.kind != "heading" {
            continue;
        }
        let title = text_only(&clean_html(&block.html));
        let title = title.trim();
        if title.is_empty() {
            continue;
        }
        let key = crate::store::digest(title.as_bytes())[..16].to_string();
        let count = counts.entry(key.clone()).or_default();
        *count += 1;
        let anchor = format!("section-{key}-{count}");
        write!(
            links,
            r##"<li class="level-{}"><a href="{}#{anchor}">{}</a></li>"##,
            block.level.clamp(2, 6),
            e(&prefix),
            e(title)
        )
        .unwrap();
        anchors.insert(index, anchor);
    }
    if !links.is_empty() {
        links = format!(
            r#"<nav class="article-toc" aria-label="이 기사 목차"><b>목차</b><ol>{links}</ol></nav>"#
        );
    }
    (links, anchors)
}

pub fn body(d: &Document, photos: &Photos, amp: bool, absolute: bool) -> String {
    story_body(d, photos, amp, absolute, None, None, None)
}
pub(crate) fn story_body(
    d: &Document,
    photos: &Photos,
    amp: bool,
    absolute: bool,
    mut slot: Option<&Channels>,
    clips: Option<&crate::video::Clips>,
    figures: Option<&crate::figures::Figures>,
) -> String {
    let release = slot.is_some();
    let mut html = String::new();
    let mut first = true;
    let (toc, anchors) = outline(d, absolute);
    for (position, b) in d.blocks.iter().enumerate() {
        if b.archived_ad() {
            continue;
        }
        if b.kind == "legacy"
            && let Some(clip) = b.source_key.as_ref().and_then(|k| clips?.get(k))
        {
            html.push_str(&clip.figure(amp, release));
            continue;
        }
        if b.kind == "legacy"
            && let Some(figure) = b
                .source_key
                .as_ref()
                .and_then(|key| figures?.layouts.get(key))
        {
            html.push_str(&figure.html(amp, release, absolute));
            continue;
        }
        let mut inline = if b.kind == "legacy" {
            clean_preserved(&b.html)
        } else {
            clean_html(&b.html)
        };
        if !absolute {
            inline = inline.replace("href=\"https://econmingle.com/", "href=\"/");
        }
        match b.kind.as_str() {
            "paragraph" => {
                if let Some(chart) =
                    crate::stock_chart::render(&inline, release && !amp && !absolute)
                {
                    html.push_str(&chart);
                    continue;
                }
                write!(html, "<p>{inline}</p>").unwrap();
                if slot.is_some()
                    && !text_only(&inline).trim().is_empty()
                    && let Some(channel) = slot.take()
                {
                    html.push_str(&channel.ad(amp))
                }
            }
            "heading" => {
                let lv = b.level.clamp(2, 6);
                if let Some(id) = anchors.get(&position) {
                    write!(html, r#"<h{lv} id="{id}">{inline}</h{lv}>"#).unwrap()
                } else {
                    write!(html, "<h{lv}>{inline}</h{lv}>").unwrap()
                }
            }
            "quote" => write!(html, "<blockquote>{inline}</blockquote>").unwrap(),
            "list" => {
                html.push_str("<ul>");
                for part in inline.split("<br>") {
                    write!(html, "<li>{part}</li>").unwrap();
                }
                html.push_str("</ul>");
            }
            "toc" => html.push_str(&toc),
            "divider" => html.push_str("<hr>"),
            "legacy" if inline.trim().is_empty() => {}
            "legacy" => write!(html, "<div class=\"legacy\">{inline}</div>").unwrap(),
            "image" => {
                if let Some(p) = b.asset.and_then(|id| photos.get(&id)) {
                    let tag = img(p, &b.alt, b.variant.as_deref(), amp, absolute, first);
                    first = false;
                    write!(html, "<figure>{tag}").unwrap();
                    let note = [b.caption.trim(), b.credit.trim()]
                        .into_iter()
                        .filter(|s| !s.is_empty())
                        .collect::<Vec<_>>()
                        .join(" / ");
                    if !note.is_empty() {
                        let markup = figures
                            .and_then(|f| crate::captions::lookup(&f.captions, b))
                            .unwrap_or_else(|| e(&note));
                        write!(html, "<figcaption>{markup}</figcaption>").unwrap()
                    }
                    html.push_str("</figure>");
                }
            }
            _ => {}
        }
    }
    html
}

pub fn article(s: &Story, photos: &Photos, amp: bool, preview: bool) -> String {
    connected(s, photos, amp, preview, &Context::default(), None)
}
/// Headless validation only. No HTTP request is allowed to select this profile.
pub fn proof_article(s: &Story, photos: &Photos, amp: bool, channels: &Channels) -> String {
    connected(s, photos, amp, false, &Context::default(), Some(channels))
}
pub(crate) fn connected(
    s: &Story,
    photos: &Photos,
    amp: bool,
    preview: bool,
    context: &Context,
    channels: Option<&Channels>,
) -> String {
    let channels = channels.filter(|_| !preview);
    let d = &s.doc;
    let title = crate::search::title(d);
    let discussion = context.discussion.as_ref().filter(|_| !preview);
    let replies = discussion.map(|d| d.html(s, amp)).unwrap_or_default();
    let mut meta = crate::search::article_with_comments(
        s,
        photos,
        context.profile.as_ref(),
        amp,
        discussion.map(|d| d.total),
        context.publisher.as_ref(),
        context.sharing_card.as_ref(),
        crate::video::publication_ids(&context.clips),
    );
    meta.push_str(&crate::video::metadata(
        &context.clips,
        s,
        amp && !preview,
        channels.is_some(),
    ));
    let posted = iso(s.published);
    let modified = iso(s.updated);
    let byline = if d.author.is_empty() {
        "이콘밍글 편집국"
    } else {
        &d.author
    };
    let author = if let Some(p) = &context.profile {
        format!(r#"<a href="{}" rel="author">{}</a>"#, e(&p.path), e(byline))
    } else {
        e(byline)
    };
    let follow = if preview {
        ""
    } else {
        r#"<a class="favorite" href="https://www.google.com/preferences/favorites?q=econmingle.com" rel="noopener noreferrer" target="_blank" aria-label="Google 즐겨찾기에 추가 (이콘밍글, 새 창)"><svg viewBox="0 0 24 24" width="17" height="17" fill="none" stroke="currentColor" stroke-linejoin="round" stroke-width="1.8" aria-hidden="true"><path d="M12 2.8l2.9 6 6.6.9-4.8 4.6 1.2 6.6-5.9-3.1-5.9 3.1 1.2-6.6-4.8-4.6 6.6-.9Z"/></svg>Google 즐겨찾기에 추가</a>"#
    };
    let signature = context.profile.as_ref().map(|p| {
        let label = e(byline);
        let desk = e(p.desk.trim());
        let url = e(&p.path);
        format!(r#"<div class="signature"><div><b>{label}</b> <span>{desk}</span></div><a class="profile-link" href="{url}" aria-label="{label} 다른 기사 보기">다른 기사 보기 <span aria-hidden="true">›</span></a></div>"#)
    }).unwrap_or_default();
    let tags = edition::tag_links(&d.tags, context);
    let action = if preview || amp || channels.is_some() {
        String::new()
    } else {
        format!(
            r#"<a class="edit-link" href="/desk/edit/{}">기사 편집</a>"#,
            s.id
        )
    };
    let controls = if preview || amp {
        ""
    } else {
        edition::CONTROLS
    };
    let changed = if s.updated > s.published {
        format!(
            r#"<span>수정 <time datetime="{modified}">{}</time></span>"#,
            date(s.updated)
        )
    } else {
        String::new()
    };
    let trail = edition::breadcrumb(s);
    let article = story_body(
        d,
        photos,
        amp && !preview,
        false,
        channels,
        Some(&context.clips),
        Some(&context.figures),
    );
    let recommendations = channels.map(|c| c.below_article(amp)).unwrap_or_default();
    let related = edition::related(
        &context.others,
        photos,
        amp,
        !article.contains("<img") && !article.contains("<amp-img"),
    );
    let width = if related.is_empty() {
        "solo"
    } else {
        "columns"
    };
    let content = format!(
        r#"<div class="reading {width}"><article><div class="eyebrow">{trail}{action}</div><h1>{}</h1>
     <div class="line"><div class="by"><b>{author}</b><div class="dates"><span>입력 <time datetime="{posted}">{}</time></span>{changed}</div></div>{follow}{controls}</div>
     <div class="copy" id="more-{}">{article}</div><p class="rights">Copyright ⓒ 이콘밍글. All rights reserved. 무단 전재, 재배포 금지</p>{signature}{tags}{recommendations}{replies}</article>{related}</div>"#,
        e(&d.title),
        date(s.published),
        s.id
    );
    edition::shell(
        title,
        &meta,
        &content,
        Layout {
            amp,
            preview,
            info: context.info,
            publisher: context.publisher.as_ref(),
            tools: true,
            channels,
            byline: Some(byline),
            indexable: true,
            active: &d.category,
            ..Layout::default()
        },
    )
}
#[cfg(test)]
mod cards {
    use super::*;
    use serde_json::json;
    #[test]
    fn picture_never_drops_mobile_widths_or_changes_syndication() {
        let src = "/path/full.jpg";
        let small = "/path/small.jpg";
        let mut f = Photo {
            id: 1,
            path: src.into(),
            width: 1200,
            height: 600,
            thumb: small.into(),
            alt: String::new(),
            caption: String::new(),
            credit: String::new(),
            description: String::new(),
            filename: "full.jpg".into(),
            mime: "image/jpeg".into(),
            variants: HashMap::from([(small.into(), (480, 240)), (src.into(), (1200, 600))]),
            webp: HashMap::from([(src.into(), (format!("{src}.webp"), 1200, 600))]),
        };
        let tag = |f: &Photo| img(f, "원본", None, false, false, true);
        let original = tag(&f);
        assert!(original.contains(r#"srcset="/path/small.jpg 480w, /path/full.jpg 1200w""#));
        assert!(!original.contains("<picture>"));
        f.webp
            .insert(small.into(), (format!("{small}.webp"), 480, 239));
        assert_eq!(tag(&f), original);
        f.webp
            .insert(small.into(), (format!("{small}.webp"), 480, 240));
        let html = tag(&f);
        assert!(html.contains(r#"srcset="/path/small.jpg.webp 480w, /path/full.jpg.webp 1200w""#));
        assert!(html.contains(&original));
        assert_eq!(html.matches(" sizes=").count(), 2);
        for (amp, absolute) in [(false, true), (true, false), (true, true)] {
            let other = img(&f, "원본", None, amp, absolute, true);
            assert!(!other.contains(".webp") && other.contains(src));
        }
        let selected = img(&f, "선택", Some(small), false, false, true);
        assert!(!selected.contains(src));
        assert!(selected.contains(r#"srcset="/path/small.jpg.webp""#));
    }

    #[test]
    fn compact_cards_keep_the_public_text_and_picture() {
        for seo in ["직접 설명", "%excerpt%", ""] {
            for excerpt in ["", "설명 필드"] {
                for featured in [None, Some(4)] {
                    let raw:Document=serde_json::from_value(json!({
           "title":"기사 <제목>","author":"기자","category":"car","featured":featured,"excerpt":excerpt,
           "seoDescription":seo,"focus":"마지막,기사","blocks":[{"kind":"paragraph","html":"<span>&nbsp;</span>"},
           {"kind":"heading","html":"제목"},{"kind":"image","asset":8},
           {"kind":"paragraph","html":"<script>없어짐</script>"},
           {"kind":"paragraph","html":"<em>기사 내용</em> &amp; 후속"},
           {"kind":"image","asset":10},{"kind":"paragraph","html":"마지막 문장"}]
          })).unwrap();
                    let mut full = raw.clone();
                    full.prepare(false).unwrap();
                    let summary = card_document(raw).unwrap();
                    assert_eq!(description(&full), description(&summary));
                    if seo != "직접 설명" && excerpt.is_empty() {
                        assert_eq!(description(&summary), "마지막 문장");
                    }
                    assert_eq!(summary.featured, featured.or(Some(8)));
                    assert_eq!(summary.media_ids(), vec![featured.unwrap_or(8)]);
                    assert!(summary.blocks.len() <= 1);
                    assert_eq!(summary.author, full.author);
                    assert_eq!(summary.title, full.title);
                }
            }
        }
    }
}
