use crate::{
    Fault, Result, Site,
    domain::{article_path, section},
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
        Html(render::missing(gone)),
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
async fn story(db: &Client, row: tokio_postgres::Row, amp: bool, draft: bool) -> Result<Response> {
    let s = render::unpack(&row)?;
    let photos = render::photos(db, std::slice::from_ref(&s)).await?;
    Ok(Html(render::article(&s, &photos, amp, draft)).into_response())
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
    let mut cat = "";
    let mut tag = String::new();
    let mut period = String::new();
    let mut title = match parts.as_slice() {
        [] => "최신 기사".to_string(),
        ["category", cat_id] if section(cat_id).is_some() => {
            cat = cat_id;
            format!("{} 기사", section(cat_id).unwrap())
        }
        ["tag", slug] => {
            tag = percent_decode_str(slug)
                .decode_utf8_lossy()
                .replace('-', " ");
            format!("#{tag}")
        }
        [year, ..]
            if year.len() == 4
                && parts.len() <= 3
                && parts.iter().all(|p| p.bytes().all(|c| c.is_ascii_digit())) =>
        {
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
    let rows=db.query("SELECT * FROM published
  WHERE ($1::text='' OR doc->'categories' ? $1)
  AND ($2::text='' OR EXISTS(SELECT FROM jsonb_array_elements_text(doc->'tags') t WHERE lower(replace(t,'-',' '))=lower($2)))
  AND ($3::text='' OR strpos(lower((doc->>'title')||' '||(doc->>'excerpt')||' '||(doc->'blocks')::text),lower($3))>0)
  AND ($4::text='' OR starts_with(to_char(published_at AT TIME ZONE 'Asia/Seoul','YYYY-MM-DD'),$4))
  ORDER BY published_at DESC,id DESC LIMIT 11 OFFSET $5",&[&cat,&tag,&q,&period,&((page-1)*10)]).await?;
    let home = page == 1 && parts.is_empty() && q.is_empty();
    if rows.is_empty() && !home {
        return Ok(missing(false));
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
    Ok(Html(render::list(
        &stories, &pics, &title, home, &previous, &next,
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
    if matches!(path, "/sitemap_index.xml" | "/news-sitemap.xml")
        || (path.starts_with("/post-sitemap") && path.ends_with(".xml"))
    {
        return syndication::sitemap(&db, path).await;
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
            return story(&db, row, amp, false).await;
        }
        return Ok(missing(false));
    }
    listing(&db, path, &params).await
}
