//! The four write operations used by the draft and image flows. No public
//! listener, WordPress login fallback, outbound endpoint or publishing rights.
use crate::{
    Fault, Result, Site,
    domain::{Block, Document, MAX_CAPTION, escape, validate_text},
    files, media, staff, store,
};
use axum::{
    Extension, Json,
    body::Bytes,
    extract::{FromRequest, Multipart, Path, Query, Request, State},
    http::{HeaderMap, StatusCode},
    response::{IntoResponse, Response},
};
use deadpool_postgres::Transaction;
use percent_encoding::percent_decode_str;
use serde::{Deserialize, Serialize};
use serde_json::{Value, json};
use std::collections::{HashMap, HashSet};
use unicode_normalization::UnicodeNormalization;
use uuid::Uuid;

const BAD: Fault = Fault(
    StatusCode::BAD_REQUEST,
    "자동화 요청 형식과 작업 번호를 확인해 주세요.",
);
const NO_AUTH: Fault = Fault(StatusCode::UNAUTHORIZED, "자동화 인증이 필요합니다.");
const CHANGED: Fault = Fault(
    StatusCode::CONFLICT,
    "이 작업에 이미 다른 입력이 있거나 처리 순서가 다릅니다.",
);
const TOO_BIG: Fault = Fault(
    StatusCode::PAYLOAD_TOO_LARGE,
    "업로드할 데이터가 너무 큽니다.",
);
pub(crate) fn header<'a>(h: &'a HeaderMap, k: &str) -> Option<&'a str> {
    let mut it = h.get_all(k).iter();
    let v = it.next()?.to_str().ok()?;
    it.next().is_none().then_some(v)
}
fn number(h: &HeaderMap, key: &str, min: i32, max: i32) -> Result<i32> {
    header(h, key)
        .and_then(|v| v.parse().ok())
        .filter(|v| (min..=max).contains(v))
        .ok_or(BAD)
}
fn job(h: &HeaderMap) -> Result<String> {
    Uuid::parse_str(header(h, "x-econ-job").ok_or(BAD)?)
        .ok()
        .filter(|x| !x.is_nil())
        .map(|x| x.to_string())
        .ok_or(BAD)
}
fn decode<T: serde::de::DeserializeOwned>(h: &HeaderMap, b: &[u8]) -> Result<T> {
    let ct = header(h, "content-type")
        .ok_or(BAD)?
        .split(';')
        .next()
        .unwrap_or("");
    if !ct.trim().eq_ignore_ascii_case("application/json") {
        return Err(BAD);
    }
    serde_json::from_slice(b).map_err(|_| BAD)
}
fn fingerprint<T: Serialize>(input: &T) -> Result<String> {
    Ok(store::digest(&serde_json::to_vec(input)?))
}
#[derive(Clone, PartialEq)]
pub(crate) struct Service {
    digest: String,
    source: String,
    byline: String,
    origin: String,
    ability: String,
}
impl Service {
    fn read(digest: String, role: &str, row: Option<tokio_postgres::Row>) -> Result<Self> {
        let row = row.ok_or(NO_AUTH)?;
        if row.get::<_, &str>(1) != role {
            return Err(staff::denied());
        }
        if row.get::<_, bool>(4) {
            return Err(Fault(
                StatusCode::SERVICE_UNAVAILABLE,
                "자동화 접수를 잠시 중지했습니다.",
            ));
        }
        Ok(Self {
            digest,
            source: row.get(0),
            ability: row.get(1),
            byline: row.get(2),
            origin: row.get(3),
        })
    }
    // Validate both before body extraction and inside each mutation transaction.
    async fn current(&self, tx: &Transaction<'_>, ability: &str) -> Result<()> {
        let row = tx
            .query_opt("SELECT * FROM automation_auth($1)", &[&self.digest])
            .await?;
        if Self::read(self.digest.clone(), ability, row)? != *self {
            return Err(NO_AUTH);
        }
        tx.batch_execute("SET LOCAL lock_timeout='5s';SET LOCAL statement_timeout='15s'")
            .await?;
        Ok(())
    }
    async fn lock(&self, tx: &Transaction<'_>, key: &str) -> Result<()> {
        let name = format!("{}/{}", self.source, key);
        tx.execute(
            "SELECT pg_advisory_xact_lock(hashtextextended($1,21))",
            &[&name],
        )
        .await?;
        Ok(())
    }
}
pub(crate) async fn identify(s: &Site, req: &mut Request) -> Result<()> {
    let h = req.headers();
    let raw = header(h, "authorization")
        .and_then(|v| v.strip_prefix("Bearer "))
        .ok_or(NO_AUTH)?;
    if raw.len() != 64 || !raw.bytes().all(|c| c.is_ascii_hexdigit()) {
        return Err(NO_AUTH);
    }
    let ability = match req.uri().path().strip_prefix("/wp-json/wp/v2/") {
        Some("tags" | "posts") => "draft",
        Some("media") => "photo",
        Some(rest) if rest.starts_with("posts/") => "photo",
        _ => return Err(Fault::not_found()),
    };
    let digest = store::digest(raw.as_bytes());
    let db = s.pool.get().await?;
    let row = db
        .query_opt("SELECT * FROM automation_auth($1)", &[&digest])
        .await?;
    let actor = Service::read(digest, ability, row)?;
    if h.get("host").and_then(|v| v.to_str().ok()) != actor.origin.strip_prefix("http://") {
        return Err(staff::denied());
    }
    req.extensions_mut().insert(actor);
    Ok(())
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct TagName {
    name: String,
}
pub(crate) async fn tags(
    State(s): State<Site>,
    Extension(a): Extension<Service>,
    h: HeaderMap,
    raw: Bytes,
) -> Result<Response> {
    let tag: TagName = decode(&h, &raw)?;
    let name: String = tag.name.trim().nfc().collect();
    validate_text(&name, 80)?;
    if name.is_empty() || name.contains(['<', '>']) || name.chars().any(char::is_control) {
        return Err(BAD);
    }
    let mut db = s.pool.get().await?;
    let tx = db.transaction().await?;
    a.current(&tx, "draft").await?;
    tx.execute(
        "SELECT pg_advisory_xact_lock(hashtextextended(lower($1),22))",
        &[&name],
    )
    .await?;
    if let Some(row) = tx
        .query_opt(
            "SELECT id FROM automation_terms WHERE kind='post_tag' AND lower(name)=lower($1)",
            &[&name],
        )
        .await?
    {
        return Ok((StatusCode::BAD_REQUEST,Json(json!({"code":"term_exists","message":"이미 등록한 태그입니다.","data":{"status":400,"term_id":row.get::<_,i64>(0)}}))).into_response());
    }
    let mut slug = String::new();
    for b in name.to_lowercase().as_bytes() {
        match b {
            b'a'..=b'z' | b'0'..=b'9' | b'_' | b'-' => slug.push(*b as char),
            b' ' => slug.push('-'),
            _ => slug.push_str(&format!("%{b:02x}")),
        }
    }
    let slug = slug.trim_matches('-');
    if slug.is_empty() || slug.len() > 620 {
        return Err(BAD);
    }
    tx.execute(
        "SELECT pg_advisory_xact_lock(hashtextextended($1,23))",
        &[&slug],
    )
    .await?;
    let id:i64=tx.query_one("INSERT INTO automation_terms(kind,name,slug) VALUES('post_tag',$1,
       CASE WHEN EXISTS(SELECT FROM reader_tags WHERE slug=$2) THEN $2||'-'||substr(encode(sha256(convert_to($1,'UTF8')),'hex'),1,12) ELSE $2 END)
       RETURNING id",&[&name,&slug]).await?.get(0);
    tx.commit().await?;
    Ok((StatusCode::CREATED, Json(json!({"id":id,"name":name}))).into_response())
}

#[derive(Deserialize, Serialize, Default)]
#[serde(deny_unknown_fields, default)]
struct Meta {
    rank_math_description: String,
}
#[derive(Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
struct Draft {
    title: String,
    content: String,
    status: String,
    #[serde(default)]
    slug: String,
    #[serde(default)]
    tags: Vec<i64>,
    #[serde(default)]
    categories: Vec<i64>,
    #[serde(default)]
    meta: Meta,
}
pub(crate) async fn terms(tx: &Transaction<'_>, ids: &[i64], kind: &str) -> Result<Vec<String>> {
    if ids.len() > 100 || ids.iter().any(|i| *i <= 0) {
        return Err(BAD);
    }
    let rows = tx
        .query(
            "SELECT CASE WHEN t.kind='post_tag' THEN t.name ELSE t.slug END
        FROM unnest($1::bigint[]) WITH ORDINALITY q(id,n)
        JOIN automation_terms t ON t.id=q.id AND t.kind=$2 ORDER BY q.n",
            &[&ids, &kind],
        )
        .await?;
    if rows.len() != ids.len() {
        return Err("태그 또는 분류 번호를 대조해 주세요.".into());
    }
    Ok(rows.iter().map(|r| r.get(0)).collect())
}
pub(crate) async fn record(
    tx: &Transaction<'_>,
    id: i64,
    revision: i32,
    what: &str,
    actor: Option<&str>,
) -> Result<()> {
    tx.execute(
        "INSERT INTO automation_history(article_id,serial,revision,action,actor)
      SELECT article_id,serial,$2,$3,$4::text::uuid FROM automation_jobs WHERE article_id=$1",
        &[&id, &revision, &what, &actor],
    )
    .await?;
    Ok(())
}
pub(crate) async fn version(
    tx: &Transaction<'_>,
    id: i64,
    rev: i32,
    doc: &Document,
    action: &str,
) -> Result<()> {
    crate::db::check_refs(tx, id, doc).await?;
    tx.execute(
        "INSERT INTO versions(article_id,rev,doc,action) VALUES($1,$2,$3,$4)",
        &[&id, &rev, &serde_json::to_value(doc)?, &action],
    )
    .await?;
    tx.execute(
        "UPDATE articles SET head=$2,changed_at=now() WHERE id=$1",
        &[&id, &rev],
    )
    .await?;
    tx.execute(
        "INSERT INTO events(article_id,rev,action) VALUES ($1,$2,$3)",
        &[&id, &rev, &action],
    )
    .await?;
    Ok(())
}
pub(crate) async fn create(
    State(s): State<Site>,
    Extension(a): Extension<Service>,
    h: HeaderMap,
    raw: Bytes,
) -> Result<Response> {
    let d: Draft = decode(&h, &raw)?;
    let job = job(&h)?;
    let n = number(&h, "x-econ-photos", 0, 24)?;
    if d.status != "draft" || d.title.trim().is_empty() {
        return Err(BAD);
    }
    let hash = fingerprint(&(n, &d))?;
    let mut db = s.pool.get().await?;
    let tx = db.transaction().await?;
    a.current(&tx, "draft").await?;
    a.lock(&tx, &job).await?;
    if let Some(row)=tx.query_opt("SELECT draft_hash,receipt FROM automation_jobs WHERE source_id=$1::text::uuid AND job=$2::text::uuid",&[&a.source,&job]).await?{
        if row.get::<_,&str>(0)!=hash{return Err(CHANGED)}
        return Ok((StatusCode::CREATED,Json(row.get::<_,Value>(1))).into_response());
    }
    let categories = terms(&tx, &d.categories, "category").await?;
    let mut doc = Document {
        title: d.title,
        author: a.byline,
        category: categories
            .first()
            .cloned()
            .unwrap_or_else(|| "uncategorized".to_owned()),
        categories,
        slug: d.slug,
        tags: terms(&tx, &d.tags, "post_tag").await?,
        seo_description: d.meta.rank_math_description,
        blocks: crate::draft_blocks::blocks(&d.content, &HashMap::new())?,
        ..Default::default()
    };
    let id: i64 = tx
        .query_one("INSERT INTO articles DEFAULT VALUES RETURNING id", &[])
        .await?
        .get(0);
    if doc.slug.trim().is_empty() {
        doc.slug = format!("story-{id}")
    }
    doc.prepare(false)?;
    version(&tx, id, 1, &doc, "auto_draft").await?;
    let guid = format!("{}/?p={id}", a.origin);
    let status = if n == 0 { "ready" } else { "waiting" };
    let receipt = json!({"id":id,"status":"draft","version":1,"guid":{"raw":guid,"rendered":guid},
     "link":format!("{}{}",a.origin,doc.path()),"title":{"raw":doc.title,"rendered":escape(&doc.title)},"images":status});
    tx.execute(
        "INSERT INTO automation_jobs(article_id,source_id,job,expected,draft_hash,receipt,state)
      VALUES($1,$2::text::uuid,$3::text::uuid,$4,$5,$6,$7)",
        &[&id, &a.source, &job, &n, &hash, &receipt, &status],
    )
    .await?;
    record(&tx, id, 1, "draft", None).await?;
    tx.commit().await?;
    Ok((StatusCode::CREATED, Json(receipt)).into_response())
}

#[derive(Default, Deserialize, Serialize)]
#[serde(default, deny_unknown_fields)]
pub(crate) struct Metadata {
    title: String,
    alt_text: String,
    caption: String,
    description: String,
}
fn filename(raw: &str) -> Result<String> {
    let decoded = percent_decode_str(raw).decode_utf8().map_err(|_| BAD)?;
    let name: String = decoded.nfc().collect();
    validate_text(&name, 255)?;
    if name.starts_with('.') || name.contains(['%', '"', ':', '/', '\\']) {
        return Err("올바른 파일 이름을 사용해 주세요.".into());
    }
    Ok(name)
}
async fn binary(req: Request, s: &Site) -> Result<(String, String, Bytes)> {
    let ct = header(req.headers(), "content-type").ok_or(BAD)?;
    if ct.starts_with("multipart/form-data;") {
        let mut form = Multipart::from_request(req, s).await.map_err(|_| BAD)?;
        let field = form.next_field().await.map_err(|_| BAD)?.ok_or(BAD)?;
        if field.name() != Some("file") {
            return Err(BAD);
        }
        let name = filename(field.file_name().ok_or(BAD)?)?;
        let mime = field.content_type().ok_or(BAD)?.to_ascii_lowercase();
        let payload = field.bytes().await.map_err(|_| TOO_BIG)?;
        if form.next_field().await.map_err(|_| BAD)?.is_some() {
            return Err(BAD);
        }
        return Ok((name, mime, payload));
    }
    let mime = ct.to_ascii_lowercase();
    if !matches!(mime.as_str(), "image/jpeg" | "image/png" | "image/webp") {
        return Err("사진 형식을 확인해 주세요.".into());
    }
    let cd = header(req.headers(), "content-disposition").ok_or(BAD)?;
    let (disposition, rest) = cd.split_once(';').ok_or(BAD)?;
    if !matches!(disposition.trim(), "attachment" | "form-data") {
        return Err(BAD);
    }
    let f = rest.trim().strip_prefix("filename=").ok_or(BAD)?;
    if f.contains(';') {
        return Err(BAD);
    }
    let name = filename(
        f.strip_prefix('"')
            .and_then(|s| s.strip_suffix('"'))
            .unwrap_or(f),
    )?;
    let payload = axum::body::to_bytes(req.into_body(), media::MAX_FILE)
        .await
        .map_err(|_| TOO_BIG)?;
    Ok((name, mime, payload))
}
pub(crate) async fn upload(
    State(s): State<Site>,
    Extension(a): Extension<Service>,
    Query(meta): Query<Metadata>,
    req: Request,
) -> Result<Response> {
    let job = job(req.headers())?;
    let pos = number(req.headers(), "x-econ-position", 1, 24)?;
    for (text, max) in [
        (&meta.title, 300),
        (&meta.alt_text, 2000),
        (&meta.caption, MAX_CAPTION),
        (&meta.description, MAX_CAPTION),
    ] {
        validate_text(text, max)?;
    }
    // Refuse unassigned jobs before reserving CPU or consuming a large body.
    let db = s.pool.get().await?;
    let candidate=db.query_opt("SELECT expected FROM automation_jobs WHERE job=$1::text::uuid AND source_id=$2::text::uuid",&[&job,&a.source]).await?.ok_or_else(Fault::not_found)?;
    drop(db);
    if pos > candidate.get::<_, i32>(0) {
        return Err(CHANGED);
    }
    let permit = s.images.clone().acquire_owned().await.map_err(|_| BAD)?;
    let (name, mime, payload) =
        tokio::time::timeout(std::time::Duration::from_secs(18), binary(req, &s))
            .await
            .map_err(|_| {
                Fault(
                    StatusCode::REQUEST_TIMEOUT,
                    "사진 전송 시간이 초과되었습니다.",
                )
            })??;
    if !files::valid_filename(&name, &mime) {
        return Err("이미지 이름과 형식을 확인해 주세요.".into());
    }
    let photo = tokio::task::spawn_blocking(move || {
        let _permit = permit;
        media::transcode(&payload, &mime)
    })
    .await
    .map_err(|_| BAD)??;
    let hash = fingerprint(&(&photo.hash, &name, photo.mime, &meta))?;
    let mut db = s.pool.get().await?;
    let tx = db.transaction().await?;
    a.current(&tx, "photo").await?;
    a.lock(&tx, &job).await?;
    let row=tx.query_opt("SELECT j.article_id,j.state,j.expected,d.head,d.in_trash FROM automation_jobs j JOIN articles d ON j.article_id=d.id
        WHERE j.job=$1::text::uuid AND j.source_id=$2::text::uuid FOR UPDATE OF d",&[&job,&a.source]).await?.ok_or_else(Fault::not_found)?;
    let id: i64 = row.get(0);
    if let Some(old) = tx
        .query_opt(
            "SELECT fingerprint,receipt FROM automation_photos WHERE article_id=$1 AND position=$2",
            &[&id, &pos],
        )
        .await?
    {
        if old.get::<_, &str>(0) != hash {
            return Err(CHANGED);
        }
        return Ok((StatusCode::CREATED, Json(old.get::<_, Value>(1))).into_response());
    }
    // Decisions may have changed while waiting for the article lock.
    let state = tx
        .query_one(
            "SELECT state FROM automation_jobs WHERE article_id=$1 FOR UPDATE",
            &[&id],
        )
        .await?;
    if !matches!(state.get::<_, &str>(0), "waiting" | "manual")
        || row.get::<_, i32>(2) < pos
        || row.get::<_, bool>(4)
    {
        return Err(CHANGED);
    }
    let media_id = files::store_upload(
        &tx,
        photo,
        &name,
        files::Owner::Automation {
            source: &a.source,
            alt: &meta.alt_text,
            caption: &meta.caption,
            description: &meta.description,
        },
    )
    .await?;
    let url: String = tx
        .query_one("SELECT path FROM media WHERE id=$1", &[&media_id])
        .await?
        .get(0);
    let full = format!("{}{url}", a.origin);
    let response = json!({"id":media_id,"source_url":full,"guid":{"rendered":full},
      "alt_text":meta.alt_text,"title":{"raw":meta.title},"caption":{"raw":meta.caption},"description":{"raw":meta.description}});
    tx.execute("INSERT INTO automation_photos(article_id,position,media_id,fingerprint,receipt) VALUES($1,$2,$3,$4,$5)",
        &[&id,&pos,&media_id,&hash,&response]).await?;
    tx.execute(
        "UPDATE automation_jobs SET serial=serial+1,changed_at=now() WHERE article_id=$1",
        &[&id],
    )
    .await?;
    record(&tx, id, row.get(3), "photo", None).await?;
    tx.commit().await?;
    Ok((StatusCode::CREATED, Json(response)).into_response())
}

#[derive(Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
struct Attachment {
    content: String,
    featured_media: i64,
}
fn update_receipt(v: Value) -> Response {
    let code = if v["result"] == "proposal" {
        StatusCode::ACCEPTED
    } else {
        StatusCode::OK
    };
    (code, Json(v)).into_response()
}
pub(crate) async fn complete(
    State(s): State<Site>,
    Extension(a): Extension<Service>,
    Path(id): Path<i64>,
    h: HeaderMap,
    raw: Bytes,
) -> Result<Response> {
    let data: Attachment = decode(&h, &raw)?;
    let job = job(&h)?;
    let base = number(&h, "x-econ-base", 1, i32::MAX)?;
    if base != 1 {
        return Err(CHANGED);
    }
    let hash = fingerprint(&(base, &data))?;
    let mut db = s.pool.get().await?;
    let tx = db.transaction().await?;
    a.current(&tx, "photo").await?;
    a.lock(&tx, &job).await?;
    let row=tx.query_opt("SELECT d.head,d.in_trash,d.planned IS NOT NULL OR d.live IS NOT NULL,v.doc
        FROM automation_jobs j JOIN articles d ON j.article_id=d.id
        JOIN versions v ON v.article_id=d.id AND v.rev=1 WHERE j.job=$1::text::uuid AND j.source_id=$2::text::uuid
        AND j.article_id=$3 FOR UPDATE OF d",&[&job,&a.source,&id]).await?.ok_or_else(Fault::not_found)?;
    if let Some(result) = tx
        .query_opt(
            "SELECT fingerprint,receipt FROM automation_results WHERE article_id=$1",
            &[&id],
        )
        .await?
    {
        if result.get::<_, &str>(0) != hash {
            return Err(CHANGED);
        }
        return Ok(update_receipt(result.get(1)));
    }
    let task = tx
        .query_one(
            "SELECT expected,state FROM automation_jobs WHERE article_id=$1 FOR UPDATE",
            &[&id],
        )
        .await?;
    let media = tx
        .query(
            "SELECT m.id,m.path,p.receipt FROM automation_photos p JOIN media m ON p.media_id=m.id
        WHERE p.article_id=$1 ORDER BY position",
            &[&id],
        )
        .await?;
    if media.is_empty() || media.len() != task.get::<_, i32>(0) as usize || row.get::<_, bool>(1) {
        return Err(CHANGED);
    }
    let mut photos = HashMap::new();
    let mut ids = HashSet::new();
    for m in media {
        let pid: i64 = m.get(0);
        let path: String = m.get(1);
        let info: Value = m.get(2);
        ids.insert(pid);
        let b = Block {
            kind: "image".to_owned(),
            asset: Some(pid),
            alt: info["alt_text"].as_str().unwrap_or_default().to_owned(),
            caption: info["caption"]["raw"]
                .as_str()
                .unwrap_or_default()
                .to_owned(),
            ..Default::default()
        };
        photos.insert(format!("{}{path}", a.origin), b.clone());
        photos.insert(path, b);
    }
    if !ids.contains(&data.featured_media) {
        return Err("대표 이미지 번호를 확인해 주세요.".into());
    }
    let head: i32 = row.get(0);
    let proposal = head != base || row.get::<_, bool>(2) || task.get::<_, &str>(1) != "waiting";
    let mut doc: Document = serde_json::from_value(row.get(3))?;
    doc.blocks = crate::draft_blocks::blocks(&data.content, &photos)?;
    doc.featured = Some(data.featured_media);
    doc.prepare(false)?;
    if ids != doc.media_ids().into_iter().collect() {
        return Err("본문에 반영되지 않은 이미지가 있습니다.".into());
    }
    let (outcome, rev, action) = if proposal {
        ("proposal", head, "proposed")
    } else {
        version(&tx, id, head + 1, &doc, "auto_images").await?;
        ("ready", head + 1, "complete")
    };
    let receipt = json!({"id":id,"version":rev,"result":outcome});
    tx.execute("INSERT INTO automation_results(article_id,fingerprint,proposed,doc,receipt) VALUES($1,$2,$3,$4,$5)",
       &[&id,&hash,&proposal,&serde_json::to_value(doc)?,&receipt]).await?;
    tx.execute(
        "UPDATE automation_jobs SET serial=serial+1,changed_at=now(),state=$2 WHERE article_id=$1",
        &[&id, &outcome],
    )
    .await?;
    record(&tx, id, rev, action, None).await?;
    tx.commit().await?;
    Ok(update_receipt(receipt))
}
