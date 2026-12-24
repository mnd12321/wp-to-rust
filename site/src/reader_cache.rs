//! Only anonymous reader HTML, explicit AMP and selected query-free XML qualify.
//! Retain only a typed response and its weak body validator, never cookies or a draft.
use crate::{Fault, Result, Site, domain::section, pages, staff::Actor};
use axum::{
    body::{Bytes, HttpBody, to_bytes},
    http::{
        HeaderMap, HeaderValue, StatusCode, Uri,
        header::{CONTENT_TYPE, ETAG},
    },
    response::{Html, IntoResponse, Response},
};
use serde_json::{Value, json};
use std::{
    collections::{HashMap, VecDeque},
    sync::{Arc, Mutex, Weak},
    time::{Duration, Instant},
};
use tokio::sync::Mutex as Gate;

const LIMIT: usize = 32 * 1024 * 1024;
const MAX_ITEM: usize = 512 * 1024;
const MAX_ENTRIES: usize = 1024;
const TTL: Duration = Duration::from_secs(30);
const BUSY: Fault = Fault(
    StatusCode::SERVICE_UNAVAILABLE,
    "최신 발행본을 확인할 수 없습니다. 잠시 후 다시 시도해 주세요.",
);

#[derive(Clone, Debug, Hash, PartialEq, Eq)]
struct Stamp {
    epoch: i64,
    day: String,
    newest: Option<jiff::Timestamp>,
    enabled: bool,
}
async fn stamp(s: &Site) -> Result<Stamp> {
    let db = s.pool.get().await?;
    // A future-dated row can enter the public set without another transaction.
    // Compare the latest eligible publication and the issue date in Seoul, too.
    // Retain the timestamp type. Ordering by its text alias sorts the whole archive.
    let query = db
        .prepare_cached(
            "SELECT epoch,enabled,(statement_timestamp() AT TIME ZONE 'Asia/Seoul')::date::text,
        (SELECT a.published_at FROM articles a WHERE a.live IS NOT NULL AND NOT a.in_trash
          AND a.published_at<=statement_timestamp() ORDER BY a.published_at DESC LIMIT 1)
        FROM reader_freshness WHERE singleton",
        )
        .await
        .map_err(|_| BUSY)?;
    let r = db.query_one(&query, &[]).await.map_err(|_| BUSY)?;
    Ok(Stamp {
        epoch: r.get(0),
        enabled: r.get(1),
        day: r.get(2),
        newest: r.get(3),
    })
}
#[derive(Clone)]
struct Stored {
    data: Bytes,
    xml: Option<(&'static str, HeaderValue)>,
}
impl Stored {
    fn len(&self) -> usize {
        self.data.len()
    }
    fn response(self) -> Response {
        if let Some((mime, tag)) = self.xml {
            (
                [(CONTENT_TYPE, HeaderValue::from_static(mime)), (ETAG, tag)],
                self.data,
            )
                .into_response()
        } else {
            Html(self.data).into_response()
        }
    }
}
impl From<Bytes> for Stored {
    fn from(data: Bytes) -> Self {
        Self { data, xml: None }
    }
}
struct Page {
    created: Instant,
    body: Stored,
}
#[derive(Default)]
struct Store {
    stamp: Option<Stamp>,
    items: HashMap<String, Page>,
    order: VecDeque<String>,
    size: usize,
    gates: HashMap<(Stamp, String), Weak<Gate<()>>>,
    hits: u64,
    misses: u64,
    skips: u64,
    evictions: u64,
    waits: u64,
    changes: u64,
    fenced: u64,
}
impl Store {
    fn reset(&mut self, key: Option<&Stamp>) {
        if self.stamp.as_ref() != key {
            if self.stamp.is_some() {
                self.changes += 1
            }
            self.items.clear();
            self.order.clear();
            self.size = 0;
            self.stamp = key.cloned();
        }
    }
    fn expire(&mut self, now: Instant) {
        while self
            .order
            .front()
            .is_some_and(|key| now.duration_since(self.items[key].created) >= TTL)
        {
            self.pop()
        }
    }
    fn pop(&mut self) {
        if let Some(key) = self.order.pop_front() {
            self.size -= self.items.remove(&key).unwrap().body.len();
            self.evictions += 1;
        }
    }
    fn get(&mut self, stamp: &Stamp, key: &str) -> Option<Stored> {
        // A slow reader of a previous revision cannot roll back the current store.
        if self
            .stamp
            .as_ref()
            .is_some_and(|current| current.epoch > stamp.epoch)
        {
            return None;
        }
        self.reset(Some(stamp));
        self.expire(Instant::now());
        let body = self.items.get(key)?.body.clone();
        self.hits += 1;
        Some(body)
    }
    fn put(&mut self, stamp: &Stamp, key: &str, body: impl Into<Stored>, now: Instant) {
        let body = body.into();
        if self.stamp.as_ref() != Some(stamp)
            || self.items.contains_key(key)
            || body.len() > MAX_ITEM
        {
            return;
        }
        self.expire(now);
        while self.size + body.len() > LIMIT || self.items.len() >= MAX_ENTRIES {
            self.pop()
        }
        self.size += body.len();
        self.items
            .insert(key.to_owned(), Page { created: now, body });
        self.order.push_back(key.to_owned());
    }
    fn gate(&mut self, stamp: &Stamp, key: &str) -> Option<Arc<Gate<()>>> {
        let flight = (stamp.clone(), key.to_owned());
        if let Some(gate) = self.gates.get(&flight).and_then(Weak::upgrade) {
            return Some(gate);
        }
        if self.gates.len() >= 256 {
            self.gates.retain(|_, v| v.strong_count() > 0);
            if self.gates.len() >= 256 {
                return None;
            }
        }
        let gate = Arc::new(Gate::new(()));
        self.gates.insert(flight, Arc::downgrade(&gate));
        Some(gate)
    }
}
#[derive(Default)]
pub(crate) struct Cache(Mutex<Store>, Gate<()>);
impl Cache {
    fn lock(&self) -> std::sync::MutexGuard<'_, Store> {
        self.0.lock().unwrap_or_else(|e| e.into_inner())
    }
    pub fn clear(&self) {
        self.lock().reset(None)
    }
    pub fn stats(&self, epoch: i64) -> Value {
        let mut state = self.lock();
        if state.stamp.as_ref().is_some_and(|n| n.epoch < epoch) {
            state.reset(None)
        }
        state.expire(Instant::now());
        json!({"hits":state.hits,"misses":state.misses,"bypass":state.skips,"entries":state.items.len(),
            "bytes":state.size,"limit":LIMIT,"evictions":state.evictions,"waits":state.waits,
            "changes":state.changes,"fenced":state.fenced,"ttl":TTL.as_secs()})
    }
}
// News entries expire without a write. Their index and the live news
// sitemap must always be recomputed at the exact time of the request.
fn xml_route(p: &str) -> Option<&'static str> {
    match p {
        "/feed/" | "/feed/rss2/" | "/feed/csfeed/" | "/feed/mdfeed/" => {
            Some("application/rss+xml; charset=utf-8")
        }
        "/feed/atom/" => Some("application/atom+xml; charset=utf-8"),
        _ => {
            let page = p.strip_prefix("/post-sitemap")?.strip_suffix(".xml")?;
            (!page.is_empty()
                && page.len() <= 6
                && !page.starts_with('0')
                && page.bytes().all(|b| b.is_ascii_digit()))
            .then_some("application/xml; charset=utf-8")
        }
    }
}
fn reusable(uri: &Uri, h: &HeaderMap) -> bool {
    if let Some(mime) = xml_route(uri.path()) {
        return h.len() == 2
            && h.get(CONTENT_TYPE).is_some_and(|value| value == mime)
            && h.get(ETAG)
                .and_then(|v| v.to_str().ok())
                .and_then(|tag| tag.strip_prefix("W/\"")?.strip_suffix('"'))
                .is_some_and(crate::transfer::valid_sha);
    }
    h.len() == 1
        && h.get(CONTENT_TYPE)
            .is_some_and(|v| v == "text/html; charset=utf-8")
}
fn eligible(uri: &Uri, h: &HeaderMap) -> bool {
    if uri.scheme().is_some()
        || uri.authority().is_some()
        || !matches!(uri.query(), None | Some("amp=1"))
        || [
            "cookie",
            "authorization",
            "range",
            "x-econ-editor",
            "x-econ-actor",
            "x-econ-reader",
            "cache-control",
            "pragma",
        ]
        .iter()
        .any(|k| h.contains_key(*k))
    {
        return false;
    }
    let p = uri.path();
    if xml_route(p).is_some() {
        return uri.query().is_none();
    }
    if p.len() > 1024
        || !p.ends_with('/')
        || p.contains("//")
        || !p
            .bytes()
            .all(|b| b.is_ascii_alphanumeric() || b"/_-.%~".contains(&b))
    {
        return false;
    }
    let first = p.split('/').nth(1).unwrap_or_default();
    (p == "/"
        || section(first).is_some()
        || matches!(first, "tag" | "category" | "author" | "page"))
        && !p.contains("/feed/")
        && !p.contains("/attachment/")
}
fn marked(mut r: Response, status: &'static str) -> Response {
    r.headers_mut()
        .insert("x-reader-cache", HeaderValue::from_static(status));
    r
}
pub(crate) async fn read(
    s: &Site,
    uri: Uri,
    h: &HeaderMap,
    actor: Option<Actor>,
) -> Result<Response> {
    let cache = &s.cache;
    if actor.is_some() {
        cache.lock().skips += 1;
        return Ok(marked(pages::read(s.clone(), uri, actor).await?, "bypass"));
    }
    // A search or uncached list reads cards and photos in separate statements.
    // An edition change between them invalidates even a non-reusable response.
    let cacheable = eligible(&uri, h);
    let key = uri.path_and_query().map_or("", |v| v.as_str());
    for _ in 0..4 {
        let before = stamp(s).await?;
        if !cacheable || !before.enabled {
            let response = pages::read(s.clone(), uri.clone(), None).await;
            if stamp(s).await? != before {
                continue;
            }
            cache.lock().skips += 1;
            return Ok(marked(response?, "bypass"));
        }
        let gate = {
            let mut state = cache.lock();
            if let Some(body) = state.get(&before, key) {
                return Ok(marked(body.response(), "hit"));
            }
            state.gate(&before, key).ok_or(BUSY)?
        };
        let _flight = match gate.try_lock() {
            Ok(guard) => {
                // A prior renderer may have completed between lookup and try_lock.
                if let Some(body) = cache.lock().get(&before, key) {
                    return Ok(marked(body.response(), "hit"));
                }
                guard
            }
            Err(_) => {
                cache.lock().waits += 1;
                let guard = gate.lock().await;
                if stamp(s).await? != before {
                    continue;
                }
                if let Some(body) = cache.lock().get(&before, key) {
                    return Ok(marked(body.response(), "hit"));
                }
                guard
            }
        };
        let response = pages::read(s.clone(), uri.clone(), None).await;
        if stamp(s).await? != before {
            continue;
        }
        let response = response?;
        // Any unexpected header (for example Set-Cookie), large body or stream opts out.
        if response.status() != StatusCode::OK
            || !reusable(&uri, response.headers())
            || !response
                .body()
                .size_hint()
                .exact()
                .is_some_and(|n| n <= MAX_ITEM as u64)
        {
            cache.lock().skips += 1;
            return Ok(marked(response, "bypass"));
        }
        let xml = xml_route(uri.path()).zip(response.headers().get(ETAG).cloned());
        let bytes = to_bytes(response.into_body(), MAX_ITEM)
            .await
            .map_err(|_| BUSY)?;
        let mut state = cache.lock();
        state.misses += 1;
        let body = Stored { data: bytes, xml };
        state.put(&before, key, body.clone(), Instant::now());
        return Ok(marked(body.response(), "miss"));
    }
    // The isolated role cannot take a row lock. Keep its read-only grant
    // and let the client retry if all four snapshots changed.
    if s.projected_reader {
        return Err(BUSY);
    }
    serialized(s, uri).await
}

// Several consecutive publishes can overlap every optimistic attempt. As a
// last resort, hold a share lock on the small publication fence for one fresh
// uncached render. Only one request per pool may reserve a second connection.
// Never return a partial result on timeout or if the fence cannot be verified.
async fn serialized(s: &Site, uri: Uri) -> Result<Response> {
    let _single = s.cache.1.lock().await;
    let mut db = s.pool.get().await?;
    let tx = db.transaction().await?;
    tx.batch_execute(
        "SET LOCAL lock_timeout='2s'; SET LOCAL idle_in_transaction_session_timeout='6s'",
    )
    .await
    .map_err(|_| BUSY)?;
    tx.query_one(
        "SELECT epoch FROM reader_freshness WHERE singleton FOR SHARE",
        &[],
    )
    .await
    .map_err(|_| BUSY)?;
    {
        let mut state = s.cache.lock();
        state.skips += 1;
        state.fenced += 1;
    }
    let result = tokio::time::timeout(Duration::from_secs(5), async {
        // The issue date or eligibility of a scheduled story may change even
        // while the lock is held. Recheck both before sending anything.
        for _ in 0..2 {
            let before = stamp(s).await?;
            let response = pages::read(s.clone(), uri.clone(), None).await?;
            if stamp(s).await? == before {
                return Ok(marked(response, "bypass"));
            }
        }
        Err(BUSY)
    })
    .await
    .map_err(|_| BUSY)??;
    tx.commit().await.map_err(|_| BUSY)?;
    Ok(result)
}
#[cfg(test)]
mod tests {
    use super::*;
    fn key(n: i64) -> Stamp {
        Stamp {
            epoch: n,
            enabled: true,
            day: "01".to_string(),
            newest: None,
        }
    }
    #[test]
    fn cache_age_size_and_visibility_boundaries() {
        let mut x = Store::default();
        let first = key(1);
        let now = Instant::now();
        x.reset(Some(&first));
        let b = Bytes::from(vec![1; MAX_ITEM]);
        for n in 0..100 {
            x.put(&first, &n.to_string(), b.clone(), now)
        }
        assert_eq!((x.size, x.evictions), (LIMIT, 36));
        x.put(&first, "x", Bytes::from(vec![2; MAX_ITEM + 1]), now);
        assert!(x.get(&first, "x").is_none());
        x.expire(now + TTL);
        assert_eq!(x.size, 0);
        for field in ["day", "newest"] {
            x.reset(Some(&first));
            x.put(&first, "home", b.clone(), now);
            let mut next = first.clone();
            if field == "day" {
                next.day = "02".into()
            } else {
                next.newest = Some(jiff::Timestamp::UNIX_EPOCH)
            }
            assert!(x.get(&next, "home").is_none());
        }
        x.reset(Some(&key(2)));
        x.put(&first, "home", b, now);
        assert!(x.get(&first, "home").is_none());
        assert_eq!(x.size, 0);
    }
    #[test]
    fn anonymous_only() {
        for n in 0..100_000 {
            assert!(!eligible(
                &format!("/car/a/?p={n}").parse().unwrap(),
                &HeaderMap::new()
            ));
        }
        for p in ["/feed/", "/feed/atom/", "/post-sitemap58.xml"] {
            assert!(eligible(&p.parse().unwrap(), &HeaderMap::new()));
        }
        for p in [
            "/feed/?amp=1",
            "/post-sitemap-1.xml",
            "/post-sitemap01.xml",
            "/news-sitemap2.xml",
            "/sitemap_index.xml",
            "/car/a/feed/",
            "/desk/",
            "/preview/65/",
            "/api/",
            "/tag/t/feed/atom/",
            "/news-sitemap.xml",
            "/car/a/?amp=1&u=2",
        ] {
            assert!(!eligible(&p.parse().unwrap(), &HeaderMap::new()))
        }
        let mut h = HeaderMap::new();
        let uri = "/car/a/?amp=1".parse().unwrap();
        assert!(eligible(&uri, &h));
        h.insert("cookie", "x=1".parse().unwrap());
        assert!(!eligible(&uri, &h));
    }
}
