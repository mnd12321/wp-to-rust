//! Serve real anonymous requests in memory against the throwaway Compose DB.
//! The test binary is never installed as a running web service.
use axum::{
    Router,
    body::{Body, to_bytes},
    http::{Request, StatusCode, header},
};
use econmingle::{db, reader_router};
use serde_json::{Value, json};
use sha2::{Digest, Sha256};
use tower::ServiceExt;
use uuid::Uuid;

const ORIGIN: &str = "https://econmingle.com";
const COMMENT: &str = "/api/reader/comments";
const CONTACT: &str = "/api/reader/contact";

async fn submit(app: &Router, path: &str, fields: &Value, variation: &str, status: u16) -> Value {
    let mut request = Request::post(path)
        .header(
            header::HOST,
            if variation == "www" {
                "www.econmingle.com"
            } else {
                "econmingle.com"
            },
        )
        .header(
            header::CONTENT_TYPE,
            if variation == "type" {
                "text/plain"
            } else {
                "application/json"
            },
        )
        .header(
            "sec-fetch-site",
            if variation == "site" {
                "cross-site"
            } else {
                "same-origin"
            },
        );
    if variation != "origin" {
        request = request.header(
            header::ORIGIN,
            if variation == "foreign" {
                "https://other.invalid"
            } else {
                ORIGIN
            },
        );
    }
    if variation != "reader" {
        request = request.header("x-econ-reader", "1");
    }
    match variation {
        "editor" => request = request.header("x-econ-editor", "1"),
        "double" => request = request.header(header::ORIGIN, ORIGIN),
        "duplicate-marker" => request = request.header("x-econ-reader", "1"),
        "account" => request = request.header(header::AUTHORIZATION, "Bearer example"),
        _ => {}
    }
    let response = app
        .clone()
        .oneshot(request.body(Body::from(fields.to_string())).unwrap())
        .await
        .unwrap();
    assert_eq!(
        response.status(),
        StatusCode::from_u16(status).unwrap(),
        "{path} {variation}"
    );
    let headers = response.headers();
    assert!(
        headers[header::CACHE_CONTROL]
            .to_str()
            .unwrap()
            .contains("no-store")
    );
    assert!(
        headers["x-robots-tag"]
            .to_str()
            .unwrap()
            .contains("noindex")
    );
    assert!(!headers.contains_key(header::LOCATION) && !headers.contains_key(header::SET_COOKIE));
    assert!(!headers.contains_key(header::ACCESS_CONTROL_ALLOW_ORIGIN));
    let bytes = to_bytes(response.into_body(), 4096).await.unwrap();
    if status == 202 {
        serde_json::from_slice(&bytes).unwrap()
    } else {
        Value::Null
    }
}

#[tokio::test]
#[ignore = "tests/dev/check.sh runs this inside the disposable site container"]
async fn visitor_submissions() {
    assert_eq!(
        std::env::var("ECON_INTEGRATION_TEST").as_deref(),
        Ok("disposable")
    );
    let pool = db::pool();
    let db = pool.get().await.unwrap();
    assert!(
        db.query_one(
            "SELECT current_database()='econdev' AND current_setting('listen_addresses')=''
      AND EXISTS(SELECT FROM channel_config WHERE profile->>'publisher'='demo-site')
      AND NOT EXISTS(SELECT FROM staff_control WHERE origin IS NOT NULL)
      AND NOT EXISTS(SELECT FROM staff_accounts)
      AND (SELECT count(*) FROM published) BETWEEN 1 AND 2000",
            &[]
        )
        .await
        .unwrap()
        .get::<_, bool>(0)
    );
    let app = reader_router(pool).await.unwrap();
    let consent: String = db
        .query_one(
            "SELECT contents->>'consent' FROM info_pages WHERE path='/contact/'",
            &[],
        )
        .await
        .unwrap()
        .get(0);
    let article: i64 = db
        .query_one(
            "SELECT p.id FROM published p LEFT JOIN discussion_settings d ON d.article_id=p.id
        WHERE coalesce(d.accepting,true) ORDER BY p.id LIMIT 1",
            &[],
        )
        .await
        .unwrap()
        .get(0);
    let inquiry_key = Uuid::new_v4().to_string();
    let comment_key = Uuid::new_v4().to_string();
    let contact = json!({"form":3,"request":inquiry_key,"name":"독자 예시","email":format!("visitor-{inquiry_key}@example.test"),
         "message":"정정 신청 시험","consent":true,"policy":format!("{:x}",Sha256::digest(consent)),"website":""});
    let comment = json!({"article":article,"request":comment_key,"parent":0,"content":"공개 경로 댓글 시험","website":""});
    for (path, payload) in [(COMMENT, &comment), (CONTACT, &contact)] {
        for variant in [
            "origin",
            "foreign",
            "site",
            "type",
            "reader",
            "double",
            "duplicate-marker",
            "editor",
            "www",
        ] {
            submit(&app, path, payload, variant, 403).await;
        }
        submit(&app, path, payload, "account", 404).await;
        submit(&app, &format!("{path}?test=1"), payload, "query", 403).await;
        let mut large = payload.clone();
        large["website"] = Value::String("a".repeat(if path == COMMENT { 4097 } else { 32769 }));
        submit(&app, path, &large, "", 413).await;
    }
    assert!(
        db.query_one(
            "SELECT NOT EXISTS(SELECT FROM reader_comments WHERE receipt=$1::text::uuid)
        AND NOT EXISTS(SELECT FROM inquiries WHERE receipt=$2::text::uuid)",
            &[&comment_key, &inquiry_key]
        )
        .await
        .unwrap()
        .get::<_, bool>(0)
    );
    submit(&app, "/api/articles", &comment, "", 404).await;
    let mut expired = contact.clone();
    expired["policy"] = json!("0".repeat(64));
    submit(&app, CONTACT, &expired, "", 409).await;
    for _ in 0..2 {
        assert_eq!(
            submit(&app, CONTACT, &contact, "", 202).await,
            json!({"accepted":true,"sent":false,"rehearsal":true})
        );
        assert_eq!(
            submit(&app, COMMENT, &comment, "", 202).await,
            json!({"accepted":true})
        );
    }
    let mut changed = comment.clone();
    changed["content"] = json!("수정된 댓글");
    submit(&app, COMMENT, &changed, "", 409).await;
    let mut updated = contact.clone();
    updated["message"] = json!("다른 내용");
    submit(&app, CONTACT, &updated, "", 409).await;
    assert!(db.query_one("SELECT (SELECT count(*) FROM reader_comments WHERE receipt=$1::text::uuid AND status='pending')=1
        AND NOT EXISTS(SELECT FROM reader_comments c JOIN visible_comments v USING(id) WHERE c.receipt=$1::text::uuid)
        AND (SELECT count(*) FROM inquiries WHERE receipt=$2::text::uuid AND state='pending' AND rehearsal)=1",
        &[&comment_key,&inquiry_key]).await.unwrap().get::<_,bool>(0));
}
