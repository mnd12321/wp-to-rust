//! Submission-only rehearsal. No listener, staff session, media or background task.
//! The synthetic database role can only invoke the two fixed SQL functions.
use crate::{
    Fault, Result, discussion, inquiries,
    reader_http::{self, FormJson, decode},
};
use axum::{
    Json, Router,
    extract::{DefaultBodyLimit, State},
    http::StatusCode,
    middleware,
    routing::post,
};
use deadpool_postgres::Pool;
use serde_json::{Value, json};
use uuid::{Uuid, Variant};

type Reply = Result<(StatusCode, Json<Value>)>;

fn unavailable<T>(_: T) -> Fault {
    Fault(
        StatusCode::SERVICE_UNAVAILABLE,
        "잠시 후 같은 요청 번호로 다시 시도해 주세요.",
    )
}

fn receipt(text: &str) -> Result<String> {
    Uuid::parse_str(text)
        .ok()
        .filter(|id| id.get_version_num() == 4 && id.get_variant() == Variant::RFC4122)
        .map(|id| id.to_string())
        .ok_or_else(|| Fault::from("요청 번호를 확인해 주세요."))
}

fn reply(row: tokio_postgres::Row, contact: bool) -> Reply {
    match row.try_get::<_, i32>(0).map_err(unavailable)? {
        202 => Ok((
            StatusCode::ACCEPTED,
            Json(if contact {
                json!({"accepted":true,"sent":false,"rehearsal":true})
            } else {
                json!({"accepted":true})
            }),
        )),
        403 => Err(Fault(StatusCode::FORBIDDEN, "현재 댓글을 받지 않습니다.")),
        404 => Err(Fault::not_found()),
        409 => Err(Fault(
            StatusCode::CONFLICT,
            "이전 요청이나 동의 문구가 바뀌었습니다. 작성한 내용을 보관하고 새로고침해 주세요.",
        )),
        422 => Err("입력한 내용을 확인해 주세요.".into()),
        429 => Err(Fault(
            StatusCode::TOO_MANY_REQUESTS,
            "잠시 뒤 다시 시도해 주세요.",
        )),
        _ => Err(unavailable(())),
    }
}

async fn comment(State(pool): State<Pool>, input: FormJson<discussion::Submission>) -> Reply {
    let sub = decode(input)?;
    let id = receipt(&sub.request)?;
    let message = sub.validated_text()?;
    let db = pool.get().await.map_err(unavailable)?;
    let result = db
        .query_one(
            "SELECT intake.respond($1::text::uuid,$2,$3,$4,$5)",
            &[&id, &sub.article, &sub.parent, &message, &sub.website],
        )
        .await
        .map_err(unavailable)?;
    reply(result, false)
}

async fn contact(State(pool): State<Pool>, input: FormJson<inquiries::Submission>) -> Reply {
    let sub = decode(input)?;
    sub.validate_fields()?;
    let id = receipt(&sub.request)?;
    sub.check_rehearsal()
        .map_err(|_| Fault::from("문의 양식과 이메일 주소를 확인해 주세요."))?;
    let db = pool.get().await.map_err(unavailable)?;
    let result = db
        .query_one(
            "SELECT intake.contact($1::text::uuid,$2,$3,$4,$5,$6,$7,$8)",
            &[
                &id,
                &i32::from(sub.form),
                &sub.name.trim(),
                &sub.email,
                &sub.message.trim(),
                &sub.consent,
                &sub.policy,
                &sub.website,
            ],
        )
        .await
        .map_err(unavailable)?;
    reply(result, true)
}

pub async fn router(pool: Pool) -> Result<Router> {
    let valid = pool
        .get()
        .await
        .map_err(unavailable)?
        .query_one(include_str!("intake_access.sql"), &[])
        .await
        .map_err(unavailable)?
        .try_get::<_, bool>(0)
        .map_err(unavailable)?;
    if !valid {
        return Err(unavailable(()));
    }
    Ok(Router::new()
        .route(
            "/api/reader/comments",
            post(comment).layer(DefaultBodyLimit::max(4096)),
        )
        .route(
            "/api/reader/contact",
            post(contact).layer(DefaultBodyLimit::max(32 * 1024)),
        )
        .with_state(pool)
        .layer(middleware::from_fn(reader_http::guard)))
}
