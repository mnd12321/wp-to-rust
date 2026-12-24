mod abilities;
mod automation;
mod automation_review;
mod captions;
mod channels;
mod draft_blocks;
mod stock_chart;
pub use channels::Channels;
pub mod db;
mod operations;
mod reader_cache;
mod reader_http;
pub use reader_http::{check as reader_http_check, router as reader_router};
mod redirects;
pub use pages::{archive_proof, release_proof};
mod delivery;
mod delivery_packet;
pub use delivery::record_local;
mod discussion;
mod distribution;
pub mod domain;
mod download;
mod edition;
mod figures;
mod files;
mod info;
mod inquiries;
mod intake;
pub use inquiries::capture_mail;
pub use intake::router as intake_router;
pub mod media;
mod pages;
mod publisher;
pub mod render;
mod review;
pub mod search;
mod session;
mod sitemap;
mod staff;
mod store;
mod syndication;
pub mod transfer;
mod video;
use axum::{
    Json, Router,
    body::Body,
    extract::{DefaultBodyLimit, Request, State},
    http::{HeaderValue, Method, StatusCode},
    middleware::{self, Next},
    response::{Html, IntoResponse, Response},
    routing::{get, post, put},
};
use deadpool_postgres::Pool;
use serde_json::json;
use std::sync::Arc;
use tower_http::services::ServeDir;

#[derive(Clone)]
pub struct Site {
    pub pool: Pool,
    projected_reader: bool,
    channels: Option<Arc<Channels>>,
    cache: Arc<reader_cache::Cache>,
    monitor: Arc<operations::Monitor>,
    redirects: Arc<redirects::Tracker>,
    pub(crate) sessions: Arc<session::Memory>,
    pub images: Arc<tokio::sync::Semaphore>,
}

#[derive(Debug)]
pub struct Fault(pub StatusCode, pub &'static str);
pub type Result<T> = std::result::Result<T, Fault>;
impl Fault {
    pub fn not_found() -> Self {
        Self(StatusCode::NOT_FOUND, "페이지를 찾을 수 없습니다.")
    }
    pub fn conflict() -> Self {
        Self(
            StatusCode::CONFLICT,
            "저장된 버전이 바뀌었습니다. 현재 입력은 유지됩니다. 새 버전과 비교해 주세요.",
        )
    }
}
impl From<&'static str> for Fault {
    fn from(s: &'static str) -> Self {
        Self(StatusCode::UNPROCESSABLE_ENTITY, s)
    }
}
impl From<deadpool_postgres::PoolError> for Fault {
    fn from(_: deadpool_postgres::PoolError) -> Self {
        Self(
            StatusCode::SERVICE_UNAVAILABLE,
            "데이터베이스 연결을 확인해 주세요.",
        )
    }
}
impl From<tokio_postgres::Error> for Fault {
    fn from(e: tokio_postgres::Error) -> Self {
        if let Some(c) = e.code() {
            match c.code() {
                "P2011" => return Self(StatusCode::CONFLICT, "stock_code_conflict"),
                "P2012" => return Self(StatusCode::CONFLICT, "theme_key_conflict"),
                "P2013" => return Self(StatusCode::CONFLICT, "theme_alias_collision"),
                "55P03" | "40P01" | "40001" => {
                    return Self(
                        StatusCode::SERVICE_UNAVAILABLE,
                        "잠시 후 같은 작업 번호로 다시 요청해 주세요.",
                    );
                }
                _ => {}
            }
            if *c == tokio_postgres::error::SqlState::UNIQUE_VIOLATION {
                return Self(
                    StatusCode::CONFLICT,
                    "이미 사용 중인 주소 또는 중복된 요청입니다.",
                );
            }
            eprintln!("DB error code {}", c.code());
        } else {
            eprintln!(
                "DB operation failed: {:?}",
                e.to_string().split(':').next().unwrap_or("unknown")
            );
        }
        Self(
            StatusCode::INTERNAL_SERVER_ERROR,
            "저장소 요청을 처리하지 못했습니다.",
        )
    }
}
impl From<std::io::Error> for Fault {
    fn from(e: std::io::Error) -> Self {
        eprintln!("io: {:?}", e.kind());
        Self(
            StatusCode::INTERNAL_SERVER_ERROR,
            "미디어 저장 공간을 확인해 주세요.",
        )
    }
}
impl From<serde_json::Error> for Fault {
    fn from(_: serde_json::Error) -> Self {
        Self::from("저장된 문서 형식을 확인해 주세요.")
    }
}
impl IntoResponse for Fault {
    fn into_response(self) -> Response {
        (self.0, Json(json!({"error":self.1}))).into_response()
    }
}

fn local_request(req: &Request<Body>) -> bool {
    let headers = req.headers();
    let read = |k: &str| headers.get(k).and_then(|v| v.to_str().ok()).unwrap_or("");
    let host = read("host");
    if !matches!(
        host,
        "127.0.0.1:4280" | "127.0.0.1:4281" | "localhost:4280" | "localhost:4281"
    ) {
        return false;
    }
    if matches!(read("sec-fetch-site"), "cross-site" | "same-site") {
        return false;
    }
    let ability = abilities::path(req.uri().path());
    if ability || req.uri().path().starts_with("/wp-json/wp/v2/") {
        return (req.method() == Method::POST || ability && req.method() == Method::GET)
            && [
                "origin",
                "referer",
                "cookie",
                "sec-fetch-site",
                "x-econ-editor",
                "x-econ-reader",
                "x-econ-actor",
            ]
            .iter()
            .all(|name| !headers.contains_key(*name));
    }
    if headers.contains_key("authorization") {
        return false;
    }
    if matches!(*req.method(), Method::GET | Method::HEAD) {
        return true;
    }
    read("origin") == format!("http://{host}")
        && (read("x-econ-editor") == "1"
            || (read("x-econ-reader") == "1"
                && matches!(
                    req.uri().path(),
                    "/api/reader/comments" | "/api/reader/contact"
                )))
}
async fn guard(State(site): State<Site>, req: Request, next: Next) -> Response {
    let started = std::time::Instant::now();
    let group = operations::group(req.uri().path());
    let mut res = if local_request(&req) {
        staff::route(&site, req, next)
            .await
            .unwrap_or_else(IntoResponse::into_response)
    } else {
        (StatusCode::FORBIDDEN, "접근이 제한된 개발 환경입니다.").into_response()
    };
    let id = site.monitor.record(group, res.status(), started);
    if let Ok(value) = HeaderValue::from_str(&id) {
        res.headers_mut().insert("x-request-id", value);
    }
    if res.status() == StatusCode::SERVICE_UNAVAILABLE {
        res.headers_mut()
            .insert("retry-after", HeaderValue::from_static("30"));
    }
    for (name, value) in [
        ("x-robots-tag", "noindex, nofollow, noarchive"),
        ("cache-control", "private, no-store"),
        ("x-content-type-options", "nosniff"),
        ("referrer-policy", "no-referrer"),
        ("x-frame-options", "SAMEORIGIN"),
        (
            "content-security-policy",
            "default-src 'none'; style-src 'self' 'unsafe-inline'; script-src 'self'; img-src 'self' blob: data:; media-src 'self'; font-src 'self' data:; connect-src 'self'; frame-src 'self'; frame-ancestors 'self'; base-uri 'none'; form-action 'self'; object-src 'none'",
        ),
    ] {
        res.headers_mut()
            .insert(name, HeaderValue::from_static(value));
    }
    if res
        .headers()
        .get("content-type")
        .is_some_and(|h| h == "image/svg+xml")
    {
        res.headers_mut().insert("content-security-policy",HeaderValue::from_static("sandbox; default-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'none'"));
        res.headers_mut()
            .insert("x-frame-options", HeaderValue::from_static("DENY"));
    }
    res
}
async fn health(State(s): State<Site>) -> Result<&'static str> {
    s.pool
        .get()
        .await?
        .simple_query("SELECT 1 FROM articles LIMIT 0")
        .await?;
    Ok("ok")
}
async fn editor() -> Html<&'static str> {
    Html(include_str!("editor.html"))
}
async fn comments_feed() -> impl IntoResponse {
    (
        StatusCode::MOVED_PERMANENTLY,
        [("location", "/comments/feed/")],
    )
}
async fn contact_script() -> impl IntoResponse {
    (
        [(
            axum::http::header::CONTENT_TYPE,
            "text/javascript; charset=utf-8",
        )],
        include_str!("contact.js"),
    )
}
async fn reader_script() -> impl IntoResponse {
    (
        [(
            axum::http::header::CONTENT_TYPE,
            "text/javascript; charset=utf-8",
        )],
        concat!(include_str!("reader.js"), "\n", include_str!("replies.js")),
    )
}
fn new_site(pool: Pool, channels: Option<Arc<Channels>>) -> Site {
    Site {
        pool,
        projected_reader: false,
        channels,
        cache: Arc::default(),
        monitor: Arc::default(),
        redirects: Arc::default(),
        images: Arc::new(tokio::sync::Semaphore::new(1)),
        sessions: Arc::default(),
    }
}
pub fn app(pool: Pool) -> Router {
    let site = new_site(pool, None);
    Router::new()
        .route(
            "/api/session",
            get(session::profile).delete(session::logout),
        )
        .route(
            "/api/session/start",
            post(session::start).layer(DefaultBodyLimit::max(1024)),
        )
        .route(
            "/api/session/finish",
            post(session::finish).layer(DefaultBodyLimit::max(65536)),
        )
        .route("/health", get(health))
        .route("/ads.txt", get(channels::sellers))
        .route("/ads", get(channels::sellers))
        .route(
            "/robots.txt",
            get(|| async { "User-agent: *\nDisallow: /\n" }),
        )
        .route("/desk", get(editor))
        .route("/desk/{*rest}", get(editor))
        .route(
            "/api/contact-test",
            post(info::check_contact).layer(DefaultBodyLimit::max(32 * 1024)),
        )
        .route("/static/contact.js", get(contact_script))
        .route(
            "/api/reader/comments",
            get(discussion::window)
                .merge(post(discussion::submit).layer(DefaultBodyLimit::max(4096))),
        )
        .route("/comments/feed", get(comments_feed))
        .route("/comments/{id}", get(discussion::jump))
        .route(
            "/api/reader/contact",
            post(inquiries::receive).layer(DefaultBodyLimit::max(32 * 1024)),
        )
        .route("/api/inquiries", get(inquiries::list))
        .route(
            "/api/inquiries/export",
            post(inquiries::export).layer(DefaultBodyLimit::max(1024)),
        )
        .route(
            "/api/inquiries/{id}",
            get(inquiries::detail)
                .merge(post(inquiries::change).layer(DefaultBodyLimit::max(1024))),
        )
        .route(
            "/wp-json/wp/v2/tags",
            post(automation::tags).layer(DefaultBodyLimit::max(4096)),
        )
        .route(
            "/wp-json/wp/v2/posts",
            post(automation::create).layer(DefaultBodyLimit::max(2 * 1024 * 1024)),
        )
        .route(
            "/wp-json/wp/v2/media",
            post(automation::upload).layer(DefaultBodyLimit::max(media::MAX_FILE + 65536)),
        )
        .route(
            "/wp-json/wp/v2/posts/{id}",
            post(automation::complete).layer(DefaultBodyLimit::max(2 * 1024 * 1024)),
        )
        .route("/api/automation", get(automation_review::list))
        .route(
            "/api/automation/{id}",
            get(automation_review::detail)
                .merge(post(automation_review::resolve).layer(DefaultBodyLimit::max(1024))),
        )
        .route(
            "/api/operations",
            get(operations::report)
                .merge(post(operations::control).layer(DefaultBodyLimit::max(512))),
        )
        .route(
            "/api/redirects",
            get(redirects::report)
                .merge(post(redirects::manage).layer(DefaultBodyLimit::max(4096))),
        )
        .route("/api/delivery", get(delivery::list))
        .route(
            "/api/delivery/{id}",
            post(delivery::retry).layer(DefaultBodyLimit::max(1024)),
        )
        .route("/api/distribution", get(distribution::list))
        .route(
            "/api/distribution/{id}",
            get(distribution::detail)
                .merge(post(distribution::change).layer(DefaultBodyLimit::max(4096))),
        )
        .route("/api/review", get(review::queue))
        .route(
            "/api/review/{id}",
            post(review::record).layer(DefaultBodyLimit::max(8192)),
        )
        .route("/api/comments", get(discussion::queue))
        .route(
            "/api/comments/{id}",
            post(discussion::moderate).layer(DefaultBodyLimit::max(4096)),
        )
        .route("/api/search-preview", post(search::preview))
        .route("/api/articles", get(db::index).post(db::save))
        .route("/api/articles/settle", post(db::settle))
        .route("/api/articles/{id}", get(db::one))
        .route("/api/articles/{id}/versions", get(db::versions))
        .route("/api/articles/{id}/versions/{rev}", get(db::prior))
        .route(
            "/api/media",
            get(files::index).merge(
                post(files::upload).layer(DefaultBodyLimit::max(media::MAX_FILE + 64 * 1024)),
            ),
        )
        .route("/api/media/{id}", put(files::edit).get(files::one))
        .route("/wp-content/uploads/{*key}", get(download::get))
        .route("/static/reader.js", get(reader_script))
        .nest_service("/static", ServeDir::new("/app/assets"))
        .fallback_service(get(pages::view).with_state(site.clone()))
        .with_state(site.clone())
        .layer(tower_http::compression::CompressionLayer::new().gzip(true))
        .layer(middleware::from_fn_with_state(site, guard))
}
