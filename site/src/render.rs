use crate::{
    Result,
    domain::{Document, clean_html, clean_preserved, escape as e, plain, section, time_kst},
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
    let small = if width > 480 && width >= height {
        format!(
            r#" srcset="{root}{} 480w, {root}{src} {width}w" sizes="(max-width: 780px) 94vw, 730px""#,
            e(&f.thumb)
        )
    } else {
        String::new()
    };
    format!(r#"<img {attr}{small} {extra} decoding="async">"#)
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
const CSS: &str = include_str!("news.css");
const AMP: &str = include_str!("amp.html");
fn shell(title: &str, extra: &str, body: &str, amp: bool, preview: bool) -> String {
    // The editor cannot load third-party scripts. Its static AMP preview
    // uses native images to avoid the AMP runtime's hidden boilerplate.
    let static_amp = amp && preview;
    let amp = amp && !preview;
    let flag = if amp { " amp" } else { "" };
    let styles = if amp {
        format!("{AMP}<style amp-custom>{CSS}</style>")
    } else {
        format!("<style>{CSS}</style>")
    };
    let label = if static_amp {
        "AMP 정적 미리보기"
    } else if preview {
        "미리보기"
    } else {
        "개발 사이트"
    };
    let nav = if preview {
        String::new()
    } else {
        r#"<a href="/desk">편집실로 돌아가기</a>"#.into()
    };
    format!(
        r##"<!doctype html><html{flag} lang="ko"><head><meta charset="utf-8"><link rel="icon" href="data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 32 32'%3E%3Crect width='32' height='32' rx='6' fill='%23165ccc'/%3E%3Cpath fill='white' d='M7 8h18l-4 4H7zm0 6h14l-4 4H7zm0 6h18l-4 4H7z'/%3E%3C/svg%3E"><meta name="viewport" content="width=device-width,minimum-scale=1,initial-scale=1"><meta name="robots" content="noindex,nofollow"><title>{}</title>{extra}{styles}</head><body>
 <div class="private"><div><span>{label} · 외부에 발행되지 않습니다</span>{nav}</div></div>
 <header><div class="mast"><a class="brand" href="/">이콘밍글</a><nav><a href="/">최신</a><a href="/category/economy/">경제</a><a href="/category/car/">자동차</a></nav></div></header>
 <main>{body}</main><footer><a class="brand" href="/">이콘밍글</a><span>개발용 기사 열람</span></footer>
 </body></html>"##,
        e(title)
    )
}

pub fn article(s: &Story, photos: &Photos, amp: bool, preview: bool) -> String {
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
    let ld = schema
        .to_string()
        .replace('<', "\\u003c")
        .replace('>', "\\u003e")
        .replace('&', "\\u0026");
    write!(meta, r#"<script type="application/ld+json">{ld}</script>"#).unwrap();
    let tags = d
        .tags
        .iter()
        .map(|t| format!("<span>#{}</span>", e(t)))
        .collect::<String>();
    let action = if preview || amp {
        String::new()
    } else {
        format!(r#"<a href="/desk/edit/{}">기사 편집</a>"#, s.id)
    };
    let content = format!(
        r#"<article><a class="kicker" href="/category/{}/">{category}</a><h1>{}</h1><div class="line"><b>{}</b><time datetime="{posted}">{}</time>{action}</div><div class="copy">{}</div><div class="tags">{tags}</div></article>"#,
        e(&d.category),
        e(&d.title),
        e(byline),
        date(s.published),
        body(d, photos, amp && !preview, false)
    );
    shell(&title, &meta, &content, amp, preview)
}
pub fn list(
    stories: &[Story],
    photos: &Photos,
    title: &str,
    home: bool,
    previous: &str,
    next: &str,
) -> String {
    let mut html = format!(r#"<section class="listing"><h1>{}</h1>"#, e(title));
    for (index, s) in stories.iter().enumerate() {
        let d = &s.doc;
        let image = main_image(d, photos)
            .map(|p| img(p, &p.alt, None, false, false, index == 0))
            .unwrap_or_else(|| "<div class=\"blank\">이콘밍글</div>".into());
        write!(html,r#"<a class="story" href="{}"><div class="pic">{image}</div><div><span class="kicker">{}</span><h2>{}</h2><p>{}</p><small>{} &nbsp; {}</small></div></a>"#,
 e(&s.path),section(&d.category).unwrap_or("뉴스"),e(&d.title),e(&description(d)),e(&d.author),date(s.published)).unwrap();
    }
    if stories.is_empty() {
        html.push_str(r#"<p class="empty">아직 발행한 기사가 없습니다. <a href="/desk/new">첫 글 작성</a></p>"#)
    }
    html.push_str("<nav class=\"pages\">");
    for (href, label) in [(previous, "이전 페이지"), (next, "다음 페이지")] {
        if !href.is_empty() {
            write!(html, "<a href=\"{}\">{label}</a>", e(href)).unwrap()
        }
    }
    html.push_str("</nav></section>");
    let head = if home {
        r#"<link rel="canonical" href="https://econmingle.com/">"#
    } else {
        ""
    };
    shell(&format!("{title} - 이콘밍글"), head, &html, false, false)
}
pub fn missing(gone: bool) -> String {
    let what = if gone {
        "삭제된 기사입니다."
    } else {
        "페이지를 찾을 수 없습니다."
    };
    shell(
        what,
        "",
        &format!(
            r#"<section class="empty"><h1>{what}</h1><a href="/">최신 기사 보기</a></section>"#
        ),
        false,
        false,
    )
}
