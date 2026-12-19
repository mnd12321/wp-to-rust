use crate::{
    Fault, Result, Site,
    domain::{article_path, section},
    edition::{self, Collection, Context, Profile},
    render, syndication,
};
use axum::{
    extract::State,
    http::{StatusCode, Uri, header::LOCATION},
    response::{Html, IntoResponse, Response},
};
use deadpool_postgres::Client;
use percent_encoding::percent_decode_str;
use std::collections::HashMap;
use url::form_urlencoded;
const REMOVED: &[&str] = &[
    "hwang-jae-gyuns-delayed-divorce-rumor",
    "bmw-i7-mdrive50",
    "namjin-past-news",
    "tens-of-millions-of-won-for-two-weeks",
];
fn missing(gone: bool) -> Response {
    (
        if gone {
            StatusCode::GONE
        } else {
            StatusCode::NOT_FOUND
        },
        Html(edition::missing(gone, "")),
    )
        .into_response()
}
fn moved(to: &str) -> Result<Response> {
    if !to.starts_with('/')
        || to.starts_with("//")
        || to.contains('\\')
        || !to.bytes().all(|c| c.is_ascii_graphic())
    {
        return Err(Fault::not_found());
    }
    Ok((StatusCode::MOVED_PERMANENTLY, [(LOCATION, to.to_owned())]).into_response())
}
fn profile(row: tokio_postgres::Row) -> Profile {
    Profile {
        path: row.get("path"),
        byline: row.get("byline"),
        summary: row.get("summary"),
        desk: row.get("desk"),
    }
}

async fn story(db: &Client, row: tokio_postgres::Row, amp: bool) -> Result<Response> {
    let s = render::unpack(&row)?;
    let mut context = Context {
        profile: db
            .query_opt(
                "SELECT * FROM reader_authors WHERE byline=$1",
                &[&s.doc.author],
            )
            .await?
            .map(profile),
        ..Context::default()
    };
    for r in db
        .query(
            "SELECT name,slug FROM reader_tags WHERE name=ANY($1)",
            &[&s.doc.tags],
        )
        .await?
    {
        context.tags.insert(r.get(0), r.get(1));
    }
    // Limit each candidate set independently. No private revision can enter these results.
    let mut items = vec![s];
    for other in db.query("
   WITH anchor AS (SELECT tags,section FROM reader_index WHERE id=$1), picks AS (
       (SELECT i.id,i.published_at,1 AS score FROM reader_index i,anchor a
        WHERE i.id<>$1 AND i.tags && a.tags ORDER BY i.published_at DESC,i.id DESC LIMIT 5)
       UNION ALL
       (SELECT i.id,i.published_at,2 FROM reader_index i,anchor a
        WHERE i.id<>$1 AND i.section=a.section ORDER BY i.published_at DESC,i.id DESC LIMIT 5)
       UNION ALL
       (SELECT id,published_at,3 FROM reader_index WHERE id<>$1 ORDER BY published_at DESC,id DESC LIMIT 5)
   ), best AS (SELECT id,min(score) score FROM picks GROUP BY id)
   SELECT p.* FROM best b JOIN published p ON p.id=b.id ORDER BY b.score,p.published_at DESC,p.id DESC LIMIT 5",
   &[&items[0].id]).await?{
    items.push(render::unpack(&other)?)
 }
    let photos = render::photos(db, &items).await?;
    let s = items.remove(0);
    context.others = items;
    Ok(Html(render::connected(&s, &photos, amp, false, &context)).into_response())
}
type Params = HashMap<String, String>;
fn link(base: &str, page: i64, q: &str) -> String {
    let paging = if page == 1 {
        String::new()
    } else {
        format!("page/{page}/")
    };
    let search = if q.is_empty() {
        String::new()
    } else {
        format!(
            "?{}",
            form_urlencoded::Serializer::new(String::new())
                .append_pair("s", q)
                .finish()
        )
    };
    format!("{base}{paging}{search}")
}
pub(crate) fn contains_text(q: &str) -> String {
    use unicode_normalization::UnicodeNormalization;
    if q.is_empty() {
        return String::new();
    }
    let mut value = String::from("%");
    for c in q.nfc() {
        if matches!(c, '\\' | '%' | '_') {
            value.push('\\')
        }
        value.push(c)
    }
    value.push('%');
    value
}
fn date_archive(parts: &[&str]) -> bool {
    if parts.is_empty()
        || parts.len() > 3
        || parts[0].len() != 4
        || !parts.iter().all(|p| p.bytes().all(|c| c.is_ascii_digit()))
        || parts[1..].iter().any(|s| s.len() != 2)
    {
        return false;
    }
    let y = parts[0].parse().unwrap_or_default();
    let m = parts.get(1).unwrap_or(&"1").parse().unwrap_or_default();
    let d = parts.get(2).unwrap_or(&"1").parse().unwrap_or_default();
    chrono::NaiveDate::from_ymd_opt(y, m, d).is_some()
}
fn tag_slug(s: &str) -> Option<String> {
    let slug = s.replace('-', " ");
    let name = percent_decode_str(&slug).decode_utf8().ok()?;
    if name.is_empty()
        || name.chars().count() > 150
        || name.contains(['/', '\\'])
        || name.chars().any(char::is_control)
    {
        return None;
    }
    Some(name.into_owned())
}
async fn listing(db: &Client, path: &str, params: &Params) -> Result<Response> {
    let mut parts: Vec<_> = path.split('/').filter(|v| !v.is_empty()).collect();
    let mut page = 1_i64;
    if parts.len() >= 2 && parts[parts.len() - 2] == "page" {
        page = parts.pop().unwrap().parse().unwrap_or(0);
        parts.pop();
    } else if let Some(p) = params.get("paged") {
        page = p.parse().unwrap_or(0)
    }
    if !(1..=100000).contains(&page) {
        return Ok(missing(false));
    }
    let q = params.get("s").map_or("", String::as_str).trim();
    if (params.contains_key("s") && q.is_empty())
        || q.chars().count() > 100
        || q.chars().any(char::is_control)
    {
        return Ok(missing(false));
    }
    let mut cat = "";
    let mut tag = String::new();
    let mut period = String::new();
    let mut writer = None;
    let mut title = match parts.as_slice() {
        [] => "최신 기사".to_owned(),
        ["category", key] if section(key).is_some() => {
            cat = key;
            section(key).unwrap().to_owned()
        }
        ["tag", slug] => {
            let Some(fallback) = tag_slug(slug) else {
                return Ok(missing(false));
            };
            let label = db
                .query_opt(
                    "SELECT name FROM reader_tags WHERE slug=$1",
                    &[&slug.to_ascii_lowercase()],
                )
                .await?
                .map(|r| r.get::<_, String>(0))
                .unwrap_or(fallback);
            tag = label.clone();
            format!("#{label}")
        }
        ["author", id] => {
            let Some(p) = db
                .query_opt(
                    "SELECT * FROM reader_authors WHERE path=$1",
                    &[&format!("/author/{id}/")],
                )
                .await?
                .map(profile)
            else {
                return Ok(missing(false));
            };
            let name = format!("{}의 기사", p.byline);
            writer = Some(p);
            name
        }
        _ if date_archive(&parts) => {
            period = parts.join("-");
            format!("{} 기사", parts.join("."))
        }
        _ => return Ok(missing(false)),
    };
    if !q.is_empty() {
        title = format!("‘{q}’ 검색 결과")
    }
    let base = if parts.is_empty() {
        "/".to_string()
    } else {
        format!("/{}/", parts.join("/"))
    };
    if !path.ends_with('/') {
        return moved(&link(&base, page, q));
    }
    let byline = writer.as_ref().map_or("", |p| p.byline.as_str());
    let rows=db.query("WITH hits AS (
    SELECT id,live FROM reader_index
      WHERE ($1::text='' OR categories @> ARRAY[$1])
      AND ($2::text='' OR tags @> ARRAY[lower($2)])
      AND ($3::text='' OR searchable LIKE lower($3))
      AND ($4::text='' OR starts_with(to_char(published_at AT TIME ZONE 'Asia/Seoul','YYYY-MM-DD'),$4))
      AND ($5::text='' OR byline=$5)
      ORDER BY published_at DESC,id DESC LIMIT 11 OFFSET $6)
   SELECT p.* FROM hits h JOIN published p ON p.id=h.id AND p.live=h.live ORDER BY p.published_at DESC,p.id DESC",
   &[&cat,&tag,&contains_text(q),&period,&byline,&((page-1)*10)]).await?;
    if rows.is_empty() && !(page == 1 && parts.is_empty() && q.is_empty()) {
        return Ok((StatusCode::NOT_FOUND, Html(edition::missing(false, q))).into_response());
    }
    let stories = rows
        .iter()
        .take(10)
        .map(render::unpack)
        .collect::<Result<Vec<_>>>()?;
    let pics = render::photos(db, &stories).await?;
    let previous = if page > 1 {
        link(&base, page - 1, q)
    } else {
        String::new()
    };
    let next = if rows.len() > 10 {
        link(&base, page + 1, q)
    } else {
        String::new()
    };
    Ok(Html(edition::listing(
        &stories,
        &pics,
        Collection {
            title: &title,
            cat,
            query: q,
            page,
            base: &base,
            previous: &previous,
            next: &next,
            profile: writer.as_ref(),
        },
    ))
    .into_response())
}
pub async fn view(State(s): State<Site>, uri: Uri) -> Result<Response> {
    let path = uri.path();
    let params: Params = form_urlencoded::parse(uri.query().unwrap_or_default().as_bytes())
        .into_owned()
        .collect();
    if path.contains("//") {
        return Ok(missing(false));
    }
    let plain = path.trim_end_matches('/');
    let no_amp = plain.strip_suffix("/amp").unwrap_or(plain);
    let amp = no_amp != plain || params.get("amp").is_some_and(|v| v == "1");
    let suffix = if amp { "?amp=1" } else { "" };
    let by_id = matches!(path, "/" | "/index.php") && params.contains_key("p");
    let id = params
        .get("p")
        .and_then(|p| p.parse::<i64>().ok())
        .unwrap_or(0);
    if (by_id && matches!(id, 9031 | 7237 | 10121 | 10496))
        || no_amp
            .strip_prefix("/entertainment/")
            .is_some_and(|v| REMOVED.contains(&v))
    {
        return Ok(missing(true));
    }
    if path.starts_with("/realestate/lotto-apartment-in-dontan") {
        return moved("/economy/lotto-apartment-in-dontan/");
    }
    if path.starts_with("/uncategorized/highest-number-of-recalls-ever-this-year/") {
        return moved("/car/highest-number-of-recalls-ever-this-year/");
    }
    let db = s.pool.get().await?;
    if by_id {
        return match db
            .query_opt("SELECT path FROM published WHERE id=$1", &[&id])
            .await?
        {
            Some(r) => moved(&format!("{}{suffix}", r.get::<_, &str>(0))),
            None => Ok(missing(false)),
        };
    }
    if let Some(k) = plain
        .strip_prefix("/preview/")
        .and_then(|k| k.parse::<i64>().ok())
    {
        let row=db.query_opt("SELECT id,doc,coalesce(published_at,changed_at) published_at,changed_at updated,''::text AS path FROM editor_rows WHERE id=$1 AND status<>'trash'",&[&k]).await?;
        let Some(r) = row else {
            return Ok(missing(false));
        };
        let mut item = render::unpack(&r)?;
        item.path = item.doc.path();
        let photos = render::photos(&db, std::slice::from_ref(&item)).await?;
        return Ok(Html(render::article(&item, &photos, amp, true)).into_response());
    }
    if matches!(
        plain,
        "/feed" | "/feed/rss2" | "/feed/atom" | "/feed/csfeed" | "/feed/mdfeed"
    ) {
        return syndication::feed(&db, plain.rsplit('/').next().unwrap()).await;
    }
    if matches!(path, "/sitemap_index.xml" | "/author-sitemap.xml")
        || ((path.starts_with("/post-sitemap") || path.starts_with("/news-sitemap"))
            && path.ends_with(".xml"))
    {
        return crate::sitemap::serve(&db, path).await;
    }
    let stem = no_amp.strip_suffix("/comment-page-1").unwrap_or(no_amp);
    if let Some((cat, slug)) = stem.trim_start_matches('/').split_once('/')
        && section(cat).is_some()
    {
        let Ok(key) = article_path(cat, slug) else {
            return Ok(missing(false));
        };
        let row=db.query_opt("SELECT p.* FROM paths a JOIN published p ON p.id=a.article_id WHERE a.path=$1 AND a.active",&[&key]).await?;
        if let Some(row) = row {
            let live = row.get::<_, &str>("path");
            if key != live || no_amp != plain || !path.ends_with('/') {
                return moved(&format!("{live}{suffix}"));
            }
            return story(&db, row, amp).await;
        }
        return Ok(missing(false));
    }
    listing(&db, path, &params).await
}
