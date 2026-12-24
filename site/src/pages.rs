use crate::redirects::{self, GONE as REMOVED, LEGACY};
use crate::{
    Fault, Result, Site,
    channels::Channels,
    domain::{article_path, section},
    edition::{self, Collection, Context, Profile},
    render, syndication,
};
use axum::{
    extract::State,
    http::{
        HeaderMap, StatusCode, Uri,
        header::{ETAG, IF_NONE_MATCH, LOCATION},
    },
    response::{Html, IntoResponse, Response},
};
use deadpool_postgres::Client;
use percent_encoding::percent_decode_str;
use std::collections::HashMap;
use unicode_normalization::UnicodeNormalization;
use url::form_urlencoded;
fn missing(gone: bool, channels: Option<&Channels>) -> Response {
    (
        if gone {
            StatusCode::GONE
        } else {
            StatusCode::NOT_FOUND
        },
        Html(edition::missing(gone, "", channels.is_some())),
    )
        .into_response()
}
fn moved(to: &str, params: &Params) -> Result<Response> {
    if !to.starts_with('/')
        || to.starts_with("//")
        || to.contains('\\')
        || !to.bytes().all(|c| c.is_ascii_graphic())
    {
        return Err(Fault::not_found());
    }
    // Forward attribution only to the selected local destination. Never pass
    // preview keys, action fields, sessions or a user-controlled target.
    let mut location = to.to_owned();
    let mut separator = if to.contains('?') { '&' } else { '?' };
    for key in [
        "utm_source",
        "utm_medium",
        "utm_campaign",
        "utm_id",
        "utm_source_platform",
        "utm_term",
        "utm_content",
        "utm_creative_format",
        "utm_marketing_tactic",
        "gclid",
        "gbraid",
        "wbraid",
        "fbclid",
        "msclkid",
        "tblci",
    ] {
        if let Some(value) = params.get(key)
            && !value.is_empty()
            && value.len() <= 512
            && !value.chars().any(char::is_control)
        {
            let pair = form_urlencoded::Serializer::new(String::new())
                .append_pair(key, value)
                .finish();
            if location.len() + 1 + pair.len() <= 4096 {
                location.push(separator);
                location.push_str(&pair);
                separator = '&';
            }
        }
    }
    Ok((StatusCode::MOVED_PERMANENTLY, [(LOCATION, location)]).into_response())
}
fn profile(row: tokio_postgres::Row) -> Profile {
    Profile {
        path: row.get("path"),
        byline: row.get("byline"),
        summary: row.get("summary"),
        desk: row.get("desk"),
        page_title: row.get("page_title"),
        description: row.get("description"),
    }
}

// A social override is verified against an existing public upload at import.
// It follows the selected cover, not a different photo on a later revision.
async fn sharing_card(db: &Client, story: &render::Story) -> Result<Option<serde_json::Value>> {
    let Some(cover) = story.doc.featured else {
        return Ok(None);
    };
    let lookup = db
        .prepare_cached(
            "SELECT s.picture_path,s.picture_width,s.picture_height,p.mime
        FROM wp_search_reference s JOIN wp_image_routes p ON s.picture_hash=p.path_hash
        WHERE s.article_id=$1 AND s.featured=$2 AND p.action='keep'",
        )
        .await?;
    let Some(row) = db.query_opt(&lookup, &[&story.id, &cover]).await? else {
        return Ok(None);
    };
    Ok(Some(serde_json::json!({
        "url":format!("{}{}",render::ORIGIN,row.get::<_,String>(0)),
        "width":row.get::<_,i32>(1),"height":row.get::<_,i32>(2),
        "encodingFormat":row.get::<_,String>(3),"caption":story.doc.title,
    })))
}

async fn author_byline(db: &Client, byline: &str) -> Result<Option<Profile>> {
    let query = db
        .prepare_cached("SELECT * FROM reader_authors WHERE byline=$1")
        .await?;
    Ok(db.query_opt(&query, &[&byline]).await?.map(profile))
}

async fn tag_slugs(db: &Client, names: &[String]) -> Result<HashMap<String, String>> {
    if names.is_empty() {
        return Ok(HashMap::new());
    }
    let query = db
        .prepare_cached("SELECT name,slug FROM reader_tags WHERE name=ANY($1)")
        .await?;
    Ok(db
        .query(&query, &[&names])
        .await?
        .into_iter()
        .map(|row| (row.get(0), row.get(1)))
        .collect())
}

// Inspect the connection once per router or archive. The database grants and
// the reader's startup policy enforce visibility for either query.
pub(crate) async fn uses_reader_views(db: &Client) -> Result<bool> {
    Ok(db
        .query_one("SELECT current_user='econ_reader'", &[])
        .await?
        .get(0))
}

// Limit each candidate set independently. Only public revisions contribute.
async fn related_cards(db: &Client, id: i64, projected_reader: bool) -> Result<Vec<render::Story>> {
    // Rank only the IDs and dates found by the tag index. With rare tags,
    // pushing the limit below this boundary can scan the entire date index.
    let sql = if projected_reader {
        "SELECT p.* FROM reader.related_picks b
        CROSS JOIN LATERAL (SELECT * FROM published WHERE id=b.id LIMIT 1) p
        WHERE b.article_id=$1 ORDER BY b.score,p.published_at DESC,p.id DESC LIMIT 5"
    } else {
        "
   WITH anchor AS (SELECT tags,section FROM public_index WHERE id=$1), matched AS MATERIALIZED (
       SELECT i.id,i.published_at FROM public_index i,anchor a WHERE i.id<>$1 AND i.tags && a.tags
   ), picks AS (
       (SELECT id,published_at,1 AS score FROM matched ORDER BY published_at DESC,id DESC LIMIT 5)
       UNION ALL
       (SELECT i.id,i.published_at,2 FROM public_index i,anchor a
        WHERE i.id<>$1 AND i.section=a.section ORDER BY i.published_at DESC,i.id DESC LIMIT 5)
       UNION ALL
       (SELECT id,published_at,3 FROM public_index WHERE id<>$1 ORDER BY published_at DESC,id DESC LIMIT 5)
   ), best AS (SELECT id,min(score) score FROM picks GROUP BY id)
   SELECT p.* FROM best b CROSS JOIN LATERAL (SELECT * FROM published WHERE id=b.id LIMIT 1) p ORDER BY b.score,p.published_at DESC,p.id DESC LIMIT 5"
    };
    let query = db.prepare_cached(sql).await?;
    db.query(&query, &[&id])
        .await?
        .iter()
        .map(render::unpack_card)
        .collect()
}

async fn story(
    db: &Client,
    row: tokio_postgres::Row,
    comment_page: Option<i64>,
    amp: bool,
    channels: Option<&Channels>,
    projected_reader: bool,
) -> Result<Response> {
    let s = render::unpack(&row)?;
    // Pipeline independent reads over this same connection. Only the prepared
    // SQL is reused. Every request still checks and reads the current rows.
    let ((info, publisher), sharing_card, discussion, clips, figures, profile, tags, mut others) =
        tokio::try_join!(
            crate::publisher::load(db),
            sharing_card(db, &s),
            crate::discussion::load(db, s.id, comment_page, None),
            crate::video::load(db, &s),
            crate::figures::load(db, std::slice::from_ref(&s)),
            author_byline(db, &s.doc.author),
            tag_slugs(db, &s.doc.tags),
            related_cards(db, s.id, projected_reader)
        )?;
    others.push(s);
    let photos = render::photos(db, &others).await?;
    let s = others.pop().expect("requested story was appended");
    let context = Context {
        publisher,
        sharing_card,
        discussion: Some(discussion),
        clips,
        figures,
        info,
        profile,
        tags,
        others,
    };
    Ok(Html(render::connected(
        &s, &photos, amp, false, &context, channels,
    ))
    .into_response())
}
type Params = HashMap<String, String>;

// Rendering and response policies must agree even for encoded or repeated keys.
pub(crate) fn query_params(uri: &Uri) -> Params {
    form_urlencoded::parse(uri.query().unwrap_or_default().as_bytes())
        .into_owned()
        .collect()
}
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
// Bind a real date and a constant calendar interval. Keep the indexed
// publication column unmodified and interpret both ends in Seoul time.
fn archive_window(parts: &[&str]) -> Option<(jiff::civil::Date, &'static str)> {
    let span = match parts.len() {
        1 => "1 year",
        2 => "1 month",
        3 => "1 day",
        _ => return None,
    };
    if parts[0].len() != 4
        || parts[1..].iter().any(|s| s.len() != 2)
        || !parts.iter().all(|s| s.bytes().all(|c| c.is_ascii_digit()))
    {
        return None;
    }
    let y = parts[0].parse().ok()?;
    if y == 0 {
        return None;
    }
    let m = parts.get(1).unwrap_or(&"01").parse().ok()?;
    let d = parts.get(2).unwrap_or(&"01").parse().ok()?;
    Some((jiff::civil::Date::new(y, m, d).ok()?, span))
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
async fn listing(
    db: &Client,
    path: &str,
    params: &Params,
    amp: bool,
    channels: Option<&Channels>,
    projected_reader: bool,
) -> Result<Response> {
    let mut parts: Vec<_> = path.split('/').filter(|v| !v.is_empty()).collect();
    let feed = match parts.as_slice() {
        ["category" | "tag" | "author" | "search", _, "feed"] => Some("feed"),
        ["category" | "tag" | "author" | "search", _, "feed", "rss2"] => Some("rss2"),
        ["category" | "tag" | "author" | "search", _, "feed", "atom"] => Some("atom"),
        _ => None,
    };
    if feed.is_some() {
        if amp || params.contains_key("s") || params.contains_key("paged") {
            return Ok(missing(false, channels));
        }
        parts.truncate(2);
    }
    let feed_query = if let ["search", term] = parts.as_slice() {
        if feed.is_none() {
            return Ok(missing(false, channels));
        }
        let raw = term.replace('+', " ");
        let Ok(text) = percent_decode_str(&raw).decode_utf8() else {
            return Ok(missing(false, channels));
        };
        if !edition::search_segment(&text) || text.trim() != text {
            return Ok(missing(false, channels));
        }
        let owned = text.into_owned();
        parts.clear();
        Some(owned)
    } else {
        None
    };
    let mut page = 1_i64;
    if parts.len() >= 2 && parts[parts.len() - 2] == "page" {
        page = parts.pop().unwrap().parse().unwrap_or(0);
        parts.pop();
    } else if let Some(p) = params.get("paged") {
        page = p.parse().unwrap_or(0)
    }
    if !(1..=100000).contains(&page) {
        return Ok(missing(false, channels));
    }
    let q = feed_query
        .as_deref()
        .unwrap_or_else(|| params.get("s").map_or("", String::as_str).trim());
    if (params.contains_key("s") && q.is_empty())
        || q.chars().count() > 100
        || q.chars().any(char::is_control)
    {
        return Ok(missing(false, channels));
    }
    let mut cat = "";
    let mut tag = String::new();
    let mut period = None;
    let mut interval = "1 day";
    let mut writer = None;
    let mut title = match parts.as_slice() {
        [] => "최신 기사".to_owned(),
        ["category", key] if section(key).is_some() => {
            cat = key;
            section(key).unwrap().to_owned()
        }
        ["tag", slug] => {
            let Some(fallback) = tag_slug(slug) else {
                return Ok(missing(false, channels));
            };
            let query = db
                .prepare_cached("SELECT name FROM reader_tags WHERE slug=$1")
                .await?;
            let label = db
                .query_opt(&query, &[&slug.to_ascii_lowercase()])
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
                return Ok(missing(false, channels));
            };
            let name = format!("{}의 기사", p.byline);
            writer = Some(p);
            name
        }
        _ => {
            let Some((start, span)) = archive_window(&parts) else {
                return Ok(missing(false, channels));
            };
            period = Some(start);
            interval = span;
            format!("{} 기사", parts.join("."))
        }
    };
    if !q.is_empty() {
        title = format!("‘{q}’ 검색 결과")
    }
    let base = if parts.is_empty() {
        "/".to_string()
    } else {
        format!("/{}/", parts.join("/"))
    };
    if feed.is_some() && !path.ends_with('/') {
        return moved(&format!("{path}/"), params);
    }
    if !path.ends_with('/') {
        let mut location = link(&base, page, q);
        if amp {
            location.push_str(if q.is_empty() { "?amp=1" } else { "&amp=1" });
        }
        return moved(&location, params);
    }
    let byline = writer.as_ref().map_or("", |p| p.byline.as_str());
    let limit: i64 = if feed.is_some() { 50 } else { 11 };
    // Use an exact literal for short terms. Longer queries keep the escaped
    // LIKE pattern and the trigram index. Both see only the live revision.
    let literal = q.nfc().collect::<String>();
    // Both statements are compile-time constants. The isolated reader may
    // request only matching public IDs, never execute the raw index function.
    macro_rules! listing_sql {
        ($predicate:literal) => {
            concat!(r#"WITH hits AS (
              SELECT id,live FROM public_index
              WHERE ($1::text='' OR categories @> ARRAY[$1])
              AND ($2::text='' OR tags @> ARRAY[lower($2)])
              AND "#, $predicate, r#"
              AND ($4::date IS NULL OR (
                   published_at >= ($4::date::timestamp AT TIME ZONE 'Asia/Seoul')
               AND published_at < (($4::date + $10::text::interval) AT TIME ZONE 'Asia/Seoul')))
              AND ($5::text='' OR byline=$5)
              AND (NOT $8::boolean OR NOT EXISTS(SELECT 1 FROM feed_rules
                   WHERE article_id=public_index.id AND mode='remove'))
              ORDER BY published_at DESC,id DESC LIMIT $7 OFFSET $6)
            SELECT p.*,
              CASE WHEN $8::boolean THEN (SELECT count(*) FROM visible_comments c
                   WHERE c.article_id=p.id) ELSE 0 END AS replies,
              CASE WHEN $8::boolean THEN (SELECT saved_at FROM versions v
                   WHERE (v.article_id,v.rev)=(p.id,p.live)) END AS revision_time
            FROM hits h CROSS JOIN LATERAL (
                SELECT * FROM published WHERE id=h.id AND live=h.live LIMIT 1
            ) p ORDER BY p.published_at DESC,p.id DESC"#)
        };
    }
    let sql = if projected_reader {
        listing_sql!("($3::text='' OR id IN (SELECT id FROM reader.reader_search($9::text)))")
    } else {
        listing_sql!(
            r#"CASE WHEN $3::text='' THEN true
            WHEN char_length(lower($9::text))<=2 THEN reader_short_terms(searchable) COLLATE "C" @> ARRAY[lower($9)]
            ELSE searchable LIKE lower($3) END"#
        )
    };
    let rows = db
        .query(
            sql,
            &[
                &cat,
                &tag,
                &contains_text(q),
                &period,
                &byline,
                &((page - 1) * 10),
                &limit,
                &feed.is_some(),
                &literal,
                &interval,
            ],
        )
        .await?;
    if rows.is_empty() && !(page == 1 && parts.is_empty() && q.is_empty()) &&
        (feed.is_none() || !db.query_one("SELECT EXISTS(SELECT 1 FROM public_index i JOIN feed_rules r ON i.id=r.article_id WHERE r.mode='remove' AND ($1::text='' OR i.categories @> ARRAY[$1]) AND ($2::text='' OR i.tags @> ARRAY[lower($2)]) AND ($3::text='' OR i.byline=$3))",&[&cat,&tag,&byline]).await?.get::<_,bool>(0)) {
        return Ok((StatusCode::NOT_FOUND, Html(edition::missing(false, q,channels.is_some()))).into_response());
    }
    if let Some(mode) = feed {
        let topic = if !tag.is_empty() {
            &tag
        } else if !byline.is_empty() {
            byline
        } else {
            &title
        };
        return syndication::documents(db, mode, &format!("{topic} – 이콘밍글"), path, &rows).await;
    }
    let stories = rows
        .iter()
        .take(10)
        .map(render::unpack_card)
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
    // Only count scoped public lists with a further page. In particular the
    // many one-page tag archives require no extra query.
    let total = if !q.is_empty() || (cat.is_empty() && tag.is_empty() && byline.is_empty()) {
        None
    } else if next.is_empty() {
        Some((page - 1) * 10 + rows.len() as i64)
    } else {
        let count= db.query_one("SELECT count(*) FROM public_index
            WHERE ($1::text='' OR categories @> ARRAY[$1]) AND ($2::text='' OR tags @> ARRAY[lower($2)])
              AND ($3::text='' OR byline=$3)",&[&cat,&tag,&byline]).await?;
        Some(count.get(0))
    };
    let (info, publisher) = crate::publisher::load(db).await?;
    Ok(Html(edition::listing(
        &stories,
        &pics,
        Collection {
            total,
            publisher,
            info,
            amp,
            here: &link(&base, page, q),
            title: &title,
            cat,
            query: q,
            page,
            base: &base,
            previous: &previous,
            next: &next,
            profile: writer.as_ref(),
        },
        channels,
    ))
    .into_response())
}
pub(crate) fn unchanged(headers: &HeaderMap, tag: &str) -> bool {
    let opaque = tag.strip_prefix("W/").unwrap_or(tag);
    headers
        .get_all(IF_NONE_MATCH)
        .iter()
        .filter_map(|v| v.to_str().ok())
        .flat_map(|v| v.split(','))
        .map(str::trim)
        .any(|v| v == "*" || v.strip_prefix("W/").unwrap_or(v) == opaque)
}

pub async fn view(
    State(s): State<Site>,
    uri: Uri,
    headers: HeaderMap,
    actor: Option<axum::Extension<crate::staff::Actor>>,
) -> Result<Response> {
    let response = crate::reader_cache::read(&s, uri.clone(), &headers, actor.map(|a| a.0)).await?;
    s.redirects.observe(uri.path(), response.status());
    if response.status() == StatusCode::OK
        && let Some(tag) = response.headers().get(ETAG)
        && tag.to_str().is_ok_and(|t| unchanged(&headers, t))
    {
        return Ok((StatusCode::NOT_MODIFIED, [(ETAG, tag.clone())]).into_response());
    }
    Ok(response)
}

pub(crate) async fn read(
    s: Site,
    uri: Uri,
    actor: Option<crate::staff::Actor>,
) -> Result<Response> {
    let path = uri.path();
    let channels = s.channels.as_deref();
    let params = query_params(&uri);
    if let Some(record) = redirects::historical(path) {
        let db = s.pool.get().await?;
        let Some(target) = redirects::historical_target(&db, record, path).await? else {
            return Ok(missing(false, channels));
        };
        let suffix = if params.get("amp").is_some_and(|v| v == "1") {
            "?amp=1"
        } else {
            ""
        };
        return moved(&format!("{target}{suffix}"), &params);
    }
    if path.contains("//") {
        return Ok(missing(false, channels));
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
        return Ok(missing(true, channels));
    }
    let db = s.pool.get().await?;
    if let Some(&(_, original)) = LEGACY.iter().find(|(prefix, _)| path.starts_with(prefix)) {
        // Preserve the historic prefix rules. Follow their registered owner
        // through subsequent slug changes and stop if publication is withdrawn.
        let Some(target) = redirects::fixed_target(&db, original).await? else {
            return Ok(missing(false, channels));
        };
        return moved(&format!("{target}{suffix}"), &params);
    }
    let atom_comments = plain.ends_with("/feed/atom");
    let tail = if atom_comments { "feed/atom/" } else { "feed/" };
    if matches!(plain, "/comments/feed" | "/comments/feed/atom") {
        return syndication::comments(&db, None, atom_comments).await;
    }
    if let Some(prefix) = plain.strip_suffix(if atom_comments { "/feed/atom" } else { "/feed" })
        && let Some((category, slug)) = prefix.strip_prefix('/').and_then(|p| p.split_once('/'))
        && section(category).is_some()
        && !slug.contains('/')
        && let Ok(key) = article_path(category, slug)
    {
        let row=db.query_opt("SELECT p.id,p.path FROM paths a JOIN published p ON p.id=a.article_id WHERE a.path=$1 AND a.active",&[&key]).await?.ok_or_else(Fault::not_found)?;
        let target = row.get::<_, &str>(1);
        if path != format!("{target}{tail}") {
            return moved(&format!("{target}{tail}"), &params);
        }
        return syndication::comments(&db, Some((row.get(0), target)), atom_comments).await;
    }
    if no_amp.contains("/attachment/") {
        let base = no_amp.strip_suffix("/comment-page-1").unwrap_or(no_amp);
        if let Some(r)=db.query_opt("SELECT p.path FROM attachment_discussions d JOIN reader_comments c ON c.id=d.comment_id
           JOIN published p ON p.id=c.article_id WHERE d.path=$1",&[&format!("{base}/")]).await?{
            return moved(&format!("{}{suffix}",r.get::<_,&str>(0)),&params);
        }
    }
    if matches!(path, "/" | "/index.php")
        && let Some(raw) = params.get("page_id")
    {
        let id = raw.parse::<i64>().unwrap_or(0);
        return match db
            .query_opt("SELECT path FROM info_pages WHERE id=$1", &[&id])
            .await?
        {
            Some(r) => moved(&format!("{}{suffix}", r.get::<_, &str>(0)), &params),
            None => Ok(missing(false, channels)),
        };
    }
    if by_id {
        return match db
            .query_opt(
                "SELECT path FROM published WHERE id=$1 UNION ALL SELECT path FROM info_pages
             WHERE id=$1 AND NOT EXISTS (SELECT FROM articles WHERE id=$1) LIMIT 1",
                &[&id],
            )
            .await?
        {
            Some(r) => moved(&format!("{}{suffix}", r.get::<_, &str>(0)), &params),
            None => Ok(missing(false, channels)),
        };
    }
    if let Some(k) = plain
        .strip_prefix("/preview/")
        .and_then(|k| k.parse::<i64>().ok())
    {
        let actor = actor.ok_or_else(crate::staff::login_required)?;
        let row=db.query_opt("SELECT id,doc,coalesce(published_at,changed_at) published_at,changed_at updated,''::text AS path FROM editor_rows WHERE id=$1 AND status<>'trash' AND staff_article(id,$2,$3)",&[&k,&actor.scope(),&actor.publish()]).await?;
        let Some(r) = row else {
            return Ok(missing(false, channels));
        };
        let mut item = render::unpack(&r)?;
        item.path = item.doc.path();
        let photos = render::photos(&db, std::slice::from_ref(&item)).await?;
        let context = Context {
            sharing_card: sharing_card(&db, &item).await?,
            clips: crate::video::load(&db, &item).await?,
            figures: crate::figures::load(&db, std::slice::from_ref(&item)).await?,
            ..Default::default()
        };
        return Ok(
            Html(render::connected(&item, &photos, amp, true, &context, None)).into_response(),
        );
    }
    if matches!(
        plain,
        "/feed" | "/feed/rss2" | "/feed/atom" | "/feed/csfeed" | "/feed/mdfeed"
    ) {
        if !path.ends_with('/') {
            return moved(&format!("{plain}/"), &params);
        }
        return syndication::feed(&db, plain.rsplit('/').next().unwrap()).await;
    }
    if let Some(&base) = crate::info::PATHS
        .iter()
        .find(|s| s.trim_end_matches('/') == no_amp)
    {
        if path != base {
            return moved(&format!("{base}{suffix}"), &params);
        }
        return crate::info::page(&db, base, amp, channels).await;
    }
    if matches!(
        path,
        "/sitemap_index.xml"
            | "/author-sitemap.xml"
            | "/page-sitemap.xml"
            | "/video-sitemap.xml"
            | "/local-sitemap.xml"
            | "/locations.kml"
            | "/main-sitemap.css"
            | "/news-sitemap.css"
            | "/video-sitemap.css"
            | "/main-sitemap.xsl"
            | "/news-sitemap.xsl"
            | "/video-sitemap.xsl"
    ) || ((path.starts_with("/post-sitemap") || path.starts_with("/news-sitemap"))
        && path.ends_with(".xml"))
    {
        return crate::sitemap::serve(&db, path).await;
    }
    let (stem, comment_page) = match no_amp.rsplit_once("/comment-page-") {
        Some((raw, n)) if raw.matches('/').count() == 2 => match n.parse::<i64>() {
            Ok(i) if (1..=1_000_000).contains(&i) && i.to_string() == n => (raw, Some(i)),
            _ => return Ok(missing(false, channels)),
        },
        _ => (no_amp, None),
    };
    if let Some((cat, slug)) = stem.trim_start_matches('/').split_once('/')
        && section(cat).is_some()
    {
        let Ok(key) = article_path(cat, slug) else {
            return Ok(missing(false, channels));
        };
        let query=db.prepare_cached("SELECT p.* FROM paths a JOIN published p ON p.id=a.article_id WHERE a.path=$1 AND a.active").await?;
        let row = db.query_opt(&query, &[&key]).await?;
        if let Some(row) = row {
            let live = row.get::<_, &str>("path");
            if key != live || no_amp != plain || !path.ends_with('/') {
                let trail = comment_page
                    .map(|n| format!("comment-page-{n}/"))
                    .unwrap_or_default();
                return moved(&format!("{live}{trail}{suffix}"), &params);
            }
            return story(&db, row, comment_page, amp, channels, s.projected_reader).await;
        }
        if comment_page.is_none()
            && let Some(live) = redirects::resolve(&db, &key).await?
        {
            return moved(&format!("{live}{suffix}"), &params);
        }
        return Ok(missing(false, channels));
    }
    if no_amp != plain {
        let base = format!("{no_amp}/");
        let original = link(&base, 1, params.get("s").map_or("", String::as_str));
        let sep = if original.contains('?') { "&" } else { "?" };
        return moved(&format!("{original}{sep}amp=1"), &params);
    }
    listing(&db, path, &params, amp, channels, s.projected_reader).await
}

async fn as_html(page: Response) -> Result<String> {
    if !page.status().is_success() {
        return Err(Fault::not_found());
    }
    let content = axum::body::to_bytes(page.into_body(), 8 * 1024 * 1024)
        .await
        .map_err(|_| "문서가 너무 큽니다.")?;
    String::from_utf8(content.to_vec()).map_err(|_| "UTF-8 문서가 아닙니다.".into())
}

// Intentionally separate from the HTTP router. Only the local process can request
// a release projection, and the sample must have an evidenced author and tag.
pub async fn release_proof(pool: &deadpool_postgres::Pool) -> Result<serde_json::Value> {
    let db = pool.get().await?;
    let config = Channels::load(&db).await?;
    let row=db.query_opt(r#"SELECT p.*,a.path AS author_link,i.section,t.slug AS subject,
      left(p.doc->>'title',8) AS term
      FROM published p JOIN public_index i ON (p.id,p.live)=(i.id,i.live)
      JOIN reader_authors a ON a.byline=i.byline
      CROSS JOIN LATERAL (SELECT slug FROM reader_tags WHERE lower(name)=ANY(i.tags) ORDER BY slug LIMIT 1) t
      WHERE EXISTS(SELECT 1 FROM jsonb_array_elements(p.doc->'blocks') b
        WHERE b->>'kind'='paragraph' AND length(trim(b->>'html'))>0)
      ORDER BY p.published_at DESC,p.id DESC LIMIT 1"#,&[]).await?.ok_or_else(Fault::not_found)?;
    let path: String = row.get("path");
    let section: String = row.get("section");
    let author: String = row.get("author_link");
    let subject: String = row.get("subject");
    let term: String = row.get("term");
    let query = Params::from([("s".into(), term)]);
    let empty = Params::new();
    let mut result = serde_json::json!({"path":path,"robots":crate::channels::robots(),"ads":config.ads,
        "pushWorker": crate::channels::worker_proof()});
    for (name, route, params) in [
        ("home", "/", &empty),
        ("author", author.as_str(), &empty),
        ("category", &format!("/category/{section}/"), &empty),
        ("tag", &format!("/tag/{subject}/"), &empty),
        ("search", "/", &query),
    ] {
        result[name] = as_html(listing(&db, route, params, false, Some(&config), false).await?)
            .await?
            .into();
    }
    for (name, path) in [
        ("ampHome", "/"),
        ("ampAuthor", author.as_str()),
        ("ampTag", &format!("/tag/{subject}/")),
    ] {
        result[name] = as_html(listing(&db, path, &empty, true, Some(&config), false).await?)
            .await?
            .into();
    }
    for (name, amp) in [("article", false), ("amp", true)] {
        result[name] = as_html(story(&db, row.clone(), None, amp, Some(&config), false).await?)
            .await?
            .into();
    }
    if crate::info::ready(&db).await? {
        for path in crate::info::PATHS {
            for amp in [false, true] {
                let name = if amp {
                    format!("{path}?amp=1")
                } else {
                    path.to_string()
                };
                result["info"][name] =
                    as_html(crate::info::page(&db, path, amp, Some(&config)).await?)
                        .await?
                        .into();
            }
        }
    }
    for posted in db.query("SELECT p.* FROM published p WHERE p.id IN (SELECT id FROM public_videos) ORDER BY p.id LIMIT 3",&[]).await?{
        let route:&str=posted.get("path");
        for amp in [false,true]{
            let key=if amp{format!("{route}?amp=1")}else{route.to_owned()};
            result["videos"][key]=as_html(story(&db,posted.clone(),None,amp,Some(&config),false).await?).await?.into();
        }
    }
    Ok(result)
}

// Offline proof only, deliberately unreachable over HTTP. Stream one public
// revision at a time to the workstation validator without saving HTML to disk.
pub async fn archive_proof(pool: &deadpool_postgres::Pool, figures_only: bool) -> Result<()> {
    use std::io::{IsTerminal, Write};
    if std::io::stdout().is_terminal() {
        return Err("검사기로만 전달할 수 있습니다.".into());
    }
    let db = pool.get().await?;
    db.batch_execute("SET default_transaction_read_only=on")
        .await?;
    let cfg = Channels::load(&db).await?;
    let projected_reader = uses_reader_views(&db).await?;
    let ids = db
        .query(
            "SELECT id,live FROM articles WHERE live IS NOT NULL AND NOT in_trash AND published_at<=statement_timestamp()
        AND (NOT $1::bool OR id IN (SELECT article_id FROM wp_figure_blocks)) ORDER BY id",
            &[&figures_only],
        )
        .await?;
    let mut dest = std::io::BufWriter::new(std::io::stdout().lock());
    for key in ids {
        let id: i64 = key.get(0);
        let rev: i32 = key.get(1);
        let row = db
            .query_opt(
                "SELECT * FROM published WHERE id=$1 AND live=$2",
                &[&id, &rev],
            )
            .await?
            .ok_or_else(Fault::conflict)?;
        let html =
            as_html(story(&db, row.clone(), None, false, Some(&cfg), projected_reader).await?)
                .await?;
        let amp = as_html(story(&db, row, None, true, Some(&cfg), projected_reader).await?).await?;
        let record = serde_json::json!({"id":id,"live":rev,"html":html,"amp":amp});
        serde_json::to_writer(&mut dest, &record)?;
        dest.write_all(b"\n")?;
    }
    dest.flush()?;
    Ok(())
}

#[cfg(test)]
mod calendar_test {
    use super::archive_window;

    #[test]
    fn periods_begin_on_a_valid_seoul_date() {
        for (text, start, span) in [
            ("2025", "2025-01-01", "1 year"),
            ("2024/02", "2024-02-01", "1 month"),
            ("2024/02/29", "2024-02-29", "1 day"),
            ("9999/12/31", "9999-12-31", "1 day"),
        ] {
            let parts = text.split('/').collect::<Vec<_>>();
            let (begin, unit) = archive_window(&parts).unwrap();
            assert_eq!(begin.to_string(), start);
            assert_eq!(unit, span);
        }
        assert!(archive_window(&[]).is_none());
        for text in [
            "",
            "0000",
            "２０２４",
            "2024/2",
            "2023/02/29",
            "2024/01/00",
            "2024/02/29/00",
            "2001/1a",
        ] {
            let parts = text.split('/').collect::<Vec<_>>();
            assert!(archive_window(&parts).is_none());
        }
    }
}
