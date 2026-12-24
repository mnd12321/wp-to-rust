//! Search and sharing metadata. Only the canonical URL, never the preview origin, is emitted.
use crate::{
    domain::{Document, escape as e, section},
    edition::{Profile, json_ld},
    render::{ORIGIN, Photos, Story, iso, text_only},
};
use serde_json::{Value, json};
use std::fmt::Write;
const SHARE_IMAGE: &str = "/wp-content/uploads/2023/10/이콘밍글-설명.jpg";

// Same preparation as draft save, without database access or revision creation.
pub async fn preview(
    axum::Json(mut doc): axum::Json<Document>,
) -> crate::Result<axum::Json<Value>> {
    doc.prepare(false)?;
    Ok(axum::Json(
        json!({"path":doc.path(),"title":title(&doc),"description":description(&doc)}),
    ))
}
// Preserve non-breaking spaces explicitly entered by an editor or read from
// WordPress, while trimming ordinary layout whitespace. Whitespace alone is empty.
fn explicit(value: &str) -> &str {
    if value.trim().is_empty() {
        ""
    } else {
        value.trim_matches(|c: char| c.is_whitespace() && c != '\u{a0}')
    }
}
pub fn title(doc: &Document) -> &str {
    match explicit(&doc.seo_title) {
        "" => &doc.title,
        title => title,
    }
}
#[test]
fn preserve_publisher_nonbreaking_space_in_explicit_search_titles() {
    let mut doc = Document {
        title: "기사 제목".to_owned(),
        ..Document::default()
    };
    for (text, expected) in [
        ("  ", "기사 제목"),
        ("\u{a0} ", "기사 제목"),
        ("  검색 제목 ", "검색 제목"),
        ("검색 제목\u{a0}", "검색 제목\u{a0}"),
        (" 검색 제목\u{a0} ", "검색 제목\u{a0}"),
    ] {
        doc.seo_title = text.to_owned();
        assert_eq!(title(&doc), expected);
    }
}

// The first keyword is editorial text, never a search expression. Only a
// visible paragraph can supply an automatic description, not a link target.
pub(crate) fn preferred_paragraph(
    blocks: &[crate::domain::Block],
    focus: &str,
) -> Option<(usize, String)> {
    let keyword = focus
        .split(',')
        .next()
        .unwrap_or_default()
        .trim()
        .to_lowercase();
    let mut first = None;
    for (i, block) in blocks
        .iter()
        .enumerate()
        .filter(|(_, b)| b.kind == "paragraph" && !b.archived_ad())
    {
        // Canonicalize line break tags before stripping markup. Adjacent lines
        // can contain separate numbers. Escaped examples must stay literal.
        let separated;
        let html = if block
            .html
            .as_bytes()
            .windows(3)
            .any(|s| s.eq_ignore_ascii_case(b"<br"))
        {
            separated = crate::domain::clean_html(&block.html).replace("<br>", " ");
            &separated
        } else {
            &block.html
        };
        let value = text_only(html)
            .split_whitespace()
            .collect::<Vec<_>>()
            .join(" ");
        if value.is_empty() {
            continue;
        }
        if keyword.is_empty() || value.to_lowercase().contains(&keyword) {
            return Some((i, value));
        }
        if first.is_none() {
            first = Some((i, value));
        }
    }
    first
}

fn inline_text(value: &str) -> String {
    value.split_ascii_whitespace().collect::<Vec<_>>().join(" ")
}

pub fn description(doc: &Document) -> String {
    let seo = explicit(&doc.seo_description);
    if !seo.is_empty() && !seo.contains("%excerpt%") {
        return inline_text(seo);
    }
    let excerpt = explicit(&doc.excerpt);
    if !excerpt.is_empty() {
        return inline_text(excerpt);
    }
    let first = preferred_paragraph(&doc.blocks, &doc.focus)
        .map(|(_, text)| text)
        .unwrap_or_else(|| doc.title.clone());
    let mut chars = first.chars();
    let mut snippet: String = chars.by_ref().take(160).collect();
    if chars.next().is_some_and(|c| !c.is_whitespace())
        && let Some((words, _)) = snippet.rsplit_once(' ')
        && words.chars().count() >= 110
    {
        snippet = words.to_string();
    }
    snippet.trim().to_owned()
}
// Count runs of letters in the published text, preserving Korean word
// boundaries and ignoring markup, URLs in attributes, ads and retired blocks.
fn reading_estimate(d: &Document) -> String {
    fn words(s: &str) -> usize {
        // Roman numerals have the Unicode alphabetic property but are numbers.
        s.split(|ch: char| !ch.is_alphabetic() || ch.is_numeric())
            .filter(|x| !x.is_empty())
            .count()
    }
    let count: usize = d
        .blocks
        .iter()
        .filter(|b| !b.archived_ad())
        .map(|b| {
            if b.kind == "image" {
                words(&b.caption) + words(&b.credit)
            } else if b.html.contains(['<', '&', '>']) {
                words(&text_only(&b.html))
            } else {
                words(&b.html)
            }
        })
        .sum();
    match count / 200 {
        0 => "1분 미만".to_owned(),
        n => format!("{n}분"),
    }
}
pub fn brand_image() -> Value {
    let url = format!("{ORIGIN}{SHARE_IMAGE}");
    json!({"@type":"ImageObject","@id":url,"url":url,"width":1200,"height":630,"caption":"이콘밍글","encodingFormat":"image/jpeg"})
}
pub fn image_tags(image: &Value) -> String {
    let src = e(image["url"].as_str().unwrap_or_default());
    let alternate = e(image["caption"].as_str().unwrap_or_default());
    let mime = e(image["encodingFormat"].as_str().unwrap_or_default());
    let mut result = format!(
        r#"<meta property="og:image" content="{src}"><meta property="og:image:secure_url" content="{src}"><meta property="og:image:width" content="{}"><meta property="og:image:height" content="{}"><meta name="twitter:image" content="{src}">"#,
        image["width"], image["height"]
    );
    if !alternate.is_empty() {
        write!(result,r#"<meta property="og:image:alt" content="{alternate}"><meta name="twitter:image:alt" content="{alternate}">"#).unwrap();
    }
    if !mime.is_empty() {
        write!(
            result,
            r#"<meta property="og:image:type" content="{mime}">"#
        )
        .unwrap()
    }
    result
}
pub(crate) fn website(publisher: Option<&Value>) -> Value {
    let mut site = json!({"@type":"WebSite","@id":format!("{ORIGIN}/#website"),"url":format!("{ORIGIN}/"),"name":"이콘밍글","inLanguage":"ko-KR",
       "publisher":{"@type":["NewsMediaOrganization","Organization"],"@id":format!("{ORIGIN}/#organization"),"name":"이콘밍글","url":format!("{ORIGIN}/")}});
    site["alternateName"] = site["name"].clone();
    if let Some(org) = publisher {
        site["publisher"] = org.clone()
    }
    site
}
pub fn article(s: &Story, photos: &Photos, profile: Option<&Profile>, amp: bool) -> String {
    article_with_comments(s, photos, profile, amp, None, None, None, None)
}
pub(crate) fn article_with_comments(
    s: &Story,
    photos: &Photos,
    profile: Option<&Profile>,
    amp: bool,
    comments: Option<i64>,
    publisher: Option<&Value>,
    sharing_card: Option<&Value>,
    video_ids: Option<crate::video::PublicationIds>,
) -> String {
    let d = &s.doc;
    let category = section(&d.category).unwrap_or("뉴스");
    let url = format!("{ORIGIN}{}", s.path);
    let text = description(d);
    let title = e(title(d));
    let desc = e(&text);
    let posted = iso(s.published);
    let modified = iso(s.updated);
    let link = e(&url);
    let mut result = format!(
        r#"<link rel="canonical" href="{link}"><meta name="description" content="{desc}"><meta property="og:locale" content="ko_KR"><meta property="og:type" content="article"><meta property="og:site_name" content="이콘밍글"><meta property="og:title" content="{title}"><meta property="og:description" content="{desc}"><meta property="og:url" content="{link}"><meta property="article:section" content="{category}"><meta property="article:published_time" content="{posted}"><meta property="article:modified_time" content="{modified}"><meta name="twitter:card" content="summary_large_image"><meta name="twitter:title" content="{title}"><meta name="twitter:description" content="{desc}">"#
    );
    let name = if d.author.is_empty() {
        "이콘밍글 편집국"
    } else {
        &d.author
    };
    write!(result,r#"<meta name="twitter:site" content="@econmingle"><meta name="twitter:creator" content="@econmingle"><meta name="twitter:label1" content="작성자"><meta name="twitter:data1" content="{}"><meta name="twitter:label2" content="읽을 시간"><meta name="twitter:data2" content="{}">"#,e(name),reading_estimate(d)).unwrap();
    if s.id > 0 {
        write!(result,r#"<link rel="shortlink" href="{ORIGIN}/?p={}"><link rel="alternate" type="application/rss+xml" href="{link}feed/" title="{title} 댓글 RSS">"#,s.id).unwrap();
    }
    if !amp {
        write!(result, r#"<link rel="amphtml" href="{link}?amp=1">"#).unwrap()
    }
    let keywords = d.focus.trim();
    if !keywords.is_empty() {
        write!(
            result,
            r#"<meta name="keywords" content="{}">"#,
            e(keywords)
        )
        .unwrap()
    }
    for tag in &d.tags {
        write!(
            result,
            r#"<meta property="article:tag" content="{}">"#,
            e(tag)
        )
        .unwrap()
    }
    // A missing featured image on existing articles uses the site's recorded sharing card.
    let picture = if let Some(pic) = d.featured.and_then(|id| photos.get(&id)) {
        let src = format!("{ORIGIN}{}", pic.path);
        let label = if pic.alt.is_empty() {
            &d.title
        } else {
            &pic.alt
        };
        json!({"@type":"ImageObject","@id":src,"url":src,"width":pic.width,"height":pic.height,
        "caption":label,"encodingFormat":pic.mime,"inLanguage":"ko-KR"})
    } else {
        brand_image()
    };
    // NewsArticle keeps the full-sized cover even when the archived OG and Twitter image is smaller.
    result.push_str(&image_tags(sharing_card.unwrap_or(&picture)));
    let mut author = if d.author.is_empty() {
        json!({"@type":"Organization","name":"이콘밍글 편집국"})
    } else {
        json!({"@type":"Person","name":d.author})
    };
    if let Some(p) = profile {
        let path = format!("{ORIGIN}{}", p.path);
        author["url"] = json!(path);
        author["@id"] = json!(path);
        if !p.summary.is_empty() {
            author["description"] = json!(p.summary)
        }
    }
    let mut homepage = website(publisher);
    let org = homepage["publisher"].take();
    let company = json!({"@id":org["@id"]});
    homepage["publisher"] = company.clone();
    if author["@type"] == "Person" {
        author["worksFor"] = company.clone()
    }
    let year = posted[..4].parse::<i32>().unwrap_or_default();
    let page = json!({"@type":"WebPage","@id":format!("{url}#webpage"),"url":url,"name":d.title,"inLanguage":"ko-KR",
        "datePublished":posted,"dateModified":modified,"isPartOf":homepage,"primaryImageOfPage":{"@id":picture["@id"]},
        "breadcrumb":{"@id":format!("{url}#breadcrumb")}});
    // The original graph used every assigned section, while the URL and
    // Open Graph card have a single primary section.
    let mut sections: Vec<_> = d
        .categories
        .iter()
        .filter_map(|slug| section(slug))
        .collect();
    sections.push(category);
    sections.sort_unstable();
    sections.dedup();
    // Keep literal headline text, including a publisher suffix when that is
    // the only editorial override. Drop legacy C0 controls from JSON-LD.
    let headline: String = if d.seo_title.strip_suffix(" - 이콘밍글") == Some(&d.title) {
        &d.seo_title
    } else {
        &d.title
    }
    .chars()
    .filter(|c| !c.is_ascii_control() || c.is_ascii_whitespace())
    .collect();
    let article_id = match video_ids {
        Some(ids) => format!("{url}#schema-{}", ids.article),
        None => format!("{url}#richSnippet"),
    };
    let mut schema = json!({"@context":"https://schema.org","@type":"NewsArticle","@id":article_id,
        "url":url,"headline":headline,"name":headline,"inLanguage":"ko-KR","description":text,"image":picture,
        "datePublished":posted,"dateModified":modified,"mainEntityOfPage":page,"publisher":org,"copyrightHolder":company,"copyrightYear":year,"isPartOf":{"@id":page["@id"]},
        "author":author,"articleSection":sections.join(", ")});
    if !keywords.is_empty() && !video_ids.is_some_and(|ids| ids.omit_keywords) {
        schema["keywords"] = json!(keywords);
    }
    let crumbs = json!({"@context":"https://schema.org","@type":"BreadcrumbList","@id":format!("{url}#breadcrumb"),
    "itemListElement":[
      {"@type":"ListItem","position":1,"name":"홈","item":format!("{ORIGIN}/")},
      {"@type":"ListItem","position":2,"name":category,"item":format!("{ORIGIN}/category/{}/",d.category)},
      {"@type":"ListItem","position":3,"name":d.title,"item":url}
    ]});
    if let Some(total) = comments {
        schema["commentCount"] = json!(total);
    }
    result.push_str(&json_ld(&schema));
    result.push_str(&json_ld(&crumbs));
    result
}
