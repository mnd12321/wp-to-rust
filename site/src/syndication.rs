use crate::{
    Result,
    domain::{escape as e, kst, section},
    render::{self, ORIGIN, Photo, Photos, Story, description, iso, main_image},
};
use axum::{
    http::header::{CONTENT_TYPE, ETAG},
    response::{IntoResponse, Response},
};
use deadpool_postgres::Client;
use jiff::Timestamp;
use std::{collections::HashSet, fmt::Write};

const XML: &str = r#"<?xml version="1.0" encoding="UTF-8"?>"#;
pub(crate) fn xml(out: String, mime: &str) -> Response {
    // XML 1.0 section 2.2. Filter the entire document, including CDATA, attributes,
    // related cards and reader comments. A space cannot join digits or form
    // an accidental CDATA terminator. Valid output keeps its allocation.
    let forbidden = |c: char| matches!(c, '\x00'..='\x08'|'\x0b'..='\x0c'|'\x0e'..='\x1f'|'\u{fffe}'|'\u{ffff}');
    let out = if out.contains(forbidden) {
        out.replace(forbidden, " ")
    } else {
        out
    };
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
#[cfg(test)]
mod xml_response {
    use super::*;
    #[test]
    fn dormant_imported_ad_does_not_count_as_copy() {
        let mut doc:crate::domain::Document=serde_json::from_value(serde_json::json!({
            "title":"편집 검증","category":"car","author":"기자","slug":"example",
            "blocks":[
             {"kind":"paragraph","html":"[with_ad type=\"1\"]","sourceKey":"a".repeat(64)},
             {"kind":"paragraph","html":"[with_ad type=\"2\"]","sourceKey":"b".repeat(64)},
             {"kind":"paragraph","html":"첫 문장입니다."},
             {"kind":"paragraph","html":"문장 안의 [with_ad type=\"1\"] 예시","sourceKey":"c".repeat(64)}
            ]
        })).unwrap();
        doc.prepare(false).unwrap();
        let saved = doc.blocks.clone();
        let marker = r#"[with_ad type="1"]"#;
        for amp in [false, true] {
            for absolute in [false, true] {
                let body = render::body(&doc, &Photos::new(), amp, absolute);
                assert!(
                    body.starts_with("<p>첫 문장입니다.</p>"),
                    "unexpected prefix {body}"
                );
                assert_eq!(body.matches(marker).count(), 1);
                assert!(!body.contains(r#"[with_ad type="2"]"#));
            }
        }
        assert_eq!(description(&doc), "첫 문장입니다.");
        assert_eq!(saved, doc.blocks);
        let now = Timestamp::now();
        let mut s = Story {
            id: 1,
            path: "/car/example/".into(),
            doc,
            published: now,
            updated: now,
        };
        assert!(excerpt(&s, None, "/").starts_with("첫 문장입니다."));
        s.doc.blocks[0].source_key = None;
        assert!(
            render::body(&s.doc, &Photos::new(), false, false)
                .starts_with(&format!("<p>{marker}</p>"))
        );
    }

    #[tokio::test]
    async fn only_xml_10_characters_are_emitted_and_the_tag_hashes_served_bytes() {
        let input = "<![CDATA[한글\t\u{0008}34]]\u{001f}> \r\n🙂\u{fffe}\u{ffff}\u{fffd}]]>";
        let expected = "<![CDATA[한글\t 34]] > \r\n🙂  \u{fffd}]]>";
        for mime in [
            "application/rss+xml",
            "application/atom+xml",
            "application/xml",
        ] {
            let response = xml(input.to_owned(), mime);
            let tag = response.headers()[ETAG].clone();
            let bytes = axum::body::to_bytes(response.into_body(), 1024)
                .await
                .unwrap();
            assert_eq!(&bytes[..], expected.as_bytes());
            assert_eq!(
                tag,
                format!(r#"W/"{}""#, crate::store::digest(expected.as_bytes()))
            );
        }
    }

    #[tokio::test]
    async fn permitted_boundary_characters_and_cdata_splitting_are_preserved() {
        let input =
            safe_cdata("\t\n\r \u{007f}\u{0080}\u{d7ff}\u{e000}\u{fffd}\u{10000}\u{10ffff}]]>끝");
        let response = xml(input.clone(), "application/rss+xml");
        let bytes = axum::body::to_bytes(response.into_body(), 1024)
            .await
            .unwrap();
        assert_eq!(&bytes[..], input.as_bytes());
        assert!(input.contains("]]]]><![CDATA[>끝"));
    }
}

fn safe_cdata(s: &str) -> String {
    format!("<![CDATA[{}]]>", s.replace("]]>", "]]]]><![CDATA[>"))
}
fn media_tag(p: &Photo) -> String {
    format!(
        r#"<media:content url="{ORIGIN}{}" type="{}" medium="image" width="{}" height="{}"/>"#,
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
fn related(s: &Story, all: &[tokio_postgres::Row]) -> String {
    let mut links = String::new();
    for other in all
        .iter()
        .filter(|t| s.id != t.get::<_, i64>("id") && s.doc.category == t.get::<_, &str>("section"))
        .take(3)
    {
        let name: String = headline(other.get("title"))
            .chars()
            .filter(|c| !matches!(*c, '\u{1f000}'..='\u{1f6ff}'))
            .collect();
        write!(
            links,
            r#"<li><a href="{ORIGIN}{}" target="_blank" rel="noopener">{}</a></li>"#,
            e(other.get("path")),
            e(&name)
        )
        .unwrap();
    }
    if links.is_empty() {
        links
    } else {
        format!("<h3>실시간 인기기사</h3><ul>{links}</ul>")
    }
}

// GeneratePress's feed excerpt uses the featured caption followed by twenty
// words of text in total. Front-page search descriptions are a separate field.
fn excerpt(s: &Story, photo: Option<&Photo>, url: &str) -> String {
    if !s.doc.excerpt.trim().is_empty() {
        return e(&render::text_only(&s.doc.excerpt));
    }
    let mut source = photo.map(|p| p.caption.clone()).unwrap_or_default();
    for block in &s.doc.blocks {
        if block.archived_ad() {
            continue;
        }
        if matches!(
            block.kind.as_str(),
            "paragraph" | "heading" | "list" | "quote"
        ) {
            source.push(' ');
            source.push_str(&render::text_only(&block.html));
            if source.split_whitespace().nth(20).is_some() {
                break;
            }
        }
    }
    let mut words = source.split_whitespace();
    let preview = words.by_ref().take(20).collect::<Vec<_>>().join(" ");
    if preview.is_empty() {
        return e(&description(&s.doc));
    }
    let summary = e(&headline(&preview));
    if words.next().is_none() {
        return summary;
    }
    let title = e(&headline(&s.doc.title));
    let url = format!("{url}#more-{}", s.id);
    format!(
        r#"{summary} ... <p class="read-more-container"><a title="{title}" class="read-more button" href="{url}" aria-label="{title}에 대해 더 자세히 알아보세요">Read more</a></p>"#
    )
}

fn terms(story: &Story, atom: bool) -> String {
    let mut buf = String::new();
    let mut categories = story
        .doc
        .categories
        .iter()
        .filter_map(|k| section(k))
        .collect::<Vec<_>>();
    if categories.is_empty()
        && let Some(part) = section(&story.doc.category)
    {
        categories.push(part);
    }
    categories.sort_unstable();
    let mut tags = story
        .doc
        .tags
        .iter()
        .map(String::as_str)
        .collect::<Vec<_>>();
    tags.sort_unstable();
    for text in categories.into_iter().chain(tags) {
        if atom {
            write!(buf, r#"<category scheme="{ORIGIN}" term="{}"/>"#, e(text)).unwrap();
        } else {
            write!(buf, "<category>{}</category>", e(text)).unwrap();
        }
    }
    buf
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
    // Apply current exclusions before LIMIT, load version documents only for that slice.
    let rows = db
        .query(
            "WITH latest_rules AS MATERIALIZED (SELECT article_id,headline,mode,at FROM feed_rules),
             front AS MATERIALIZED (
                SELECT id,live,published_at FROM articles
                WHERE live IS NOT NULL AND NOT in_trash AND published_at<=statement_timestamp()
                 AND id NOT IN (SELECT article_id FROM latest_rules WHERE mode='remove' AND article_id IS NOT NULL)
                ORDER BY published_at DESC,id DESC LIMIT 50)
             SELECT p.*,(SELECT count(*) FROM visible_comments c WHERE c.article_id=p.id) AS replies,(SELECT saved_at FROM versions v WHERE (v.article_id,v.rev)=(p.id,p.live)) AS revision_time,coalesce(r.headline,'') AS partner_title,
             CASE WHEN r.mode='expire' THEN to_char((r.at-interval '1 hour') AT TIME ZONE 'Asia/Seoul','YYYY-MM-DD\"T\"HH24:MI:SS')||'+0900' END AS partner_end
             FROM front b JOIN published p ON (p.id,p.live)=(b.id,b.live)
             LEFT JOIN latest_rules r ON r.article_id=b.id
             ORDER BY b.published_at DESC,b.id DESC",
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
    // The most recent posts in a section need not be in the first 50 globally.
    let related_rows = if partner {
        let keys: Vec<&str> = stories.iter().map(|s| s.doc.category.as_str()).collect();
        db.query("SELECT hits.id,hits.section,p.path,p.doc->>'title' AS title FROM
          (SELECT DISTINCT unnest($1::text[]) AS key) topic
          CROSS JOIN LATERAL (
            SELECT i.id,i.section,i.live,i.published_at FROM public_index i
            WHERE i.section=topic.key AND NOT EXISTS(SELECT 1 FROM feed_rules WHERE article_id=i.id AND mode='remove')
            ORDER BY i.published_at DESC,i.id DESC LIMIT 4
          ) hits JOIN published p ON p.id=hits.id AND p.live=hits.live
          ORDER BY hits.published_at DESC,hits.id DESC",&[&keys]).await?
    } else {
        Vec::new()
    };
    let self_link = format!("{ORIGIN}{}", e(path));
    let name = e(label);
    let last = stories
        .iter()
        .map(|s| s.updated)
        .max()
        .unwrap_or(Timestamp::UNIX_EPOCH);
    let description_text = "다양한 경제 정보와 뉴스가 모여 있는 이콘밍글";
    let mut out = if atom {
        format!(
            r#"{XML}<feed xmlns="http://www.w3.org/2005/Atom" xmlns:thr="http://purl.org/syndication/thread/1.0"><title>{name}</title><subtitle>{description_text}</subtitle><id>{self_link}</id><link href="{self_link}" rel="self"/><link href="{ORIGIN}/" rel="alternate"/><updated>{}</updated>"#,
            iso(last)
        )
    } else {
        format!(
            r#"{XML}<rss version="2.0" xmlns:atom="http://www.w3.org/2005/Atom" xmlns:media="http://search.yahoo.com/mrss/" xmlns:content="http://purl.org/rss/1.0/modules/content/" xmlns:dc="http://purl.org/dc/elements/1.1/" xmlns:dcterms="http://purl.org/dc/terms/" xmlns:wfw="http://wellformedweb.org/CommentAPI/" xmlns:slash="http://purl.org/rss/1.0/modules/slash/"><channel><title>{name}</title><atom:link href="{self_link}" rel="self" type="application/rss+xml"/><link>{ORIGIN}</link><description>{description_text}</description><lastBuildDate>{}</lastBuildDate><language>ko-KR</language>"#,
            last.strftime("%a, %d %b %Y %H:%M:%S +0000")
        )
    };
    for (s, row) in stories.iter().zip(rows) {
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
        let custom = if partner {
            row.try_get::<_, &str>("partner_title")?
        } else {
            ""
        };
        let title = if custom.is_empty() {
            e(&headline(&s.doc.title))
        } else {
            e(custom)
        };
        let author = e(&s.doc.author);
        let link = format!("{ORIGIN}{}", e(&s.path));
        let photo = s.doc.featured.and_then(|k| pics.get(&k));
        let mut content = String::new();
        if let Some(pic) = photo {
            content.push_str(&render::img(pic, &pic.alt, None, false, true, true));
            if !pic.caption.is_empty() {
                write!(content, "<div>{}</div>", e(&pic.caption)).unwrap();
            }
        }
        content.push_str(&render::story_body(
            &s.doc,
            &pics,
            false,
            true,
            None,
            None,
            Some(&figures),
        ));
        if partner {
            content.push_str(&related(s, &related_rows));
        }
        let count = row.try_get::<_, i64>("replies")?;
        let categories = terms(s, atom);
        let summary = excerpt(s, photo, &link);
        if atom {
            let saved = row.try_get::<_, Timestamp>("revision_time")?;
            write!(out,r##"<entry><title type="html">{title}</title><link rel="alternate" type="text/html" href="{link}"/><id>{guid}</id><published>{}</published><updated>{}</updated><author><name>{author}</name></author>{categories}<summary type="html">{}</summary><content type="html" xml:base="{link}">{}</content><link rel="replies" type="text/html" href="{link}#comments" thr:count="{count}"/><link rel="replies" type="application/atom+xml" href="{link}feed/atom/" thr:count="{count}"/><thr:total>{count}</thr:total></entry>"##,iso(s.published),iso(saved),e(&summary),e(&content)).unwrap();
            continue;
        }
        let date = if gallery_feed {
            iso(s.published)
        } else if partner {
            kst(s.published)
                .strftime("%a, %d %b %Y %H:%M:%S +0900")
                .to_string()
        } else {
            s.published
                .strftime("%a, %d %b %Y %H:%M:%S +0000")
                .to_string()
        };
        write!(out,r#"<item><title>{title}</title><link>{link}</link><guid isPermaLink="false">{guid}</guid><dc:creator>{author}</dc:creator><pubDate>{date}</pubDate>"#).unwrap();
        out.push_str(&categories);
        if !partner && !gallery_feed {
            write!(out,"<comments>{link}#respond</comments><wfw:commentRss>{link}feed/</wfw:commentRss><slash:comments>{count}</slash:comments>").unwrap();
        }
        if partner && let Some(end) = row.try_get::<_, Option<&str>>("partner_end")? {
            // Fixed at the recorded change so the validator remains stable.
            write!(
                out,
                "<dcterms:valid>end={end}; scheme=W3C-DTF</dcterms:valid>"
            )
            .unwrap();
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
                safe_cdata(&summary),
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
pub async fn comments(db: &Client, scope: Option<(i64, &str)>, atom: bool) -> Result<Response> {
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
         WHERE $1 IS NULL AND c.status='approved' AND a.live IS NOT NULL AND NOT a.in_trash AND a.published_at<=statement_timestamp()
         ORDER BY c.posted DESC,c.id DESC LIMIT 50)
      )
      SELECT n.id,n.posted,n.author,n.content,n.feed_url,n.headline,
        coalesce(n.guid,i.guid) AS guid,p.path,p.doc->>'title' AS title,n.article_id,
        (SELECT count(*) FROM visible_comments x WHERE x.article_id=n.article_id AND x.parent IS NULL
           AND (x.posted,x.id)<(r.posted,r.id))/10+1 AS page
      FROM newest n CROSS JOIN LATERAL (SELECT * FROM published WHERE id=n.article_id LIMIT 1) p
        LEFT JOIN LATERAL (SELECT guid FROM wp_imports WHERE article_id=n.article_id LIMIT 1) i ON true
        LEFT JOIN LATERAL (SELECT posted,id FROM reader_comments WHERE id=n.root_id LIMIT 1) r ON true
      ORDER BY n.posted DESC,n.id DESC LIMIT 50
    "#,&[&key]).await?;
    let path = scope.map_or("/comments/".to_owned(), |(_, p)| e(p));
    let root = scope.map_or("/".to_owned(), |(_, p)| e(p));
    let mut out = if atom {
        let date = rows
            .first()
            .map(|r| r.get::<_, Timestamp>("posted"))
            .unwrap_or(Timestamp::UNIX_EPOCH);
        format!(
            r#"{XML}<feed xmlns="http://www.w3.org/2005/Atom"><title>이콘밍글의 댓글</title><id>{ORIGIN}{path}feed/atom/</id><updated>{}</updated><link rel="self" href="{ORIGIN}{path}feed/atom/"/><link rel="alternate" href="{ORIGIN}{root}"/>"#,
            iso(date)
        )
    } else {
        format!(
            r#"{XML}<rss version="2.0" xmlns:atom="http://www.w3.org/2005/Atom" xmlns:dc="http://purl.org/dc/elements/1.1/" xmlns:content="http://purl.org/rss/1.0/modules/content/"><channel><title>이콘밍글의 댓글</title><atom:link href="{ORIGIN}{path}feed/" rel="self" type="application/rss+xml"/><link>{ORIGIN}{root}</link><description>이콘밍글 독자 의견</description>"#
        )
    };
    for (index, r) in rows.into_iter().enumerate() {
        let id = r.get::<_, i64>("id");
        let date = r
            .get::<_, Timestamp>("posted")
            .strftime("%a, %d %b %Y %H:%M:%S +0000")
            .to_string();
        if !atom && index == 0 {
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
        if atom {
            let stamp = iso(r.get("posted"));
            write!(out,r#"<entry><title>{title}</title><author><name>{name}</name></author><link rel="alternate" href="{link}"/><id>{guid}#comment-{id}</id><published>{stamp}</published><updated>{stamp}</updated><content type="text">{text}</content></entry>"#).unwrap();
            continue;
        }
        let rich = safe_cdata(&format!("<p>{}</p>", text.replace('\n', "<br />")));
        write!(out,r#"<item><title>{title}</title><link>{link}</link><dc:creator>{name}</dc:creator><pubDate>{date}</pubDate><guid isPermaLink="false">{guid}#comment-{id}</guid><description>{text}</description><content:encoded>{rich}</content:encoded></item>"#).unwrap();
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
