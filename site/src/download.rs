use crate::{Fault, Result, Site, store};
use axum::{
    body::Body,
    extract::State,
    http::{HeaderMap, Method, StatusCode, Uri, header::*},
    response::Response,
};
use percent_encoding::{AsciiSet, NON_ALPHANUMERIC, percent_decode_str, utf8_percent_encode};
use std::fmt::Write;
use std::sync::{Arc, LazyLock};
use tokio::sync::{OwnedSemaphorePermit, Semaphore};
use unicode_normalization::UnicodeNormalization;

// Retain the permit until the last socket buffer is released, including partial downloads.
static RESPONSE_MIB: LazyLock<Arc<Semaphore>> = LazyLock::new(|| Arc::new(Semaphore::new(192)));
struct LeasedBytes(Vec<u8>, #[allow(dead_code)] OwnedSemaphorePermit);
impl AsRef<[u8]> for LeasedBytes {
    fn as_ref(&self) -> &[u8] {
        &self.0
    }
}

const COMPONENT: &AsciiSet = &NON_ALPHANUMERIC
    .remove(b'-')
    .remove(b'_')
    .remove(b'.')
    .remove(b'~');

// Decode each segment exactly once. Case normalization applies to the percent
// triplets only. Historical path names remain case-sensitive.
fn candidates(path: &str) -> Vec<String> {
    if path.len() > 4096 || !path.starts_with("/wp-content/uploads/") {
        return vec![];
    }
    let mut plain = String::new();
    let mut upper = String::new();
    let mut lower = String::new();
    for part in path[1..].split('/') {
        let Ok(decoded) = percent_decode_str(part).decode_utf8() else {
            return vec![];
        };
        if matches!(decoded.as_ref(), "" | "." | "..")
            || decoded.contains(['/', '\\'])
            || decoded.chars().any(char::is_control)
        {
            return vec![];
        }
        plain.push('/');
        plain.push_str(&decoded);
        let encoded = utf8_percent_encode(&decoded, COMPONENT).to_string();
        upper.push('/');
        upper.push_str(&encoded);
        lower.push('/');
        let mut bytes = encoded.bytes();
        while let Some(c) = bytes.next() {
            if c == b'%' {
                let a = char::from(bytes.next().unwrap()).to_ascii_lowercase();
                let b = char::from(bytes.next().unwrap()).to_ascii_lowercase();
                write!(lower, "%{a}{b}").unwrap();
            } else {
                lower.push(c as char)
            }
        }
    }
    vec![path.into(), plain, upper, lower]
}
#[derive(Debug, PartialEq, Eq)]
enum Selection {
    Full,
    Part(usize, usize),
    Unsatisfied,
}
fn byte_range(header: &str, len: usize) -> Selection {
    use Selection::*;
    if len == 0 {
        return Selection::Unsatisfied;
    }
    let Some((unit, range)) = header.trim().split_once('=') else {
        return Full;
    };
    if !unit.eq_ignore_ascii_case("bytes") || range.contains(',') {
        return Full;
    }
    let Some((left, right)) = range.split_once('-') else {
        return Full;
    };
    if !left
        .bytes()
        .chain(right.bytes())
        .all(|b| b.is_ascii_digit())
    {
        return Full;
    }
    if left.is_empty() {
        return match right.parse::<usize>() {
            Ok(0) => Unsatisfied,
            Ok(size) => Part(len.saturating_sub(size), len - 1),
            Err(_) => Full,
        };
    }
    let Ok(start) = left.parse::<usize>() else {
        return Full;
    };
    let end = if right.is_empty() {
        len - 1
    } else if let Ok(n) = right.parse::<usize>() {
        n
    } else {
        return Full;
    };
    if !right.is_empty() && end < start {
        return Full;
    }
    if start >= len {
        return Unsatisfied;
    }
    Part(start, end.min(len - 1))
}
async fn lookup(s: &Site, paths: &[String], fingerprint: &str) -> Result<tokio_postgres::Row> {
    let db = s.pool.get().await?;
    if s.projected_reader {
        // A generic plan over all variants can scan the entire protected media
        // view for every GET. Resolve a registered legacy path by its indexed
        // fingerprint first. The same file verification and range rules apply.
        let archive = db
            .prepare_cached(
                "SELECT r.object_key,r.mime,r.sha256,r.byte_count,w.object_key IS NOT NULL,
                    NULL::bigint,NULL::bytea,true
               FROM reader.wp_image_routes r LEFT JOIN reader.wp_offloaded w USING(object_key)
              WHERE r.path_hash=$1",
            )
            .await?;
        if let Some(row) = db.query_opt(&archive, &[&fingerprint]).await? {
            return Ok(row);
        }
    }
    let lookup=db.prepare_cached(
  "WITH matched AS (
      SELECT object_key,mime,0 AS priority,NULL::bigint AS asset,true AS archived FROM wp_image_routes WHERE path_hash=$2
      UNION ALL SELECT r.object_key,r.mime,0,NULL::bigint,true FROM wp_recovered f JOIN wp_image_routes r ON r.path_hash=f.target_hash WHERE f.path_hash=$2
      UNION ALL SELECT object_key,'video/mp4',0,NULL::bigint,true FROM video_files WHERE path=ANY($1)
      UNION ALL SELECT digest||'-full',mime,array_position($1::text[],path),id,false FROM media
        WHERE NOT wp_source AND path=ANY($1)
      UNION ALL SELECT digest||'-thumb','image/webp',array_position($1::text[],thumb),id,false FROM media
        WHERE NOT wp_source AND thumb=ANY($1)
      UNION ALL SELECT digest||'-full',mime,array_position($1::text[],path),media_id,false FROM media_variants WHERE path=ANY($1)
   ) SELECT m.object_key,m.mime,o.sha256,o.byte_count,w.object_key IS NOT NULL,CASE WHEN m.asset IS NOT NULL AND NOT EXISTS(SELECT FROM public_assets WHERE media_id=m.asset) AND NOT EXISTS(SELECT FROM media WHERE id=m.asset AND wp_source) THEN m.asset END,NULL::bytea,m.archived FROM matched m
     LEFT JOIN LATERAL (SELECT sha256,byte_count FROM media_objects WHERE object_key=m.object_key LIMIT 1) o ON true LEFT JOIN wp_offloaded w USING(object_key) ORDER BY priority LIMIT 1").await?;
    let normal = db.query_opt(&lookup, &[&paths, &fingerprint]).await?;
    if let Some(ordinary) = normal {
        Ok(ordinary)
    } else {
        db.query_opt("SELECT NULL::text,mime,sha256,octet_length(content)::bigint,false,NULL::bigint,content,false
             FROM wp_static_responses WHERE path_hash=$1",&[&fingerprint]).await?.ok_or_else(Fault::not_found)
    }
}

// Set only for imported routes that have no private state or publication lifecycle.
#[derive(Clone, Copy)]
pub(crate) struct Archived;
pub async fn get(
    State(s): State<Site>,
    method: Method,
    uri: Uri,
    headers: HeaderMap,
) -> Result<Response> {
    let paths = candidates(uri.path());
    if paths.is_empty() {
        return Err(Fault::not_found());
    }
    let relative = paths[1]
        .strip_prefix("/wp-content/uploads/")
        .ok_or_else(Fault::not_found)?;
    let normalized: String = relative.nfc().collect();
    let fingerprint = store::digest(normalized.as_bytes());
    let row = lookup(&s, &paths, &fingerprint).await?;
    if let Some(id) = row.get::<_, Option<i64>>(5) {
        if s.channels.is_some() {
            return Err(Fault::not_found());
        }
        let actor = crate::staff::identity(&s, &headers)
            .await
            .map_err(|_| Fault::not_found())?;
        if let Some(key) = actor.scope()
            && s.pool
                .get()
                .await?
                .query_opt(
                    "SELECT FROM media_owners WHERE media_id=$1 AND account=$2::text::uuid",
                    &[&id, &key],
                )
                .await?
                .is_none()
        {
            return Err(Fault::not_found());
        }
    }
    let mime: &str = row.get(1);
    if !matches!(
        mime,
        "image/jpeg"
            | "image/png"
            | "image/svg+xml"
            | "image/webp"
            | "image/gif"
            | "image/avif"
            | "image/tiff"
            | "video/mp4"
    ) {
        return Err(Fault::not_found());
    }
    let hash = row
        .get::<_, Option<&str>>(2)
        .ok_or_else(store::unavailable)?;
    let len: i64 = row.get(3);
    let tag = format!("\"{hash}\"");
    let builder = Response::builder()
        .header(ETAG, &tag)
        .header(ACCEPT_RANGES, "bytes");
    let builder = if s.channels.is_some() && len > 0 && row.get::<_, bool>(7) {
        builder.extension(Archived)
    } else {
        builder
    };
    if crate::pages::unchanged(&headers, &tag) {
        return Ok(builder
            .status(StatusCode::NOT_MODIFIED)
            .body(Body::empty())
            .unwrap());
    }
    let range = if method == Method::GET
        && headers
            .get(IF_RANGE)
            .is_none_or(|s| s.as_bytes() == tag.as_bytes())
    {
        headers
            .get(RANGE)
            .and_then(|v| v.to_str().ok())
            .map(|r| byte_range(r, len as usize))
            .unwrap_or(Selection::Full)
    } else {
        Selection::Full
    };
    if range == Selection::Unsatisfied {
        return Ok(builder
            .status(StatusCode::RANGE_NOT_SATISFIABLE)
            .header(CONTENT_RANGE, format!("bytes */{len}"))
            .body(Body::empty())
            .unwrap());
    }
    let budget = (len as u64).div_ceil(1024 * 1024) as u32;
    let permit = tokio::time::timeout(
        std::time::Duration::from_secs(4),
        RESPONSE_MIB.clone().acquire_many_owned(budget),
    )
    .await
    .map_err(|_| store::unavailable())?
    .map_err(|_| store::unavailable())?;
    let bytes = if let Some(icon) = row.get::<_, Option<Vec<u8>>>(6) {
        if icon.len() as i64 != len
            || store::digest(&icon) != hash
            || !matches!((mime, len), ("image/svg+xml", 1..=8192) | ("image/png", 0))
        {
            return Err(store::unavailable());
        }
        icon
    } else {
        if mime == "image/svg+xml" || len <= 0 {
            return Err(store::unavailable());
        }
        store::read_verified(row.get(0), len, hash, row.get(4)).await?
    };
    let bytes = axum::body::Bytes::from_owner(LeasedBytes(bytes, permit));
    let builder = builder
        .header(CONTENT_TYPE, mime)
        .header(CONTENT_ENCODING, "identity");
    if let Selection::Part(first, last) = range {
        let part = bytes.slice(first..=last);
        return Ok(builder
            .status(StatusCode::PARTIAL_CONTENT)
            .header(CONTENT_LENGTH, part.len())
            .header(CONTENT_RANGE, format!("bytes {first}-{last}/{len}"))
            .body(Body::from(part))
            .unwrap());
    }
    Ok(builder
        .header(CONTENT_LENGTH, len)
        .body(if method == Method::HEAD {
            Body::empty()
        } else {
            Body::from(bytes)
        })
        .unwrap())
}
#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn exact_name() {
        let url = "/wp-content/uploads/2026/12/Mixed-%Ec%84%9C%ec%9a%b8.png";
        let names = candidates(url);
        assert!(names.contains(&"/wp-content/uploads/2026/12/Mixed-서울.png".to_string()));
        assert_eq!(
            names[2],
            "/wp-content/uploads/2026/12/Mixed-%EC%84%9C%EC%9A%B8.png"
        );
        assert_eq!(
            names[3],
            "/wp-content/uploads/2026/12/Mixed-%ec%84%9c%ec%9a%b8.png"
        );
        for part in ["..", "%2E%2e", "%2f", "%5c", "%00", "%fe", "%FF", ""] {
            assert!(candidates(&format!("/wp-content/uploads/{part}/x")).is_empty());
        }
    }
    #[test]
    fn range_bounds() {
        use Selection::*;
        for (spec, expected) in [
            ("0-0", Part(0, 0)),
            ("3-", Part(3, 9)),
            ("10-", Unsatisfied),
            ("0-100", Part(0, 9)),
            ("-1", Part(9, 9)),
            ("-100", Part(0, 9)),
            ("-0", Unsatisfied),
            ("5-3", Full),
            ("-", Full),
            ("1-2,3-5", Full),
            ("abc", Full),
        ] {
            assert_eq!(byte_range(&format!("bytes={spec}"), 10), expected);
        }
    }
}
