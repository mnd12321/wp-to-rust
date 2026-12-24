//! Memory-only submission smoke test. No web server or editor credentials.
use axum::{
    Router,
    body::{Body, to_bytes},
    http::{Request, StatusCode, header},
};
use deadpool_postgres::{Manager, Pool};
use serde_json::{Value, json};
use sha2::{Digest, Sha256};
use tokio_postgres::{Config, NoTls};
use tower::ServiceExt;
use uuid::Uuid;

const COMMENT: &str = "/api/reader/comments";
const CONTACT: &str = "/api/reader/contact";
const ORIGIN: &str = "https://econmingle.com";

async fn send(app: &Router, path: &str, message: &Value, variation: &str) -> (u16, Vec<u8>) {
    let mut req = Request::builder()
        .method(if variation == "read" { "GET" } else { "POST" })
        .uri(path)
        .header(
            header::HOST,
            if variation == "www" {
                "www.econmingle.com"
            } else {
                "econmingle.com"
            },
        )
        .header(header::CONTENT_TYPE, "application/json")
        .header(
            "sec-fetch-site",
            if variation == "foreign" {
                "cross-site"
            } else {
                "same-origin"
            },
        );
    if variation != "missing" {
        req = req.header(header::ORIGIN, ORIGIN);
    }
    if variation != "marker" {
        req = req.header("x-econ-reader", "1");
    }
    if variation == "duplicate" {
        req = req.header(header::ORIGIN, ORIGIN);
    }
    if variation == "auth" {
        req = req.header(header::AUTHORIZATION, "Bearer demo");
    }
    if variation == "editor" {
        req = req.header("x-econ-editor", "1");
    }
    let response = app
        .clone()
        .oneshot(req.body(Body::from(message.to_string())).unwrap())
        .await
        .unwrap();
    let headers = response.headers();
    assert!(
        headers
            .get("cache-control")
            .unwrap()
            .to_str()
            .unwrap()
            .contains("no-store")
    );
    assert!(
        headers
            .get("x-robots-tag")
            .unwrap()
            .to_str()
            .unwrap()
            .contains("noindex")
    );
    assert!(!headers.contains_key(header::SET_COOKIE) && !headers.contains_key(header::LOCATION));
    assert!(!headers.contains_key(header::ACCESS_CONTROL_ALLOW_ORIGIN));
    let status = response.status().as_u16();
    let b = to_bytes(response.into_body(), 2048).await.unwrap();
    assert!(!String::from_utf8_lossy(&b).contains("hold-example"));
    assert!(!String::from_utf8_lossy(&b).contains("example.test"));
    (status, b.to_vec())
}

#[tokio::test(worker_threads = 2, flavor = "multi_thread")]
#[ignore = "tests/archive/intake_scope.py opens a new synthetic peer database"]
async fn isolated_submissions() {
    assert_eq!(
        std::env::var("ECON_INTEGRATION_TEST").as_deref(),
        Ok("disposable")
    );
    let mut cfg = Config::new();
    cfg.host_path("/var/run/postgresql")
        .user("econ_intake")
        .dbname("econdev");
    let pool = Pool::builder(Manager::new(cfg, NoTls))
        .max_size(4)
        .build()
        .unwrap();
    let app = econmingle::intake_router(pool.clone()).await.unwrap();
    let mut row = json!({"article":1,"parent":0,"request":Uuid::new_v4().to_string(),"content":"확인용 hold-example"});
    let example = format!("{}@example.test", Uuid::new_v4().simple());
    let mut form = json!({"form":3,"name":"문의","email":example,"message":"hold-example 메모",
 "consent":true,"website":"","request":Uuid::new_v4().to_string(),"policy":format!("{:x}",Sha256::digest(b"Synthetic"))});
    for (route, v) in [(CONTACT, &form), (COMMENT, &row)] {
        for mode in [
            "missing",
            "marker",
            "duplicate",
            "auth",
            "foreign",
            "editor",
            "read",
            "www",
        ] {
            assert!(
                matches!(send(&app, route, v, mode).await.0, 403..=405),
                "{mode}"
            );
        }
        assert_eq!(send(&app, &format!("{route}?a=1"), v, "").await.0, 403);
        assert_eq!(send(&app, &format!("{route}/"), v, "").await.0, 404);
    }
    let hidden = send(
        &app,
        COMMENT,
        &json!({"article":2,"parent":0,"request":Uuid::new_v4().to_string(),"content":"제목"}),
        "",
    )
    .await;
    assert_eq!(hidden.0, 404);
    for article in [3, 4, 90000] {
        let mut other = row.clone();
        other["article"] = json!(article);
        assert_eq!(send(&app, COMMENT, &other, "").await, hidden);
    }
    for (k, v) in [
        ("parent", json!(2)),
        ("website", json!("bot")),
        ("content", json!("가".repeat(101))),
        ("content", json!(example)),
        ("status", json!("approved")),
        ("request", json!("bogus")),
    ] {
        let mut bad = row.clone();
        bad[k] = v;
        assert_eq!(
            send(&app, COMMENT, &bad, "").await.0,
            422,
            "comment field {k}"
        );
    }
    for (k, v) in [
        ("email", json!("incomplete")),
        ("consent", json!(false)),
        ("website", json!("x".repeat(513))),
        ("message", json!(example)),
        ("form", json!(1)),
        ("extra", json!("hold-example")),
        ("delivery", json!("queued")),
        ("state", json!("pending")),
        ("receipt", json!("bogus")),
    ] {
        let mut bad = form.clone();
        bad[k] = v;
        assert_eq!(
            send(&app, CONTACT, &bad, "").await.0,
            422,
            "contact field {k}"
        );
    }
    for (route, size) in [(CONTACT, 32768), (COMMENT, 4096)] {
        assert_eq!(
            send(&app, route, &json!({"message":"x".repeat(size)}), "")
                .await
                .0,
            413
        );
    }
    let mut changed = form.clone();
    changed["policy"] = json!("0".repeat(64));
    assert_eq!(send(&app, CONTACT, &changed, "").await.0, 409);
    for (path, data) in [(COMMENT, &row), (CONTACT, &form)] {
        let first = send(&app, path, data, "").await;
        assert_eq!(first.0, StatusCode::ACCEPTED.as_u16());
        let response: Value = serde_json::from_slice(&first.1).unwrap();
        if path == CONTACT {
            assert_eq!(
                response,
                json!({"accepted": true, "sent":false, "rehearsal":true})
            );
        } else {
            assert_eq!(response, json!({"accepted":true}));
        }
        assert_eq!(send(&app, path, data, "").await, first);
    }
    row["content"] = json!("다른 댓글");
    form["message"] = json!("바뀐 문의");
    assert_eq!(send(&app, COMMENT, &row, "").await.0, 409);
    assert_eq!(send(&app, CONTACT, &form, "").await.0, 409);
    let mut pending = tokio::task::JoinSet::new();
    for _ in 0..50 {
        form["request"] = json!(Uuid::new_v4().to_string());
        let submit = form.clone();
        let gate = app.clone();
        pending.spawn(async move { send(&gate, CONTACT, &submit, "").await.0 });
    }
    let mut accepted = 0;
    while let Some(job) = pending.join_next().await {
        match job.unwrap() {
            202 => accepted += 1,
            429 => (),
            status => panic!("unexpected status {status}"),
        }
    }
    assert_eq!(accepted, 4);
    let mut retries = tokio::task::JoinSet::new();
    row["request"] = json!(Uuid::new_v4().to_string());
    row["parent"] = json!(1);
    row["content"] = json!("한 번만 저장");
    for _ in 0..12 {
        let submit = row.clone();
        let gate = app.clone();
        retries.spawn(async move { send(&gate, COMMENT, &submit, "").await.0 });
    }
    while let Some(job) = retries.join_next().await {
        assert_eq!(job.unwrap(), 202);
    }
    pool.close();
    assert_eq!(send(&app, COMMENT, &row, "").await.0, 503);
}
