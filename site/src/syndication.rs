use crate::{
    Result,
    domain::{escape as e, section, time_kst},
    render::{self, ORIGIN, Photo, Photos, Story, description, iso, main_image},
};
use axum::{
    http::header::{CONTENT_TYPE, ETAG},
    response::{IntoResponse, Response},
};
use chrono::Utc;
use deadpool_postgres::Client;
use std::{collections::HashSet, fmt::Write};

const XML: &str = r#"<?xml version="1.0" encoding="UTF-8"?>"#;
pub(crate) fn xml(out: String, mime: &str) -> Response {
    // Both the compressed and the identity representations share this validator.
    let tag = format!(r#"W/"{}""#, crate::store::digest(out.as_bytes()));
    (
        [
            (CONTENT_TYPE, format!("{mime}; charset=utf-8")),
            (ETAG, tag),
        ],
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
// WordPress applies typographic punctuation in syndicated titles but keeps the
// original characters in the editor and Google News sitemap.
fn headline(title: &str) -> String {
    let mut opening = true;
    let mut formatted = String::with_capacity(title.len());
    for c in title.replace("...", "…").chars() {
        formatted.push(match c {
            '"' if opening => '“',
            '"' => '”',
            '\'' if opening => '‘',
            '\'' => '’',
            _ => c,
        });
        opening = c.is_whitespace() || matches!(c, '(' | '[' | '{' | '—' | '–');
    }
    formatted
}

pub async fn feed(db: &Client, mode: &str) -> Result<Response> {
    let rows = db
        .query(
            "SELECT * FROM published ORDER BY published_at DESC,id DESC LIMIT 50",
            &[],
        )
        .await?;
    let path = if matches!(mode, "feed" | "rss2") {
        "/feed/".to_owned()
    } else {
        format!("/feed/{mode}/")
    };
    documents(db, mode, "이콘밍글", &path, &rows).await
}

pub async fn documents(
    db: &Client,
    mode: &str,
    label: &str,
    path: &str,
    rows: &[tokio_postgres::Row],
) -> Result<Response> {
    let stories = rows
        .iter()
        .map(render::unpack)
        .collect::<Result<Vec<_>>>()?;
    let pics = render::photos(db, &stories).await?;
    let figures = crate::figures::load(db, &stories).await?;
    let atom = mode == "atom";
    let partner = mode == "csfeed";
    let gallery_feed = mode == "mdfeed";
    let self_link = format!("{ORIGIN}{}", e(path));
    let name = e(label);
    let last = stories
        .iter()
        .map(|s| s.updated)
        .max()
        .unwrap_or_else(Utc::now);
    let description_text = "다양한 경제 정보와 뉴스가 모여 있는 이콘밍글";
    let mut out = if atom {
        format!(
            r#"{XML}<feed xmlns="http://www.w3.org/2005/Atom"><title>{name}</title><subtitle>{description_text}</subtitle><id>{self_link}</id><link href="{self_link}" rel="self"/><link href="{ORIGIN}/" rel="alternate"/><updated>{}</updated>"#,
            iso(last)
        )
    } else {
        format!(
            r#"{XML}<rss version="2.0" xmlns:atom="http://www.w3.org/2005/Atom" xmlns:media="http://search.yahoo.com/mrss/" xmlns:content="http://purl.org/rss/1.0/modules/content/" xmlns:dc="http://purl.org/dc/elements/1.1/" xmlns:dcterms="http://purl.org/dc/terms/"><channel><title>{name}</title><atom:link href="{self_link}" rel="self" type="application/rss+xml"/><link>{ORIGIN}</link><description>{description_text}</description><lastBuildDate>{}</lastBuildDate><language>ko-KR</language>"#,
            last.format("%a, %d %b %Y %H:%M:%S %z")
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
        let title = e(&headline(&s.doc.title));
        let author = e(&s.doc.author);
        let link = format!("{ORIGIN}{}", e(&s.path));
        let mut content =
            render::story_body(&s.doc, &pics, false, true, None, None, Some(&figures));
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
    Ok(xml(
        out,
        if atom {
            "application/atom+xml"
        } else {
            "application/rss+xml"
        },
    ))
}

// The channel includes the old approved attachment response. Article-specific
// feeds use the same visibility rules and page numbers as the HTML thread.
pub async fn comments(db: &Client, scope: Option<(i64, &str)>) -> Result<Response> {
    let key = scope.map(|s| s.0);
    let rows=db.query(r#"
      WITH newest AS (
        (SELECT c.id,c.article_id,c.posted,c.author,c.content,c.root_id,
           NULL::text guid,NULL::text feed_url,NULL::text headline
         FROM visible_comments c WHERE ($1::bigint IS NULL OR c.article_id=$1)
         ORDER BY c.posted DESC,c.id DESC LIMIT 50)
        UNION ALL
        (SELECT c.id,c.article_id,c.posted,c.author,c.content,NULL::bigint,d.guid,d.feed_url,d.headline
         FROM attachment_discussions d JOIN reader_comments c ON c.id=d.comment_id
         JOIN articles a ON a.id=c.article_id
         WHERE $1 IS NULL AND c.status='approved' AND a.live IS NOT NULL AND NOT a.in_trash
         ORDER BY c.posted DESC,c.id DESC LIMIT 50)
      )
      SELECT n.id,n.posted,n.author,n.content,n.feed_url,n.headline,
        coalesce(n.guid,i.guid) AS guid,p.path,p.doc->>'title' AS title,n.article_id,
        (SELECT count(*) FROM visible_comments x WHERE x.article_id=n.article_id AND x.parent IS NULL
           AND (x.posted,x.id)<(r.posted,r.id))/10+1 AS page
      FROM newest n JOIN published p ON p.id=n.article_id
        LEFT JOIN wp_imports i ON i.article_id=n.article_id
        LEFT JOIN reader_comments r ON r.id=n.root_id
      ORDER BY n.posted DESC,n.id DESC LIMIT 50
    "#,&[&key]).await?;
    let path = scope.map_or("/comments/".to_owned(), |(_, p)| e(p));
    let root = scope.map_or("/".to_owned(), |(_, p)| e(p));
    let mut out = format!(
        r#"{XML}<rss version="2.0" xmlns:atom="http://www.w3.org/2005/Atom" xmlns:dc="http://purl.org/dc/elements/1.1/" xmlns:content="http://purl.org/rss/1.0/modules/content/"><channel><title>이콘밍글의 댓글</title><atom:link href="{ORIGIN}{path}feed/" rel="self" type="application/rss+xml"/><link>{ORIGIN}{root}</link><description>이콘밍글 독자 의견</description>"#
    );
    for (index, r) in rows.into_iter().enumerate() {
        let id = r.get::<_, i64>("id");
        let date = r
            .get::<_, chrono::DateTime<Utc>>("posted")
            .format("%a, %d %b %Y %H:%M:%S +0000")
            .to_string();
        if index == 0 {
            write!(out, "<lastBuildDate>{date}</lastBuildDate>").unwrap();
        }
        let raw = r.get::<_, &str>("author");
        let name = if raw.trim().is_empty() {
            "익명".to_string()
        } else {
            e(raw)
        };
        let title = match r.get::<_, Option<&str>>("headline") {
            Some(label) => e(label),
            None => format!("{}에 대한 {name}의 댓글", e(&headline(r.get("title")))),
        };
        let link = e(&r.get::<_, Option<String>>("feed_url").unwrap_or_else(|| {
            format!(
                "{ORIGIN}{}comment-page-{}/#comment-{id}",
                r.get::<_, &str>("path"),
                r.get::<_, i64>("page")
            )
        }));
        let guid = e(&r
            .get::<_, Option<String>>("guid")
            .unwrap_or_else(|| format!("{ORIGIN}/?p={}", r.get::<_, i64>("article_id"))));
        let text = e(r.get("content"));
        let rich = safe_cdata(&format!("<p>{}</p>", text.replace('\n', "<br />")));
        write!(out,r#"<item><title>{title}</title><link>{link}</link><dc:creator>{name}</dc:creator><pubDate>{date}</pubDate><guid isPermaLink="false">{guid}#comment-{id}</guid><description>{text}</description><content:encoded>{rich}</content:encoded></item>"#).unwrap();
    }
    out.push_str("</channel></rss>");
    Ok(xml(out, "application/rss+xml"))
}
