pub use crate::store::enroll_legacy;
use crate::{
    Fault, Result, Site,
    domain::{Document, schedule_time},
    staff::{self, Actor},
    store,
};
use axum::{
    Extension, Json,
    extract::{Path, Query, State},
    http::StatusCode,
};
use deadpool_postgres::{Manager, Pool, Transaction};
use jiff::Timestamp;
use serde::{Deserialize, Serialize};
use serde_json::Value;
use sha2::{Digest, Sha256};
use tokio_postgres::{Config, NoTls};

pub fn pool() -> Pool {
    let mut config = Config::new();
    config
        .host_path("/var/run/postgresql")
        .user("newsroom")
        .dbname("econdev");
    Pool::builder(Manager::new(config, NoTls))
        .max_size(10)
        .build()
        .unwrap()
}
const ONE: &str = r#"SELECT jsonb_build_object('id',id,'version',version,'liveVersion',live,'scheduledVersion',planned,
 'autoDraft',EXISTS(SELECT FROM automation_jobs WHERE article_id=editor_rows.id),
 'scheduledAt',due,'mediaHold',(SELECT retry_at IS NOT NULL AND NOT permission_hold FROM articles a WHERE a.id=editor_rows.id),'permissionHold',(SELECT permission_hold FROM articles a WHERE a.id=editor_rows.id),'livePath',CASE WHEN live IS NOT NULL THEN live_path END,
 'status',status,'modified',changed_at,'publishedAt',published_at,'doc',doc)
 FROM editor_rows WHERE id=$1 AND staff_article(id,$2,$3)"#;
#[derive(Deserialize, Default)]
#[serde(default)]
pub struct Filters {
    pub q: String,
    pub status: String,
    pub page: i64,
    pub category: String,
    pub month: String,
    pub author: String,
}
pub(crate) async fn index(
    State(site): State<Site>,
    Extension(actor): Extension<Actor>,
    Query(filters): Query<Filters>,
) -> Result<Json<Value>> {
    let db = site.pool.get().await?;
    if filters.q.chars().count() > 300
        || filters.author.chars().count() > 80
        || filters.month.len() > 7
        || filters.status.len() > 16
        || filters.category.len() > 32
    {
        return Err("검색 조건을 확인해 주세요.".into());
    }
    // Counts and bylines cover the same authorized set even on an empty page.
    // Group counts once. Inlining scope also lets the recent-items index stop
    // at the page boundary and the unique ownership join limit personal desks.
    let result=db.query_one(r#"
    WITH scope AS NOT MATERIALIZED (
        SELECT d.*,
                (CASE WHEN $1::text IN ('','all') THEN status!='trash' ELSE status=$1 END)
                AND ($2::text='' OR searchable LIKE lower($2))
                AND ($3::text='' OR category=$3)
                AND ($4::text='' OR to_char(changed_at AT TIME ZONE 'Asia/Seoul','YYYY-MM')=$4)
                AND ($5::text='' OR author=$5) AS matches
         FROM desk_items d LEFT JOIN article_owners o
           ON o.article_id=d.id AND o.account=$7::text::uuid
         WHERE $7::text IS NULL OR (o.article_id IS NOT NULL AND staff_article(d.id,$7,$8))
    ), stats AS MATERIALIZED (
        SELECT status,author,count(*) AS n, count(*) FILTER(WHERE matches) AS total
          FROM scope GROUP BY status,author
    ), shown AS (
        SELECT d.*,m.thumb,a.permission_hold
          FROM (SELECT * FROM scope WHERE matches
                 AND $6::bigint < (SELECT sum(total) FROM stats)
               ORDER BY changed_at DESC,id DESC LIMIT 24 OFFSET $6) d
          JOIN articles a ON a.id=d.id
          LEFT JOIN media m ON m.id=d.featured
    ) SELECT jsonb_build_object('total',(SELECT coalesce(sum(total),0) FROM stats),
      'counts',(SELECT coalesce(jsonb_object_agg(status,n),'{}') FROM
                  (SELECT status,sum(n) n FROM stats GROUP BY status) z),
      'authors',(SELECT coalesce(jsonb_agg(author ORDER BY author),'[]') FROM
                (SELECT author FROM stats WHERE author!='' GROUP BY author) names),
      'items',coalesce((SELECT jsonb_agg(jsonb_build_object('id',id,'title',title,'status',status,
         'version',version,'liveVersion',live,'livePath',live_path,'modified',changed_at,
         'category',category,'author',author,'scheduledAt',due,'automation',(SELECT state FROM automation_jobs WHERE article_id=shown.id),'thumbnail',thumb,'mediaHold',media_hold AND NOT permission_hold,'permissionHold',permission_hold)
         ORDER BY changed_at DESC,id DESC) FROM shown),'[]'))"#,
    &[&filters.status,&crate::pages::contains_text(filters.q.trim()),&filters.category,&filters.month,
       &filters.author,&((filters.page.clamp(1,100000)-1)*24),&actor.scope(),&actor.publish()]).await?;
    Ok(Json(result.get(0)))
}
fn desk_document(mut value: Value) -> Value {
    if let Some(blocks) = value
        .pointer_mut("/doc/blocks")
        .and_then(Value::as_array_mut)
    {
        for block in blocks {
            if let Some(raw) = block["html"].as_str()
                && crate::domain::has_editor_link(raw)
            {
                let html = if block["kind"] == "legacy" {
                    crate::domain::clean_preserved(raw)
                } else {
                    crate::domain::clean_html(raw)
                };
                block["html"] = Value::String(html);
            }
        }
    }
    value
}
pub(crate) async fn one(
    State(s): State<Site>,
    Extension(actor): Extension<Actor>,
    Path(id): Path<i64>,
) -> Result<Json<Value>> {
    let row = s
        .pool
        .get()
        .await?
        .query_opt(ONE, &[&id, &actor.scope(), &actor.publish()])
        .await?
        .ok_or_else(Fault::not_found)?;
    Ok(Json(desk_document(row.get(0))))
}
pub(crate) async fn versions(
    State(s): State<Site>,
    Extension(actor): Extension<Actor>,
    Path(id): Path<i64>,
) -> Result<Json<Value>> {
    let rows=s.pool.get().await?.query("SELECT jsonb_build_object('version',rev,'at',saved_at,'action',action,'title',doc->>'title') FROM versions WHERE article_id=$1 AND staff_article(article_id,$2,$3) ORDER BY rev DESC LIMIT 100",&[&id,&actor.scope(),&actor.publish()]).await?;
    if rows.is_empty() && actor.scope().is_some() {
        return Err(Fault::not_found());
    }
    Ok(Json(Value::Array(rows.iter().map(|r| r.get(0)).collect())))
}
pub(crate) async fn prior(
    State(s): State<Site>,
    Extension(actor): Extension<Actor>,
    Path((id, rev)): Path<(i64, i32)>,
) -> Result<Json<Value>> {
    let row=s.pool.get().await?.query_opt("SELECT jsonb_build_object('version',rev,'doc',doc,'at',saved_at) FROM versions WHERE article_id=$1 AND rev=$2 AND staff_article(article_id,$3,$4)",&[&id,&rev,&actor.scope(),&actor.publish()]).await?.ok_or_else(Fault::not_found)?;
    Ok(Json(desk_document(row.get(0))))
}
#[derive(Serialize, Deserialize, Debug)]
#[serde(deny_unknown_fields)]
pub struct Command {
    pub request: String,
    pub id: Option<i64>,
    pub base: i32,
    pub doc: Document,
    pub action: String,
    #[serde(default)]
    pub when: String,
}
fn duplicate_path() -> Fault {
    Fault(
        StatusCode::CONFLICT,
        "다른 글에 이미 사용된 주소입니다. 고유주소를 바꿔 주세요.",
    )
}
async fn claim(tx: &Transaction<'_>, id: i64, path: &str, active: bool) -> Result<()> {
    if crate::redirects::reserved(path) {
        return Err(duplicate_path());
    }
    let count=tx.execute("INSERT INTO paths(path,article_id,active) VALUES($1,$2,$3)
    ON CONFLICT(path) DO UPDATE SET active=paths.active OR excluded.active WHERE paths.article_id=excluded.article_id",
  &[&path,&id,&active]).await?;
    if count != 1 {
        return Err(duplicate_path());
    }
    Ok(())
}
async fn event(tx: &Transaction<'_>, id: i64, rev: i32, action: &str) -> Result<()> {
    tx.execute(
        "INSERT INTO events(article_id,rev,action) VALUES($1,$2,$3) ON CONFLICT DO NOTHING",
        &[&id, &rev, &action],
    )
    .await?;
    Ok(())
}
async fn apply_live(tx: &Transaction<'_>, id: i64, rev: i32, path: &str) -> Result<()> {
    let mut targets = crate::delivery::Targets::default();
    targets.article(tx, id, true).await?;
    targets.maps(tx).await?;
    claim(tx, id, path, true).await?;
    tx.execute("UPDATE articles SET live=$2,live_path=$3,planned=NULL,due=NULL,retry_at=NULL,permission_hold=false,published_at=coalesce(published_at,now()),changed_at=now() WHERE id=$1",&[&id,&rev,&path]).await?;
    targets.article(tx, id, true).await?;
    targets.maps(tx).await?;
    targets.store(tx, "published", id, rev).await?;
    event(tx, id, rev, "published").await
}
pub(crate) async fn check_refs(tx: &Transaction<'_>, id: i64, doc: &Document) -> Result<()> {
    let media = doc.media_ids();
    if !media.is_empty() {
        let count: i64 = tx
            .query_one("SELECT count(*) FROM media WHERE id=ANY($1)", &[&media])
            .await?
            .get(0);
        if count != media.len() as i64 {
            return Err("업로드를 마친 이미지만 사용할 수 있습니다.".into());
        }
    }
    let variants: Vec<_> = doc
        .blocks
        .iter()
        .filter_map(|b| b.variant.as_ref())
        .collect();
    if !variants.is_empty() {
        let rows = tx
            .query(
                "SELECT path,media_id FROM resolved_variants WHERE path=ANY($1)",
                &[&variants],
            )
            .await?;
        for b in &doc.blocks {
            if let Some(ref path) = b.variant
                && !rows
                    .iter()
                    .any(|r| r.get::<_, &str>(0) == path && Some(r.get::<_, i64>(1)) == b.asset)
            {
                return Err("저장된 이미지 크기와 맞지 않는 주소입니다.".into());
            }
        }
    }
    let keys: Vec<_> = doc
        .blocks
        .iter()
        .filter_map(|b| b.source_key.as_ref())
        .collect();
    if !keys.is_empty() {
        let sources = tx
            .query(
                "SELECT token,projection FROM wp_blocks WHERE article_id=$1 AND token=ANY($2)",
                &[&id, &keys],
            )
            .await?;
        for b in &doc.blocks {
            if let Some(ref key) = b.source_key {
                let src = sources
                    .iter()
                    .find(|r| r.get::<_, String>(0) == *key)
                    .ok_or("기존 블록이 이 글에 속하지 않습니다.")?;
                let projection: crate::domain::Block = serde_json::from_value(src.get(1))?;
                if (projection.kind == "legacy" || b.kind == "legacy") && *b != projection {
                    return Err("보존 블록은 직접 수정할 수 없습니다.".into());
                }
            }
        }
    }
    Ok(())
}
pub(crate) async fn save(
    State(site): State<Site>,
    Extension(actor): Extension<Actor>,
    Json(cmd): Json<Command>,
) -> Result<Json<Value>> {
    let mut db = site.pool.get().await?;
    let tx = db.transaction().await?;
    let result = save_tx(&tx, &actor, cmd).await?;
    tx.commit().await?;
    Ok(Json(result))
}
// A new article has no row to lock yet. Both delivery and recovery must
// serialize on the same request UUID before checking the durable receipt.
struct Receipt {
    request: String,
    hash: String,
    prior: Option<Value>,
}
impl Receipt {
    async fn record(&self, tx: &Transaction<'_>, actor: &Actor, reply: &Value) -> Result<()> {
        tx.execute(
            "INSERT INTO requests(id,input_hash,result,staff_id,staff_epoch)
             VALUES($1::text::uuid,$2,$3,$4::text::uuid,$5)",
            &[
                &self.request,
                &self.hash,
                reply,
                &actor.account,
                &actor.epoch,
            ],
        )
        .await?;
        Ok(())
    }
}
async fn lock_request(tx: &Transaction<'_>, actor: &Actor, cmd: &mut Command) -> Result<Receipt> {
    actor.command(&cmd.action)?;
    let action = cmd.action.as_str();
    if !matches!(
        action,
        "publish" | "schedule" | "save" | "cancel" | "unpublish" | "trash" | "restore"
    ) {
        return Err("지원하지 않는 작업입니다.".into());
    }

    if actor.scope().is_some() {
        if !cmd.doc.author.trim().is_empty() && cmd.doc.author.trim() != actor.byline {
            return Err(staff::denied());
        }
        cmd.doc.author = actor.byline.clone();
    }
    let request = uuid::Uuid::parse_str(&cmd.request)
        .map_err(|_| "요청 ID가 필요합니다.")?
        .to_string();
    let hash = format!("{:x}", Sha256::digest(serde_json::to_vec(cmd)?));
    actor.current(tx).await?;
    actor.images(tx, &cmd.doc.media_ids()).await?;
    tx.execute(
        "SELECT pg_advisory_xact_lock(hashtextextended($1,0))",
        &[&request],
    )
    .await?;
    let prior = if let Some(old) = tx
        .query_opt(
            "SELECT input_hash,result,staff_id::text,coalesce(staff_epoch,0)
             FROM requests WHERE id=$1::text::uuid",
            &[&request],
        )
        .await?
    {
        if old.get::<_, Option<String>>(2) != actor.account
            || old.get::<_, i64>(3) != actor.epoch
            || old.get::<_, String>(0) != hash
        {
            return Err(Fault::conflict());
        }
        let prior: Value = old.get(1);
        if let Some(id) = prior["id"].as_i64() {
            actor.article(tx, id).await?;
        }
        Some(prior)
    } else {
        None
    };
    Ok(Receipt {
        request,
        hash,
        prior,
    })
}

// Resolve an unknown response without ever executing the saved command.
// An absent record is fenced in the same transaction. A late delivery can
// then neither create a second draft nor publish a withdrawn article.
pub(crate) async fn settle(
    State(site): State<Site>,
    Extension(actor): Extension<Actor>,
    Json(mut cmd): Json<Command>,
) -> Result<Json<Value>> {
    let mut db = site.pool.get().await?;
    let tx = db.transaction().await?;
    let receipt = lock_request(&tx, &actor, &mut cmd).await?;
    let reply = match &receipt.prior {
        Some(prior) if prior["state"] == "cancelled" => prior.clone(),
        Some(prior) => {
            let id = prior["id"].as_i64().ok_or_else(Fault::conflict)?;
            let latest: Value = tx
                .query_opt(ONE, &[&id, &actor.scope(), &actor.publish()])
                .await?
                .ok_or_else(Fault::not_found)?
                .get(0);
            serde_json::json!({"state":"stored","article":desk_document(latest),"savedVersion":prior["version"]})
        }
        None => {
            if let Some(id) = cmd.id {
                actor.article(&tx, id).await?;
            }
            let fence =
                serde_json::json!({"state":"cancelled","retry":uuid::Uuid::new_v4().to_string()});
            receipt.record(&tx, &actor, &fence).await?;
            fence
        }
    };
    tx.commit().await?;
    Ok(Json(reply))
}
pub(crate) async fn save_tx(
    tx: &Transaction<'_>,
    actor: &Actor,
    mut cmd: Command,
) -> Result<Value> {
    let receipt = lock_request(tx, actor, &mut cmd).await?;
    if let Some(prior) = receipt.prior {
        if prior["id"].as_i64().is_none() {
            return Err(Fault::conflict());
        }
        return Ok(desk_document(prior));
    }
    let action = cmd.action.as_str();
    let release = matches!(action, "publish" | "schedule");
    let (id, base, trashed, planned, live) = match cmd.id {
        Some(id) => {
            let row=tx.query_opt("SELECT head,in_trash,planned IS NOT NULL,live IS NOT NULL FROM articles WHERE id=$1 FOR UPDATE",&[&id]).await?.ok_or_else(Fault::not_found)?;
            actor.article(tx, id).await?;
            (id, row.get::<_, i32>(0), row.get(1), row.get(2), row.get(3))
        }
        None => {
            if !matches!(action, "save" | "publish" | "schedule") {
                return Err("새 글을 먼저 저장해 주세요.".into());
            }
            let id: i64 = tx
                .query_one("INSERT INTO articles DEFAULT VALUES RETURNING id", &[])
                .await?
                .get(0);
            if actor.account.is_some() {
                tx.execute(
                    "INSERT INTO article_owners(article_id,account) VALUES($1,$2::text::uuid)",
                    &[&id, &actor.account],
                )
                .await?;
            }
            (id, 0, false, false, false)
        }
    };
    if cmd.base != base
        || trashed != (action == "restore")
        || (action == "cancel" && !planned)
        || (action == "unpublish" && !live)
    {
        return Err(Fault::conflict());
    }
    if cmd.doc.slug.trim().is_empty() {
        cmd.doc.slug = format!("story-{id}");
    }
    cmd.doc.prepare(release)?;
    check_refs(tx, id, &cmd.doc).await?;
    if release {
        // The article lock serializes this decision with completion and editorial review.
        if tx.query_opt("SELECT 1 FROM automation_jobs WHERE article_id=$1 AND state IN ('waiting','proposal')",&[&id]).await?.is_some(){
            return Err(Fault(StatusCode::CONFLICT,"자동 초안에서 사진 작업을 먼저 확인해 주세요."));
        }
        store::ready(tx, &cmd.doc).await?;
    }
    let rev = base + 1;
    let payload = serde_json::to_value(&cmd.doc)?;
    tx.execute(
        "INSERT INTO versions(article_id,rev,doc,action) VALUES($1,$2,$3,$4)",
        &[&id, &rev, &payload, &action],
    )
    .await?;
    if actor.account.is_some() {
        tx.execute("INSERT INTO version_actors(article_id,rev,account,epoch) VALUES($1,$2,$3::text::uuid,$4)",&[&id,&rev,&actor.account,&actor.epoch]).await?;
        actor.log(tx, action, id).await?;
    }
    tx.execute(
        "UPDATE articles SET head=$2,changed_at=now() WHERE id=$1",
        &[&id, &rev],
    )
    .await?;
    if action != "save" {
        tx.execute(
            "DELETE FROM paths WHERE article_id=$1 AND active=false",
            &[&id],
        )
        .await?;
    }
    match action {
        "publish" => apply_live(tx, id, rev, &cmd.doc.path()).await?,
        "schedule" => {
            let due = schedule_time(&cmd.when, Timestamp::now())?;
            claim(tx, id, &cmd.doc.path(), false).await?;
            tx.execute(
                "UPDATE articles SET planned=$2,due=$3,retry_at=NULL,permission_hold=false WHERE id=$1",
                &[&id, &rev, &due],
            )
            .await?;
        }
        "unpublish" | "trash" | "restore" => {
            if live {
                let mut targets = crate::delivery::Targets::default();
                targets.article(tx, id, true).await?;
                targets.maps(tx).await?;
                targets.store(tx, "withdrawn", id, rev).await?;
            }
            tx.execute("UPDATE articles SET live=NULL,planned=NULL,due=NULL,retry_at=NULL,permission_hold=false,in_trash=$2 WHERE id=$1",&[&id,&(action=="trash")]).await?;
        }
        "cancel" => {
            tx.execute(
                "UPDATE articles SET planned=NULL,due=NULL,retry_at=NULL,permission_hold=false WHERE id=$1",
                &[&id],
            )
            .await?;
        }
        _ => {}
    }
    event(tx, id, rev, action).await?;
    let reply: Value = tx
        .query_one(ONE, &[&id, &actor.scope(), &actor.publish()])
        .await?
        .get(0);
    receipt.record(tx, actor, &reply).await?;
    Ok(desk_document(reply))
}
pub async fn publish_due(pool: &Pool) -> Result<bool> {
    let mut db = pool.get().await?;
    let tx = db.transaction().await?;
    let Some(row)=tx.query_opt("SELECT a.id,a.planned,v.doc FROM articles a JOIN versions v ON (v.article_id,v.rev)=(a.id,a.planned)
 WHERE NOT a.permission_hold AND a.due<=clock_timestamp() AND (a.retry_at IS NULL OR a.retry_at<=clock_timestamp()) AND NOT a.in_trash ORDER BY a.due,a.id LIMIT 1 FOR UPDATE OF a SKIP LOCKED",&[]).await? else {return Ok(false)};
    let (id, rev) = (row.get::<_, i64>(0), row.get::<_, i32>(1));
    if !staff::reservation(&tx, id, rev).await? {
        tx.execute(
            "UPDATE articles SET permission_hold=true,retry_at=NULL WHERE id=$1 AND planned=$2",
            &[&id, &rev],
        )
        .await?;
        tx.execute(
            "INSERT INTO staff_audit(action,object_id) VALUES('schedule_held',$1)",
            &[&id],
        )
        .await?;
        tx.commit().await?;
        return Ok(true);
    }
    let mut doc: Document = serde_json::from_value(row.get(2))?;
    doc.prepare(true)?;
    check_refs(&tx, id, &doc).await?;
    if let Err(err) = store::ready(&tx, &doc).await {
        if err.0 != StatusCode::SERVICE_UNAVAILABLE {
            return Err(err);
        }
        tx.execute("UPDATE articles SET retry_at=clock_timestamp()+interval '30 seconds' WHERE id=$1 AND planned=$2",&[&id,&rev]).await?;
        tx.commit().await?;
        return Ok(true);
    }
    apply_live(&tx, id, rev, &doc.path()).await?;
    tx.commit().await?;
    Ok(true)
}
