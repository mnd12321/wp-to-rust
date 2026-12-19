use crate::{
    Fault, Result,
    domain::{escape as e, section, time_kst},
    render::{self, ORIGIN, Photo, Photos, Story, body, description, iso, main_image},
};
use axum::{
    http::header::CONTENT_TYPE,
    response::{IntoResponse, Response},
};
use chrono::{DateTime, Utc};
use deadpool_postgres::Client;
use std::{collections::HashSet, fmt::Write};

const XML: &str = r#"<?xml version="1.0" encoding="UTF-8"?>"#;
const SM: &str = "http://www.sitemaps.org/schemas/sitemap/0.9";
fn xml(out: String, kind: &str) -> Response {
    (
        [(
            CONTENT_TYPE,
            format!("application/{kind}+xml; charset=utf-8"),
        )],
        out,
    )
        .into_response()
}
fn safe_cdata(s: &str) -> String {
    format!("<![CDATA[{}]]>", s.replace("]]>", "]]]]><![CDATA[>"))
}
fn media_tag(p: &Photo) -> String {
    format!(
        r#"<media:content url="{ORIGIN}{}" type="{}" width="{}" height="{}"/>"#,
        e(&p.path),
        e(&p.mime),
        p.width,
        p.height
    )
}
fn gallery(s: &Story, pics: &Photos) -> String {
    let mut seen = HashSet::new();
    let mut selected = Vec::new();
    for block in &s.doc.blocks {
        if block.kind != "image" {
            continue;
        }
        if let Some(p) = block.asset.and_then(|k| pics.get(&k))
            && p.description.trim().chars().count() >= 200
            && seen.insert(p.id)
        {
            selected.push(p)
        }
    }
    if !(4..=200).contains(&selected.len()) {
        return String::new();
    }
    let mut group = String::from("<media:group>");
    for p in selected {
        let title = [&p.alt, &p.caption, &p.filename]
            .into_iter()
            .find(|t| !t.trim().is_empty())
            .unwrap_or(&p.filename);
        let credit = if p.credit.is_empty() {
            &s.doc.author
        } else {
            &p.credit
        };
        write!(group,r#"<media:content url="{ORIGIN}{}" type="{}" width="{}" height="{}"><media:title>{}</media:title><media:description>{}</media:description><media:credit>{}</media:credit></media:content>"#,
   e(&p.path),e(&p.mime),p.width,p.height,e(title),e(&p.description),e(credit)).unwrap();
    }
    group.push_str("</media:group>");
    group
}
fn related(s: &Story, all: &[Story]) -> String {
    let mut links = String::new();
    for other in all
        .iter()
        .filter(|t| s.id != t.id && s.doc.category == t.doc.category)
        .take(3)
    {
        write!(
            links,
            r#"<li><a href="{ORIGIN}{}">{}</a></li>"#,
            e(&other.path),
            e(&other.doc.title)
        )
        .unwrap();
    }
    if links.is_empty() {
        links
    } else {
        format!("<h3>관련 기사</h3><ul>{links}</ul>")
    }
}
pub async fn feed(db: &Client, mode: &str) -> Result<Response> {
    let rows = db
        .query(
            "SELECT * FROM published ORDER BY published_at DESC,id DESC LIMIT 50",
            &[],
        )
        .await?;
    let stories = rows
        .iter()
        .map(render::unpack)
        .collect::<Result<Vec<_>>>()?;
    let pics = render::photos(db, &stories).await?;
    let atom = mode == "atom";
    let partner = mode == "csfeed";
    let gallery_feed = mode == "mdfeed";
    let mut out = if atom {
        let last = stories
            .iter()
            .map(|s| s.updated)
            .max()
            .unwrap_or_else(Utc::now);
        format!(
            r#"{XML}<feed xmlns="http://www.w3.org/2005/Atom"><title>이콘밍글</title><id>{ORIGIN}/</id><link href="{ORIGIN}/feed/atom/" rel="self"/><updated>{}</updated>"#,
            iso(last)
        )
    } else {
        format!(
            r#"{XML}<rss version="2.0" xmlns:media="http://search.yahoo.com/mrss/" xmlns:content="http://purl.org/rss/1.0/modules/content/" xmlns:dc="http://purl.org/dc/elements/1.1/" xmlns:dcterms="http://purl.org/dc/terms/"><channel><title>이콘밍글</title><link>{ORIGIN}/</link><description>이콘밍글 최신 기사</description><language>ko-KR</language>"#
        )
    };
    for s in &stories {
        let group = if gallery_feed {
            gallery(s, &pics)
        } else {
            String::new()
        };
        if gallery_feed && group.is_empty() {
            continue;
        }
        let guid = if partner || gallery_feed {
            s.id.to_string()
        } else {
            format!("{ORIGIN}/?p={}", s.id)
        };
        let title = e(&s.doc.title);
        let author = e(&s.doc.author);
        let link = format!("{ORIGIN}{}", e(&s.path));
        let mut content = body(&s.doc, &pics, false, true);
        if partner {
            content.push_str(&related(s, &stories));
        }
        if atom {
            write!(out,r#"<entry><title>{title}</title><link href="{link}"/><id>{guid}</id><published>{}</published><updated>{}</updated><author><name>{author}</name></author><content type="html">{}</content></entry>"#,iso(s.published),iso(s.updated),e(&content)).unwrap();
            continue;
        }
        let date = if gallery_feed {
            iso(s.published)
        } else if partner {
            s.published
                .with_timezone(&time_kst())
                .format("%a, %d %b %Y %H:%M:%S %z")
                .to_string()
        } else {
            s.published.format("%a, %d %b %Y %H:%M:%S %z").to_string()
        };
        write!(out,r#"<item><title>{title}</title><link>{link}</link><guid isPermaLink="false">{guid}</guid><dc:creator>{author}</dc:creator><pubDate>{date}</pubDate>"#).unwrap();
        for name in s
            .doc
            .categories
            .iter()
            .filter_map(|k| section(k))
            .chain(s.doc.tags.iter().map(String::as_str))
        {
            write!(out, "<category>{}</category>", e(name)).unwrap();
        }
        if gallery_feed {
            write!(
                out,
                "<dcterms:modified>{}</dcterms:modified>{group}",
                iso(s.updated)
            )
            .unwrap();
        } else {
            if partner && let Some(p) = main_image(&s.doc, &pics) {
                out.push_str(&media_tag(p))
            }
            write!(
                out,
                "<description>{}</description><content:encoded>{}</content:encoded>",
                e(&description(&s.doc)),
                safe_cdata(&content)
            )
            .unwrap();
        }
        out.push_str("</item>");
    }
    out.push_str(if atom { "</feed>" } else { "</channel></rss>" });
    Ok(xml(out, if atom { "atom" } else { "rss" }))
}

pub async fn sitemap(db: &Client, path: &str) -> Result<Response> {
    let row = db
        .query_one("SELECT count(*)+1,max(updated) FROM published", &[])
        .await?;
    let count: i64 = row.get(0);
    let last: Option<DateTime<Utc>> = row.get(1);
    let max = (count + 199) / 200;
    if path == "/sitemap_index.xml" {
        let mut out = format!(r#"{XML}<sitemapindex xmlns="{SM}">"#);
        for name in (1..=max)
            .map(|num| format!("post-sitemap{num}.xml"))
            .chain(["news-sitemap.xml".into()])
        {
            write!(out, "<sitemap><loc>{ORIGIN}/{name}</loc></sitemap>").unwrap()
        }
        out.push_str("</sitemapindex>");
        return Ok(([(CONTENT_TYPE, "application/xml; charset=utf-8")], out).into_response());
    }
    let news = path == "/news-sitemap.xml";
    let mut out = format!(
        r#"{XML}<urlset xmlns="{SM}" xmlns:image="http://www.google.com/schemas/sitemap-image/1.1" xmlns:news="http://www.google.com/schemas/sitemap-news/0.9">"#
    );
    let rows = if news {
        db.query("SELECT * FROM published WHERE published_at>=now()-interval '2 days' AND published_at<=now() ORDER BY published_at DESC,id DESC LIMIT 1000",&[]).await?
    } else {
        let num = path
            .strip_prefix("/post-sitemap")
            .and_then(|s| s.strip_suffix(".xml"))
            .and_then(|s| s.parse::<i64>().ok())
            .filter(|n| *n > 0 && *n <= max)
            .ok_or_else(Fault::not_found)?;
        if num == 1 {
            let d = last
                .map(|at| format!("<lastmod>{}</lastmod>", at.to_rfc3339()))
                .unwrap_or_default();
            write!(out, "<url><loc>{ORIGIN}/</loc>{d}</url>").unwrap();
        }
        let limit: i64 = if num == 1 { 199 } else { 200 };
        db.query(
            "SELECT * FROM published ORDER BY published_at DESC,id DESC LIMIT $1 OFFSET $2",
            &[&limit, &((num * 200 - 201).max(0))],
        )
        .await?
    };
    let stories = rows
        .iter()
        .map(render::unpack)
        .collect::<Result<Vec<_>>>()?;
    let pics = render::photos(db, &stories).await?;
    for s in &stories {
        write!(out, "<url><loc>{ORIGIN}{}</loc>", e(&s.path)).unwrap();
        if news {
            write!(out,"<news:news><news:publication><news:name>이콘밍글</news:name><news:language>ko</news:language></news:publication><news:publication_date>{}</news:publication_date><news:title>{}</news:title></news:news>",iso(s.published),e(&s.doc.title)).unwrap();
        } else {
            write!(out, "<lastmod>{}</lastmod>", s.updated.to_rfc3339()).unwrap();
            for p in s.doc.media_ids().iter().filter_map(|id| pics.get(id)) {
                write!(
                    out,
                    "<image:image><image:loc>{ORIGIN}{}</image:loc></image:image>",
                    e(&p.path)
                )
                .unwrap()
            }
        }
        out.push_str("</url>");
    }
    out.push_str("</urlset>");
    Ok(([(CONTENT_TYPE, "application/xml; charset=utf-8")], out).into_response())
}
