use crate::{
    Result,
    domain::{Document, clean_html, clean_preserved, escape as e, plain, section, time_kst},
    edition::{self, Context, Layout},
};
use chrono::{DateTime, Utc};
use serde_json::{Value, json};
use std::{collections::HashMap, fmt::Write};
use tokio_postgres::Row;

pub const ORIGIN: &str = "https://econmingle.com";
pub type Photos = HashMap<i64, Photo>;
pub struct Photo {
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
    pub published: DateTime<Utc>,
    pub updated: DateTime<Utc>,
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
pub async fn photos(db: &deadpool_postgres::Client, stories: &[Story]) -> Result<Photos> {
    let ids: Vec<i64> = stories.iter().flat_map(|s| s.doc.media_ids()).collect();
    let mut map = Photos::new();
    if ids.is_empty() {
        return Ok(map);
    }
    for r in db.query("SELECT id,path,thumb,width,height,alt,caption,credit,description,filename,mime FROM media WHERE id=ANY($1)",&[&ids]).await?{
  let p=Photo{variants:HashMap::new(),id:r.get(0),path:r.get(1),thumb:r.get(2),width:r.get(3),height:r.get(4),alt:r.get(5),caption:r.get(6),credit:r.get(7),description:r.get(8),filename:r.get(9),mime:r.get(10)};
  map.insert(p.id,p);
 }
    for row in db
        .query(
            "SELECT media_id,path,width,height FROM resolved_variants WHERE media_id=ANY($1)",
            &[&ids],
        )
        .await?
    {
        if let Some(photo) = map.get_mut(&row.get::<_, i64>(0)) {
            photo.variants.insert(row.get(1), (row.get(2), row.get(3)));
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
pub fn description(doc: &Document) -> String {
    for candidate in [&doc.seo_description, &doc.excerpt] {
        if !candidate.trim().is_empty() {
            return candidate.trim().to_owned();
        }
    }
    doc.blocks
        .iter()
        .filter(|b| b.kind == "paragraph")
        .map(|b| text_only(&b.html))
        .find(|s| !s.trim().is_empty())
        .unwrap_or_else(|| doc.title.clone())
        .chars()
        .take(160)
        .collect()
}
pub fn main_image<'a>(d: &Document, p: &'a Photos) -> Option<&'a Photo> {
    d.featured
        .or_else(|| d.blocks.iter().find_map(|b| b.asset))
        .and_then(|key| p.get(&key))
}
pub fn iso(at: DateTime<Utc>) -> String {
    at.with_timezone(&time_kst())
        .to_rfc3339_opts(chrono::SecondsFormat::Secs, false)
}
pub fn date(at: DateTime<Utc>) -> String {
    at.with_timezone(&time_kst())
        .format("%Y.%m.%d %H:%M")
        .to_string()
}
fn img(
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
    let sources = responsive(
        f,
        selected.unwrap_or(&f.path),
        width,
        height,
        root,
        "(max-width: 800px) 92vw, 758px",
    );
    format!(r#"<img {attr}{sources} {extra} decoding="async">"#)
}
fn responsive(f: &Photo, main: &str, width: i32, height: i32, root: &str, sizes: &str) -> String {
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
    if group.len() < 2 || main.contains([',', ' ']) {
        return String::new();
    }
    let set = group
        .into_iter()
        .map(|(w, path)| format!("{root}{} {w}w", e(path)))
        .collect::<Vec<_>>()
        .join(", ");
    format!(r#" srcset="{set}" sizes="{sizes}""#)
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
    let sources = responsive(f, &f.path, width, height, "", sizes);
    let extra = if priority {
        r#"fetchpriority="high""#
    } else if large {
        ""
    } else {
        r#"loading="lazy""#
    };
    // The linked headline already describes these decorative thumbnails.
    format!(
        r#"<img src="{src}" width="{width}" height="{height}" alt=""{sources} {extra} decoding="async">"#
    )
}
pub fn body(d: &Document, photos: &Photos, amp: bool, absolute: bool) -> String {
    let mut html = String::new();
    let mut first = true;
    for b in &d.blocks {
        let mut inline = if b.kind == "legacy" {
            clean_preserved(&b.html)
        } else {
            clean_html(&b.html)
        };
        if !absolute {
            inline = inline.replace("href=\"https://econmingle.com/", "href=\"/");
        }
        match b.kind.as_str() {
            "paragraph" => write!(html, "<p>{inline}</p>").unwrap(),
            "heading" => {
                let lv = b.level.clamp(2, 6);
                write!(html, "<h{lv}>{inline}</h{lv}>").unwrap()
            }
            "quote" => write!(html, "<blockquote>{inline}</blockquote>").unwrap(),
            "list" => {
                html.push_str("<ul>");
                for part in inline.split("<br>") {
                    write!(html, "<li>{part}</li>").unwrap();
                }
                html.push_str("</ul>");
            }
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
                        write!(html, "<figcaption>{}</figcaption>", e(&note)).unwrap()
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
    connected(s, photos, amp, preview, &Context::default())
}
pub(crate) fn connected(
    s: &Story,
    photos: &Photos,
    amp: bool,
    preview: bool,
    context: &Context,
) -> String {
    let d = &s.doc;
    let title = if d.seo_title.trim().is_empty() {
        format!("{} - 이콘밍글", d.title)
    } else {
        d.seo_title.clone()
    };
    let desc = description(d);
    let url = format!("{ORIGIN}{}", s.path);
    let category = section(&d.category).unwrap_or("뉴스");
    let byline = if d.author.is_empty() {
        "이콘밍글 편집국"
    } else {
        d.author.as_str()
    };
    let image = main_image(d, photos);
    let posted = iso(s.published);
    let modified = iso(s.updated);
    let mut schema = json!({"@context":"https://schema.org","@type":"NewsArticle","@id":format!("{url}#article"),"headline":d.title,
 "datePublished":posted,"dateModified":modified,"description":desc,"mainEntityOfPage":{"@type":"WebPage","@id":url},
 "publisher":{"@type":"Organization","name":"이콘밍글","url":ORIGIN},"author":{"@type":"Person","name":byline},
 "inLanguage":"ko-KR","articleSection":category,"keywords":d.tags});
    let mut meta = format!(
        r#"<link rel="canonical" href="{}"><meta name="description" content="{}"><meta property="og:locale" content="ko_KR"><meta property="og:type" content="article"><meta property="og:site_name" content="이콘밍글"><meta property="og:title" content="{}"><meta property="og:description" content="{}"><meta property="og:url" content="{}"><meta property="article:published_time" content="{posted}"><meta property="article:modified_time" content="{modified}"><meta name="twitter:card" content="summary_large_image"><meta name="twitter:title" content="{}"><meta name="twitter:description" content="{}">"#,
        e(&url),
        e(&desc),
        e(&title),
        e(&desc),
        e(&url),
        e(&title),
        e(&desc)
    );
    if !amp {
        write!(meta, r#"<link rel="amphtml" href="{}?amp=1">"#, e(&url)).unwrap()
    }
    if !d.focus.is_empty() {
        write!(meta, r#"<meta name="keywords" content="{}">"#, e(&d.focus)).unwrap()
    }
    if let Some(pic) = image {
        let img = format!("{ORIGIN}{}", pic.path);
        schema["image"] =
            json!({"@type":"ImageObject","url":img,"width":pic.width,"height":pic.height});
        write!(meta,r#"<meta property="og:image" content="{}"><meta property="og:image:width" content="{}"><meta property="og:image:height" content="{}"><meta name="twitter:image" content="{}">"#,e(&img),pic.width,pic.height,e(&img)).unwrap()
    }
    let author = if let Some(p) = &context.profile {
        schema["author"]["url"] = json!(format!("{ORIGIN}{}", p.path));
        format!(r#"<a href="{}" rel="author">{}</a>"#, e(&p.path), e(byline))
    } else {
        e(byline)
    };
    let breadcrumbs = json!({"@context":"https://schema.org","@type":"BreadcrumbList",
    "@id":format!("{url}#breadcrumb"),"itemListElement":[
     {"@type":"ListItem","position":1,"name":"홈","item":format!("{ORIGIN}/")},
     {"@type":"ListItem","position":2,"name":category,"item":format!("{ORIGIN}/category/{}/",d.category)},
     {"@type":"ListItem","position":3,"name":d.title,"item":url}
    ]});
    meta.push_str(&edition::json_ld(&schema));
    meta.push_str(&edition::json_ld(&breadcrumbs));
    let tags = edition::tag_links(&d.tags, context);
    let action = if preview || amp {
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
    let article = body(d, photos, amp && !preview, false);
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
     <div class="line"><div class="by"><b>{author}</b><div class="dates"><span>입력 <time datetime="{posted}">{}</time></span>{changed}</div></div>{controls}</div>
     <div class="copy">{article}</div>{tags}</article>{related}</div>"#,
        e(&d.title),
        date(s.published)
    );
    edition::shell(
        &title,
        &meta,
        &content,
        Layout {
            amp,
            preview,
            tools: true,
            active: &d.category,
            ..Layout::default()
        },
    )
}
