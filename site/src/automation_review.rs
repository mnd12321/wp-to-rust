//! Automation results are suggestions whenever a person touched the draft.
//! The only editorial merge adds pictures. It never replaces the editor's text.
use crate::{
    Fault, Result, Site, automation,
    domain::{Block, Document},
    staff::{self, Actor},
};
use axum::{
    Extension, Json,
    extract::{Path, Query, State},
};
use serde::Deserialize;
use serde_json::{Value, json};
use std::collections::HashSet;

#[derive(Default, Deserialize)]
#[serde(default, deny_unknown_fields)]
pub(crate) struct Filter {
    state: String,
    page: i64,
}
fn edit(actor: &Actor) -> Result<()> {
    if !actor.moderation() {
        return Err(staff::denied());
    }
    Ok(())
}
pub(crate) async fn list(
    State(s): State<Site>,
    Extension(actor): Extension<Actor>,
    Query(filter): Query<Filter>,
) -> Result<Json<Value>> {
    edit(&actor)?;
    let state = if filter.state.is_empty() {
        "open"
    } else {
        &filter.state
    };
    if !matches!(state, "open" | "done" | "all" | "waiting" | "proposal") {
        return Err(Fault::not_found());
    }
    let page = filter.page.clamp(1, 100000);
    let db = s.pool.get().await?;
    let row=db.query_one(r#"WITH q AS (
        SELECT j.article_id AS id,j.state,j.expected,j.changed_at FROM automation_jobs j JOIN articles a ON a.id=j.article_id
        WHERE NOT a.in_trash
    ), visible AS (SELECT * FROM q WHERE $1='all' OR state=$1
       OR ($1='open' AND state IN ('waiting','proposal'))
       OR ($1='done' AND state NOT IN ('waiting','proposal'))),
    shown AS (SELECT * FROM visible ORDER BY changed_at DESC,id DESC LIMIT 20 OFFSET $2)
    SELECT jsonb_build_object('total',(SELECT count(*) FROM visible),
     'waiting',(SELECT count(*) FROM q WHERE state='waiting'),
     'proposal',(SELECT count(*) FROM q WHERE state='proposal'),
     'done',(SELECT count(*) FROM q WHERE state NOT IN ('waiting','proposal')),
     'items',coalesce((SELECT jsonb_agg(jsonb_build_object('id',s.id,'state',s.state,'expected',s.expected,
       'version',d.version,'status',d.status,'changed',s.changed_at,'title',d.doc->>'title','author',d.doc->>'author',
       'uploaded',(SELECT count(*) FROM automation_photos p WHERE p.article_id=s.id))
       ORDER BY s.changed_at DESC,s.id DESC)
       FROM shown s JOIN editor_rows d USING(id)),'[]'::jsonb))"#,&[&state,&((page-1)*20)]).await?;
    Ok(Json(row.get(0)))
}
pub(crate) async fn detail(
    State(s): State<Site>,
    Extension(actor): Extension<Actor>,
    Path(id): Path<i64>,
) -> Result<Json<Value>> {
    edit(&actor)?;
    let db = s.pool.get().await?;
    let row=db.query_opt(r#"SELECT jsonb_build_object('id',d.id,'version',d.version,'status',d.status,'title',d.doc->>'title','author',d.doc->>'author','featured',d.doc->'featured',
      'state',j.state,'expected',j.expected,'serial',j.serial,'changed',j.changed_at,
      'uploaded',(SELECT count(*) FROM automation_photos WHERE article_id=d.id),
      'photos',COALESCE((SELECT jsonb_agg(jsonb_build_object('id',p.media_id,'position',p.position,'thumb',m.thumb,
       'alt',p.receipt->>'alt_text','caption',p.receipt#>>'{caption,raw}') ORDER BY p.position) FROM automation_photos p JOIN media m ON m.id=p.media_id
       WHERE p.article_id=d.id),'[]'),
      'proposal',CASE WHEN r.proposed THEN r.doc ELSE NULL END,
      'history',(SELECT jsonb_agg(jsonb_build_object('action',h.action,'at',h.recorded_at,'version',h.revision)
         ORDER BY h.serial DESC) FROM automation_history h WHERE h.article_id=j.article_id))
      FROM automation_jobs j JOIN editor_rows d ON j.article_id=d.id LEFT JOIN automation_results r USING(article_id)
      WHERE d.id=$1 AND d.status<>'trash'"#,&[&id]).await?.ok_or_else(Fault::not_found)?;
    Ok(Json(row.get(0)))
}
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub(crate) struct Resolution {
    action: String,
    base: i32,
    serial: i32,
}
pub(crate) async fn resolve(
    State(s): State<Site>,
    Extension(actor): Extension<Actor>,
    Path(id): Path<i64>,
    Json(input): Json<Resolution>,
) -> Result<Json<Value>> {
    edit(&actor)?;
    let mut db = s.pool.get().await?;
    let tx = db.transaction().await?;
    actor.current(&tx).await?;
    let row = tx
        .query_opt(
            "SELECT head FROM articles WHERE id=$1 AND NOT in_trash FOR UPDATE",
            &[&id],
        )
        .await?
        .ok_or_else(Fault::not_found)?;
    let head: i32 = row.get(0);
    let task = tx
        .query_opt(
            "SELECT serial,state FROM automation_jobs WHERE article_id=$1 FOR UPDATE",
            &[&id],
        )
        .await?
        .ok_or_else(Fault::not_found)?;
    if head != input.base || task.get::<_, i32>(0) != input.serial {
        return Err(Fault::conflict());
    }
    let state: &str = task.get(1);
    let (next, rev) = match (state, input.action.as_str()) {
        ("waiting", "manual") => ("manual", head),
        ("proposal", "keep") => ("kept", head),
        ("proposal", "append") => {
            let row = tx
                .query_one(
                    "SELECT r.doc,v.doc FROM automation_results r JOIN versions v USING(article_id)
               WHERE r.article_id=$1 AND v.rev=$2 AND r.proposed",
                    &[&id, &head],
                )
                .await?;
            let suggestion: Document = serde_json::from_value(row.get(0))?;
            let mut doc: Document = serde_json::from_value(row.get(1))?;
            let mut seen: HashSet<_> = doc.blocks.iter().filter_map(|b| b.asset).collect();
            let pics: Vec<Block> = suggestion
                .blocks
                .into_iter()
                .filter(|b| b.kind == "image" && b.asset.is_some_and(|id| seen.insert(id)))
                .collect();
            let missing = doc.featured.is_none() && suggestion.featured.is_some();
            if !missing && pics.is_empty() {
                return Err("새로 추가할 사진이 없습니다. 현재 원고를 유지해 주세요.".into());
            }
            doc.blocks.extend(pics);
            doc.featured = doc.featured.or(suggestion.featured);
            doc.prepare(false)?;
            automation::version(&tx, id, head + 1, &doc, "merge_photos").await?;
            if actor.account.is_some() {
                tx.execute("INSERT INTO version_actors(article_id,rev,account,epoch) VALUES($1,$2,$3::text::uuid,$4)",&[&id,&(head+1),&actor.account,&actor.epoch]).await?;
            }
            ("merged", head + 1)
        }
        _ => return Err(Fault::conflict()),
    };
    tx.execute(
        "UPDATE automation_jobs SET serial=serial+1,state=$2,changed_at=now() WHERE article_id=$1",
        &[&id, &next],
    )
    .await?;
    automation::record(&tx, id, rev, &input.action, actor.account.as_deref()).await?;
    actor
        .log(&tx, &format!("automation_{}", input.action), id)
        .await?;
    tx.commit().await?;
    Ok(Json(json!({"id":id,"version":rev,"state":next})))
}
