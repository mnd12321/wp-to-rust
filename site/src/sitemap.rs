//! Search discovery for public revisions, including original WordPress image paths.
use crate::{Fault, Result, domain::escape as e, render::ORIGIN};
use axum::response::Response;
use deadpool_postgres::Client;
use jiff::Timestamp;
use std::fmt::Write;

const XML: &str = r#"<?xml version="1.0" encoding="UTF-8"?>"#;
const SM: &str = "http://www.sitemaps.org/schemas/sitemap/0.9";
// The captured site includes 201 articles per shard. The homepage is an extra row on shard one.
const PER_PAGE: i64 = 201;
const PER_NEWS: i64 = 1000;
fn number(path: &str, prefix: &str) -> Result<u32> {
    path.strip_prefix(prefix)
        .and_then(|s| s.strip_suffix(".xml"))
        .filter(|s| !s.starts_with('0') && s.bytes().all(|x| x.is_ascii_digit()))
        .and_then(|s| s.parse::<u32>().ok())
        .ok_or_else(Fault::not_found)
}
fn utc(t: Timestamp) -> String {
    t.strftime("%Y-%m-%dT%H:%M:%S+00:00").to_string()
}
fn entry(out: &mut String, tag: &str, path: &str, at: Option<Timestamp>) {
    write!(out, "<{tag}><loc>{ORIGIN}{}</loc>", e(path)).unwrap();
    if let Some(t) = at {
        write!(out, "<lastmod>{}</lastmod>", utc(t)).unwrap()
    }
    write!(out, "</{tag}>").unwrap()
}
async fn index(db: &Client) -> Result<String> {
    let mut out = format!(r#"{XML}<sitemapindex xmlns="{SM}">"#);
    let rows=db.query(r#"WITH ordered AS (
    SELECT (row_number() OVER(ORDER BY sort_time DESC,id DESC)-1)/$1::bigint+1 AS batch,updated
    FROM sitemap_entries
   ) SELECT batch,max(updated),max(max(updated)) OVER () FROM ordered GROUP BY batch ORDER BY batch"#,&[&PER_PAGE]).await?;
    if rows.is_empty() {
        entry(&mut out, "sitemap", "/post-sitemap1.xml", None);
    }
    for row in rows {
        let n: i64 = row.get(0);
        entry(
            &mut out,
            "sitemap",
            &format!("/post-sitemap{n}.xml"),
            row.get(if n == 1 { 2 } else { 1 }),
        );
    }
    let info = db
        .query_one(
            "SELECT (SELECT max(modified) FROM info_pages),(SELECT modified FROM info_location)",
            &[],
        )
        .await?;
    if let Some(last) = info.get::<_, Option<Timestamp>>(0) {
        entry(&mut out, "sitemap", "/page-sitemap.xml", Some(last));
    }
    let author_date: Option<Timestamp> = db
        .query_one("SELECT max(updated) FROM sitemap_byline", &[])
        .await?
        .get(0);
    if author_date.is_some() {
        entry(&mut out, "sitemap", "/author-sitemap.xml", author_date);
    }
    // Expiry, withdrawals and page shifts change these files without an edit
    // to the remaining stories. Omit the optional file lastmod. Each XML
    // response has its own ETag, including the empty first file.
    let news: i64 = db
        .query_one(
            "SELECT count(*) FROM sitemap_news(statement_timestamp())",
            &[],
        )
        .await?
        .get(0);
    entry(&mut out, "sitemap", "/news-sitemap.xml", None);
    let pages = (news + PER_NEWS - 1) / PER_NEWS;
    for n in 2..=pages {
        entry(&mut out, "sitemap", &format!("/news-sitemap{n}.xml"), None);
    }
    if let Some(last) = db
        .query_one("SELECT max(updated) FROM public_videos", &[])
        .await?
        .get::<_, Option<Timestamp>>(0)
    {
        entry(&mut out, "sitemap", "/video-sitemap.xml", Some(last));
    }
    if let Some(last) = info.get::<_, Option<Timestamp>>(1) {
        entry(&mut out, "sitemap", "/local-sitemap.xml", Some(last));
    }
    out.push_str("</sitemapindex>");
    Ok(out)
}
async fn news(db: &Client, path: &str, out: &mut String) -> Result<()> {
    let n = if path == "/news-sitemap.xml" {
        1
    } else {
        let page = number(path, "/news-sitemap")?;
        if page == 1 {
            return Err(Fault::not_found());
        }
        page
    };
    let offset = (i64::from(n) - 1) * PER_NEWS;
    let rows = db
        .query(
            r#"WITH page AS MATERIALIZED (
      SELECT * FROM sitemap_news(statement_timestamp())
      ORDER BY published_at DESC,id DESC LIMIT $1 OFFSET $2
    ) SELECT s.path,s.published_at,v.title
    FROM page s CROSS JOIN LATERAL (SELECT doc->>'title' AS title FROM versions WHERE article_id=s.id AND rev=s.live LIMIT 1) v
    ORDER BY s.published_at DESC,s.id DESC"#,
            &[&PER_NEWS, &offset],
        )
        .await?;
    if n > 1 && rows.is_empty() {
        return Err(Fault::not_found());
    }
    for row in rows {
        let path = e(row.get(0));
        let t = utc(row.get(1));
        let title = e(row.get(2));
        write!(out,r#"<url><loc>{ORIGIN}{path}</loc><news:news><news:publication><news:name>이콘밍글</news:name><news:language>ko</news:language></news:publication><news:publication_date>{t}</news:publication_date><news:title>{title}</news:title></news:news></url>"#).unwrap();
    }
    Ok(())
}
async fn articles(db: &Client, path: &str, out: &mut String) -> Result<()> {
    let n = number(path, "/post-sitemap")?;
    if n == 1 {
        let last = db
            .query_one("SELECT greatest((SELECT published_at FROM sitemap_entries ORDER BY published_at DESC LIMIT 1),(SELECT sort_time FROM sitemap_entries ORDER BY sort_time DESC LIMIT 1))", &[])
            .await?
            .get(0);
        entry(out, "url", "/", last);
    }
    let offset = (i64::from(n) - 1) * PER_PAGE;
    // Slice before loading JSON. Never replace a missing media URL with a guessed filename.
    let rows = db
        .query(
            r#"WITH page AS MATERIALIZED (
      SELECT * FROM sitemap_entries ORDER BY sort_time DESC,id DESC LIMIT $1 OFFSET $2
   ) SELECT p.path,p.updated,
     CASE WHEN w.article_id IS NOT NULL AND (p.live=1 OR w.signature=sitemap_assets(v.doc))
       THEN w.images
       ELSE ARRAY(SELECT m.path FROM unnest(sitemap_assets(v.doc)) WITH ORDINALITY AS ids(asset,ord)
                  JOIN media m ON m.id=ids.asset GROUP BY m.path ORDER BY min(ord))
     END AS images
   FROM page p CROSS JOIN LATERAL (SELECT doc FROM versions WHERE article_id=p.id AND rev=p.live LIMIT 1) v
   LEFT JOIN LATERAL (SELECT * FROM wp_sitemap_images WHERE article_id=p.id LIMIT 1) w ON true
   ORDER BY p.sort_time DESC,p.id DESC"#,
            &[&PER_PAGE, &offset],
        )
        .await?;
    if n > 1 && rows.is_empty() {
        return Err(Fault::not_found());
    }
    for row in rows {
        let path = e(row.get(0));
        let last = utc(row.get(1));
        write!(
            out,
            "<url><loc>{ORIGIN}{path}</loc><lastmod>{last}</lastmod>"
        )
        .unwrap();
        for image in row.get::<_, Vec<String>>(2) {
            write!(
                out,
                "<image:image><image:loc>{ORIGIN}{}</image:loc></image:image>",
                e(&image)
            )
            .unwrap();
        }
        out.push_str("</url>");
    }
    Ok(())
}
async fn information(db: &Client, out: &mut String) -> Result<()> {
    let rows = db
        .query(
            "SELECT path,modified,image FROM info_pages ORDER BY modified DESC,path",
            &[],
        )
        .await?;
    let first = rows.first().ok_or_else(Fault::not_found)?;
    entry(out, "url", "/", Some(first.get(1)));
    for row in rows {
        let path = e(row.get(0));
        let last = utc(row.get(1));
        write!(
            out,
            "<url><loc>{ORIGIN}{path}</loc><lastmod>{last}</lastmod>"
        )
        .unwrap();
        if let Some(src) = row.get::<_, Option<&str>>(2) {
            write!(
                out,
                "<image:image><image:loc>{ORIGIN}{}</image:loc></image:image>",
                e(src)
            )
            .unwrap()
        }
        out.push_str("</url>");
    }
    Ok(())
}
pub async fn serve(db: &Client, path: &str) -> Result<Response> {
    // XML stylesheets must work without a browser XSLT engine. Keep the
    // old XSL endpoints for previous XML copies and feed readers.
    if path.ends_with(".css") {
        let mut css = include_str!("sitemap.css").to_owned();
        let heading = match path {
            "/news-sitemap.css" => Some("이콘밍글  /  뉴스 사이트맵  ·  최근 48시간"),
            "/video-sitemap.css" => Some("이콘밍글  /  영상 사이트맵"),
            "/main-sitemap.css" => None,
            _ => return Err(Fault::not_found()),
        };
        if let Some(title) = heading {
            write!(css, "\ns|urlset {{ --title:\"{title}\"; }}").unwrap();
        }
        return Ok(crate::syndication::xml(css, "text/css"));
    }
    if path.ends_with(".xsl") {
        return Ok(crate::syndication::xml(
            include_str!("sitemap.xsl").into(),
            "text/xsl",
        ));
    }
    if path == "/locations.kml" {
        let row = db
            .query_opt("SELECT kml FROM info_location WHERE singleton", &[])
            .await?
            .ok_or_else(Fault::not_found)?;
        let raw: &str = row.get(0);
        // Keep a private browser from following the archived production stylesheet URL.
        let kml = raw.replace("//econmingle.com/main-sitemap.xsl", "/main-sitemap.xsl");
        return Ok(crate::syndication::xml(
            kml,
            "application/vnd.google-earth.kml+xml",
        ));
    }
    let body = if path == "/sitemap_index.xml" {
        index(db).await?
    } else {
        let mut out = if path == "/local-sitemap.xml" {
            format!(r#"{XML}<urlset xmlns="{SM}">"#)
        } else {
            let (kind, version) = if path.starts_with("/news-") {
                ("news", "0.9")
            } else if path == "/video-sitemap.xml" {
                ("video", "1.1")
            } else {
                ("image", "1.1")
            };
            let schema = format!("http://www.google.com/schemas/sitemap-{kind}/{version}");
            format!(
                r#"{XML}<urlset xmlns="{SM}" xmlns:{kind}="{schema}" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" xsi:schemaLocation="{SM} {SM}/sitemap.xsd {schema} {schema}/sitemap-{kind}.xsd">"#
            )
        };
        match path {
            p if p.starts_with("/news-sitemap") => news(db, path, &mut out).await?,
            "/page-sitemap.xml" => information(db, &mut out).await?,
            "/video-sitemap.xml" => crate::video::sitemap(db, &mut out).await?,
            "/local-sitemap.xml" => {
                let row = db
                    .query_opt("SELECT modified FROM info_location WHERE singleton", &[])
                    .await?
                    .ok_or_else(Fault::not_found)?;
                entry(&mut out, "url", "/locations.kml", Some(row.get(0)));
            }
            "/author-sitemap.xml" => {
                for row in db
                    .query(
                        "SELECT path,updated FROM sitemap_byline ORDER BY updated DESC,path",
                        &[],
                    )
                    .await?
                {
                    entry(&mut out, "url", row.get(0), row.get(1));
                }
            }
            _ => articles(db, path, &mut out).await?,
        }
        out.push_str("</urlset>");
        out
    };
    let kind = if path.starts_with("/news-") {
        "news"
    } else if path.starts_with("/video-") {
        "video"
    } else {
        "main"
    };
    let style = format!(r#"{XML}<?xml-stylesheet type="text/css" href="/{kind}-sitemap.css"?>"#);
    Ok(crate::syndication::xml(
        body.replacen(XML, &style, 1),
        "application/xml",
    ))
}
