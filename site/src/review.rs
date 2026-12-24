//! Editorial review of published imports. No publication or external dispatch.
use crate::{Fault, Result, Site, domain::Document, staff::Actor};
use axum::{
    Extension, Json,
    extract::{Path, Query, State},
};
use serde::Deserialize;
use serde_json::{Value, json};
use std::sync::LazyLock;
use tokio_postgres::Row;

// Changing a renderer invalidates checks even if the imported document did not change.
// Unrelated articles, draft saves and new reader comments do not.
static FORMAT: LazyLock<String> = LazyLock::new(|| {
    crate::store::digest(
        concat!(
            include_str!("render.rs"),
            include_str!("domain.rs"),
            include_str!("edition.rs"),
            include_str!("search.rs"),
            include_str!("pages.rs"),
            include_str!("video.rs"),
            include_str!("figures.rs"),
            include_str!("captions.rs"),
            include_str!("../migrations/039_captions.sql"),
            include_str!("news.css"),
            include_str!("amp.html")
        )
        .as_bytes(),
    )
});

const ROWS: &str = r#"SELECT c.id,c.live,c.head,c.title,c.author,c.path,c.doc,c.ready AND NOT EXISTS(
    SELECT FROM wp_review_issues i WHERE i.article_id=c.id AND i.reason<>'id-conflict' AND
    CASE WHEN i.reason IN ('video','embed') THEN NOT EXISTS(SELECT FROM wp_videos v WHERE (v.article_id,v.token)=(i.article_id,i.token))
    ELSE NOT EXISTS(SELECT FROM wp_figure_blocks f WHERE (f.article_id,f.token)=(i.article_id,i.token)) END) AS ready,c.issues,c.search_review,
 c.content_review,c.inputs,coalesce(x.serial,0) AS serial,x.evidence AS prior,
 coalesce(x.checked,false) AS checked,x.choices,x.at,
 coalesce((SELECT jsonb_object_agg(f.ordinal,f.parts) FROM wp_figure_blocks f WHERE f.article_id=c.id),'{}') AS figures
 FROM review_candidates c LEFT JOIN LATERAL (
 SELECT serial,evidence,checked,choices,at FROM review_actions WHERE article_id=c.id
 ORDER BY serial DESC LIMIT 1
 ) x ON true WHERE ($1::bigint IS NULL OR c.id=$1)
 ORDER BY c.published_at DESC NULLS LAST,c.id DESC"#;

fn signature(row: &Row) -> (String, bool) {
    let inputs: &str = row.get("inputs");
    let figures: Value = row.get("figures");
    let proof = crate::store::digest(format!("{}\n{inputs}\n{figures}", *FORMAT).as_bytes());
    let checked = row.get::<_, bool>("ready")
        && row.get::<_, bool>("checked")
        && row.get::<_, Option<&str>>("prior") == Some(proof.as_str());
    (proof, checked)
}

#[derive(Default, Deserialize)]
#[serde(default, deny_unknown_fields)]
pub struct Filter {
    page: i64,
    kind: String,
    status: String,
    q: String,
}

pub async fn queue(
    State(s): State<Site>,
    Extension(actor): Extension<Actor>,
    Query(f): Query<Filter>,
) -> Result<Json<Value>> {
    if !actor.moderation() {
        return Err(crate::staff::denied());
    }
    if !matches!(f.status.as_str(), "" | "pending" | "checked")
        || !matches!(f.kind.as_str(), "" | "content" | "search")
        || f.q.chars().count() > 150
    {
        return Err("검수 조건을 확인해 주세요.".into());
    }
    let mut db = s.pool.get().await?;
    let tx = db.transaction().await?;
    actor.current(&tx).await?;
    let rows = tx.query(ROWS, &[&None::<i64>]).await?;
    tx.commit().await?;
    let (mut total, mut pending, mut done) = (0_i64, 0_i64, 0_i64);
    let mut items = vec![];
    let offset = (f.page.clamp(1, 100000) - 1) * 24;
    let text = f.q.trim().to_lowercase();
    for row in rows {
        let search: bool = row.get("search_review");
        let content: bool = row.get("content_review");
        let id: i64 = row.get("id");
        let title: &str = row.get("title");
        let author: &str = row.get("author");
        if (!content && f.kind == "content")
            || (!search && f.kind == "search")
            || (!text.is_empty()
                && !format!("{id} {title} {author}")
                    .to_lowercase()
                    .contains(&text))
        {
            continue;
        }
        let (evidence, checked) = signature(&row);
        if checked {
            done += 1
        } else {
            pending += 1
        }
        if checked != (f.status == "checked") {
            continue;
        }
        total += 1;
        if total <= offset || total > offset + 24 {
            continue;
        }
        let description = if let Some(doc) = row.get::<_, Option<Value>>("doc") {
            let mut d: Document = serde_json::from_value(doc)?;
            d.prepare(false)?;
            Some(crate::search::description(&d))
        } else {
            None
        };
        let prior = row.get::<_, Option<&str>>("prior");
        let figures: Value = row.get("figures");
        let mut photos = json!({});
        if let Some(entries) = figures.as_object() {
            for (number, group) in entries {
                let metadata: Vec<_> = group
                    .as_array()
                    .ok_or_else(Fault::conflict)?
                    .iter()
                    .filter(|p| p["type"] == "photo")
                    .map(|p| {
                        json!({"width":p["width"],"height":p["height"],"observed":p["observed"],
                        "recovered":p["key"]!=p["target"]})
                    })
                    .collect();
                if !metadata.is_empty() {
                    photos[number] = metadata.into()
                }
            }
        }
        items.push(json!({"id":id,"title":title,"author":author,"path":row.get::<_,Option<&str>>("path"),
            "live":row.get::<_,Option<i32>>("live"),"head":row.get::<_,i32>("head"),"checked":checked,
            "ready":row.get::<_,bool>("ready"),"search":search,"content":content,"description":description,
            "issues":row.get::<_,Value>("issues"),"photos":photos,"serial":row.get::<_,i32>("serial"),"evidence":evidence,
            "stale":prior.is_some_and(|previous|previous!=evidence),
            "choices":if checked {row.get::<_,Vec<String>>("choices")}else{vec![]},
            "lastActionAt":row.get::<_,Option<jiff::Timestamp>>("at")
        }));
    }
    Ok(Json(
        json!({"total":total,"pending":pending,"checked":done,"items":items,"rehearsal":true}),
    ))
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Decision {
    live: i32,
    evidence: String,
    serial: i32,
    action: String,
    choices: Vec<String>,
}

pub async fn record(
    State(s): State<Site>,
    Extension(actor): Extension<Actor>,
    Path(id): Path<i64>,
    Json(decision): Json<Decision>,
) -> Result<Json<Value>> {
    if !actor.moderation() {
        return Err(crate::staff::denied());
    }
    let check = match decision.action.as_str() {
        "verify" => true,
        "reopen" => false,
        _ => return Err("검수 상태를 확인해 주세요.".into()),
    };
    let mut db = s.pool.get().await?;
    let tx = db.transaction().await?;
    actor.current(&tx).await?;
    tx.query_opt("SELECT id FROM articles WHERE id=$1 FOR UPDATE", &[&id])
        .await?
        .ok_or_else(Fault::not_found)?;
    // Serialize saves, switches of the live revision and photo metadata edits.
    tx.query("SELECT id FROM media WHERE id=ANY(coalesce((SELECT sitemap_assets(doc) FROM published WHERE id=$1),'{}'::bigint[])) ORDER BY id FOR SHARE",&[&id]).await?;
    let row = tx
        .query_opt(ROWS, &[&id])
        .await?
        .ok_or_else(Fault::not_found)?;
    let (evidence, checked) = signature(&row);
    if !row.get::<_, bool>("ready")
        || row.get::<_, Option<i32>>("live") != Some(decision.live)
        || decision.serial != row.get::<_, i32>("serial")
        || decision.evidence != evidence
        || check == checked
    {
        return Err(Fault::conflict());
    }
    let issues: Value = row.get("issues");
    let issues = issues.as_array().ok_or_else(Fault::conflict)?;
    if decision.choices.len() != if check { issues.len() } else { 0 }
        || decision
            .choices
            .iter()
            .zip(issues)
            .any(|(value, issue)| match value.as_str() {
                "keep" => issue["retained"] != true,
                "replace" | "remove" => issue["retained"] != false,
                _ => true,
            })
    {
        return Err("검수 항목과 현재 발행판을 다시 확인해 주세요.".into());
    }
    let serial = decision.serial.checked_add(1).ok_or_else(Fault::conflict)?;
    tx.execute(
        "INSERT INTO review_actions(article_id,live,serial,evidence,checked,choices,account)
        VALUES($1,$2,$3,$4,$5,$6,$7::text::uuid)",
        &[
            &id,
            &decision.live,
            &serial,
            &evidence,
            &check,
            &decision.choices,
            &actor.account,
        ],
    )
    .await?;
    actor
        .log(
            &tx,
            if check {
                "review_checked"
            } else {
                "review_reopened"
            },
            id,
        )
        .await?;
    tx.commit().await?;
    Ok(Json(
        json!({"checked":check,"serial":serial,"rehearsal":true}),
    ))
}
