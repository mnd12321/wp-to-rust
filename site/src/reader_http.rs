//! The anonymous router has no listener. The reader-proof CLI sends only GET
//! and HEAD. Write tests run in a separate binary with a disposable database.
use crate::{Channels, Fault, Result, channels, discussion, download, inquiries, pages};
use axum::{
    Json, Router,
    body::{Body, to_bytes},
    extract::{DefaultBodyLimit, Request, rejection::JsonRejection},
    http::{HeaderValue, Method, StatusCode, header},
    middleware::{self, Next},
    response::{IntoResponse, Response},
    routing::{get, post},
};
use deadpool_postgres::Pool;
use serde::Deserialize;
use serde_json::json;
use std::{
    collections::BTreeMap,
    io::{BufRead, Read},
    sync::Arc,
};
use tower::ServiceExt;

// Never echo a rejected JSON value or an arbitrary field name to the browser.
pub(crate) type FormJson<T> = std::result::Result<Json<T>, JsonRejection>;
pub(crate) fn decode<T>(input: FormJson<T>) -> Result<T> {
    input.map(|Json(data)| data).map_err(|err| {
        if err.status() == StatusCode::PAYLOAD_TOO_LARGE {
            Fault(StatusCode::PAYLOAD_TOO_LARGE, "입력 크기를 줄여 주세요.")
        } else {
            Fault::from("입력한 내용을 확인해 주세요.")
        }
    })
}

async fn worker() -> Response {
    let w = channels::worker_proof();
    let mut response = w["body"]
        .as_str()
        .expect("fixed worker")
        .to_owned()
        .into_response();
    for (k, v) in w["headers"].as_object().expect("fixed headers") {
        response.headers_mut().insert(
            header::HeaderName::from_bytes(k.as_bytes()).expect("fixed name"),
            HeaderValue::from_str(v.as_str().expect("fixed text")).expect("fixed value"),
        );
    }
    response
}

// The old zone has a catch-all TTL override. At cutover it must be
// replaced by a dynamic bypass and origin-respecting TTLs for uploads.
// The path alone never proves that an upload is already public.
fn edge_cache(uri: &axum::http::Uri, status: StatusCode, archived: bool) -> &'static str {
    if archived
        && uri.query().is_none()
        && uri.path().starts_with("/wp-content/uploads/")
        && matches!(status, StatusCode::OK | StatusCode::NOT_MODIFIED)
    {
        "max-age=3600, must-revalidate"
    } else {
        "no-store"
    }
}

#[cfg(test)]
mod edge_policy {
    use super::*;
    use axum::http::Uri;

    #[test]
    fn proof_is_bound_to_an_unqualified_full_archive_response() {
        let image: Uri = "/wp-content/uploads/2024/01/file.jpg".parse().unwrap();
        for path in [
            "/",
            "/feed/",
            "/news-sitemap.xml",
            "/page-sitemap.xml",
            "/sw.js",
            "/robots.txt",
            "/car/test/",
            "/car/test/?amp=1",
            "/desk",
            "/api/reader/comments",
            "/wp-content/uploads/2024/01/file.jpg?q=1",
        ] {
            let resource: Uri = path.parse().unwrap();
            assert_eq!(edge_cache(&resource, StatusCode::OK, true), "no-store");
        }
        assert_eq!(edge_cache(&image, StatusCode::OK, false), "no-store");
        for status in [200, 304, 206, 301, 302, 404, 416, 503] {
            let rule = edge_cache(&image, StatusCode::from_u16(status).unwrap(), true);
            assert_eq!(
                rule,
                if matches!(status, 200 | 304) {
                    "max-age=3600, must-revalidate"
                } else {
                    "no-store"
                }
            );
        }
    }
}

// These endpoints use neither cookies nor staff credentials. The two client
// scripts issue same-origin JSON requests, not navigations or regular forms.
fn reader_submission(req: &Request) -> bool {
    let h = req.headers();
    let single = |key: &'static str, value: &str| {
        let mut all = h.get_all(key).iter();
        all.next().is_some_and(|v| v == value) && all.next().is_none()
    };
    req.uri().query().is_none()
        && single("origin", crate::render::ORIGIN)
        && single("x-econ-reader", "1")
        && single("content-type", "application/json")
        && (!h.contains_key("sec-fetch-site") || single("sec-fetch-site", "same-origin"))
        && !h.contains_key("x-econ-actor")
        && !h.contains_key("x-econ-editor")
}

pub(crate) async fn guard(req: Request, next: Next) -> Response {
    let host = req
        .headers()
        .get(header::HOST)
        .and_then(|h| h.to_str().ok());
    let uri = req.uri().clone();
    let path = uri.path();
    let submit = req.method() == Method::POST
        && matches!(path, "/api/reader/comments" | "/api/reader/contact");
    let api = path == "/api/reader/comments" || submit;
    let index = path == "/sitemap_index.xml";
    let www = matches!(host, Some("www.econmingle.com" | "www.econmingle.com:443"));
    let script = matches!(path, "/static/reader.js" | "/static/contact.js");
    let protected = matches!(
        path.split('/').nth(1).unwrap_or_default(),
        "api" | "desk" | "preview" | "health" | "wp-json" | "wp-admin" | "wp-login.php" | "static"
    ) && !api
        && !script;
    let mut response = if !(www || matches!(host, Some("econmingle.com" | "econmingle.com:443")))
        || req.headers().get_all(header::HOST).iter().count() != 1
        || req.uri().authority().is_some()
        || req.uri().scheme().is_some()
    {
        StatusCode::MISDIRECTED_REQUEST.into_response()
    } else if protected || req.headers().contains_key(header::AUTHORIZATION) {
        StatusCode::NOT_FOUND.into_response()
    } else if submit && (www || !reader_submission(&req)) {
        StatusCode::FORBIDDEN.into_response()
    } else if !submit && !matches!(*req.method(), Method::GET | Method::HEAD) {
        StatusCode::METHOD_NOT_ALLOWED.into_response()
    } else if www {
        // Never derive the redirect authority from forwarded headers.
        let tail = req.uri().path_and_query().map_or("/", |p| p.as_str());
        (
            StatusCode::MOVED_PERMANENTLY,
            [(header::LOCATION, format!("{}{tail}", crate::render::ORIGIN))],
        )
            .into_response()
    } else {
        next.run(req).await
    };
    let status = response.status();
    let archived = response.extensions().get::<download::Archived>().is_some()
        && !response.headers().contains_key(header::SET_COOKIE);
    let h = response.headers_mut();
    h.insert(
        "cloudflare-cdn-cache-control",
        HeaderValue::from_static(edge_cache(&uri, status, archived)),
    );
    h.insert(
        header::X_CONTENT_TYPE_OPTIONS,
        HeaderValue::from_static("nosniff"),
    );
    h.insert(
        header::REFERRER_POLICY,
        HeaderValue::from_static("strict-origin-when-cross-origin"),
    );
    if api || status.is_client_error() || status.is_server_error() {
        h.insert(
            "x-robots-tag",
            HeaderValue::from_static("noindex, nofollow"),
        );
        h.insert(
            header::CACHE_CONTROL,
            HeaderValue::from_static("private, no-store"),
        );
    } else {
        h.entry(header::CACHE_CONTROL)
            .or_insert(HeaderValue::from_static(
                "public, max-age=0, must-revalidate",
            ));
    }
    // The existing XML index itself is not a search result. The listed
    // HTML documents and image responses must not inherit this header.
    if index && status.is_success() {
        h.insert("x-robots-tag", HeaderValue::from_static("noindex"));
    }
    if status == StatusCode::SERVICE_UNAVAILABLE {
        h.insert(header::RETRY_AFTER, HeaderValue::from_static("30"));
    }
    if h.get(header::CONTENT_TYPE)
        .is_some_and(|v| v == "image/svg+xml")
    {
        h.insert(header::CONTENT_SECURITY_POLICY,HeaderValue::from_static("sandbox; default-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'none'"));
    }
    // Only the successful AMP document is meant to run in external viewers.
    // A parent policy does not constrain child ad, map or video frames.
    if h.get(header::CONTENT_TYPE)
        .is_some_and(|v| v.as_bytes().starts_with(b"text/html"))
        && !(status == StatusCode::OK
            && pages::query_params(&uri)
                .get("amp")
                .is_some_and(|v| v == "1"))
    {
        h.insert(
            header::X_FRAME_OPTIONS,
            HeaderValue::from_static("SAMEORIGIN"),
        );
        h.insert(
            header::CONTENT_SECURITY_POLICY,
            HeaderValue::from_static(
                "base-uri 'self'; object-src 'none'; form-action 'self'; frame-ancestors 'self'",
            ),
        );
    }
    h.entry(header::CONTENT_SECURITY_POLICY)
        .or_insert(HeaderValue::from_static(
            "base-uri 'self'; object-src 'none'; form-action 'self'",
        ));
    response
}

pub async fn router(pool: Pool) -> Result<Router> {
    let (config, projected_reader) = {
        let db = pool.get().await?;
        // Pick the query for this pool once. Database grants and the
        // isolated reader's startup policy enforce visibility independently.
        let projected = db
            .query_one("SELECT current_user='econ_reader'", &[])
            .await?
            .get(0);
        (Channels::load(&db).await?, projected)
    };
    // Distinct process state, including the cache. No desk routes, dev assets,
    // scheduled worker, machine keys or authenticated views.
    let mut site = crate::new_site(pool, Some(Arc::new(config)));
    site.projected_reader = projected_reader;
    Ok(Router::new()
        .route(
            "/favicon.ico",
            get(|| async {
                (
                    StatusCode::FOUND,
                    [(header::LOCATION, crate::edition::icon_url(32))],
                )
            }),
        )
        .route("/robots.txt", get(|| async { channels::robots() }))
        .route("/ads.txt", get(channels::sellers))
        .route("/ads", get(channels::sellers))
        .route("/sw.js", get(worker))
        .route("/wp-content/uploads/{*key}", get(download::get))
        .route("/static/reader.js", get(crate::reader_script))
        .route("/static/contact.js", get(crate::contact_script))
        .route(
            "/api/reader/comments",
            get(discussion::window)
                .merge(post(discussion::submit).layer(DefaultBodyLimit::max(4096))),
        )
        .route(
            "/api/reader/contact",
            post(inquiries::receive).layer(DefaultBodyLimit::max(32 * 1024)),
        )
        .route("/comments/feed", get(crate::comments_feed))
        .route("/comments/{id}", get(discussion::jump))
        .fallback_service(get(pages::view).with_state(site.clone()))
        .with_state(site)
        .layer(middleware::from_fn(guard)))
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Input {
    path: String,
    host: Option<String>,
    validator: Option<String>,
    #[serde(default)]
    head: bool,
    #[serde(default)]
    first_bytes: bool,
    #[serde(default)]
    accept_webp: bool,
}
const BAD: Fault = Fault(
    StatusCode::BAD_REQUEST,
    "공개 응답 검증 입력을 확인해 주세요.",
);
pub async fn check(pool: Pool) -> Result<()> {
    let service = router(pool).await?;
    let mut input = std::io::BufReader::new(std::io::stdin());
    loop {
        let mut line = String::new();
        if input
            .by_ref()
            .take(8192)
            .read_line(&mut line)
            .map_err(|_| BAD)?
            == 0
        {
            break;
        }
        if !line.ends_with('\n') {
            return Err(BAD);
        }
        let data: Input = serde_json::from_str(&line)?;
        if !data.path.starts_with('/')
            || data.path.starts_with("//")
            || data.path.contains(['#', '\\'])
            || !data.path.bytes().all(|b| b.is_ascii_graphic())
        {
            return Err(BAD);
        }
        let mut request = axum::http::Request::builder()
            .method(if data.head { Method::HEAD } else { Method::GET })
            .header(
                header::HOST,
                data.host.as_deref().unwrap_or("econmingle.com"),
            )
            .uri(&data.path);
        if data.first_bytes {
            request = request.header(header::RANGE, "bytes=0-3");
        }
        if data.accept_webp {
            request = request.header(header::ACCEPT, "image/webp,image/*");
        }
        if let Some(tag) = data.validator {
            request = request.header(header::IF_NONE_MATCH, tag);
        }
        let response = service
            .clone()
            .oneshot(request.body(Body::empty()).map_err(|_| BAD)?)
            .await
            .expect("infallible service");
        let (parts, body) = response.into_parts();
        let headers = parts
            .headers
            .iter()
            .map(|(n, v)| Ok((n.as_str(), v.to_str().map_err(|_| BAD)?)))
            .collect::<Result<BTreeMap<_, _>>>()?;
        let body = to_bytes(body, 64 * 1024 * 1024).await.map_err(|_| BAD)?;
        let text = if headers
            .get("content-type")
            .is_some_and(|m| m.starts_with("image/") || m.starts_with("video/"))
        {
            ""
        } else {
            std::str::from_utf8(&body).map_err(|_| BAD)?
        };
        let out = json!({"status":parts.status.as_u16(),"headers":headers,"text":text,
            "size":body.len(),"sha256":crate::store::digest(&body)});
        println!("{out}");
    }
    Ok(())
}
