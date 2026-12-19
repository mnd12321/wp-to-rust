//! All mutations use the newsroom transaction and its revision, asset,
//! publication, path, history and delivery checks.
use super::{Access, BAD, Value, header, json};
use crate::{Fault, Result, automation, db, domain::Document, draft_blocks, render, staff, store};
use axum::http::HeaderMap;
use deadpool_postgres::Transaction;
use serde::Deserialize;
use uuid::Uuid;

#[derive(Deserialize, Default)]
#[serde(deny_unknown_fields, default)]
struct Meta {
    rank_math_title: Option<String>,
    rank_math_description: Option<String>,
    rank_math_focus_keyword: Option<String>,
}
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Patch {
    id: Option<i64>,
    title: Option<String>,
    content: Option<String>,
    excerpt: Option<String>,
    status: Option<String>,
    categories: Option<Vec<i64>>,
    tags: Option<Vec<String>>,
    meta: Option<Meta>,
}
fn identity(args: &mut Value, h: Option<&HeaderMap>, update: bool) -> Result<(String, i32)> {
    let fields = args.as_object_mut().ok_or(BAD)?;
    let (job, base) = if let Some(h) = h {
        if !update && h.contains_key("x-econ-base") {
            return Err(BAD);
        }
        let job = header(h, "x-econ-job").ok_or(BAD)?.to_string();
        (
            job,
            if update {
                header(h, "x-econ-base")
                    .ok_or(BAD)?
                    .parse::<i32>()
                    .map_err(|_| BAD)?
            } else {
                0
            },
        )
    } else {
        let job = fields
            .remove("request_id")
            .and_then(|v| v.as_str().map(str::to_string))
            .ok_or(BAD)?;
        let base = if update {
            fields
                .remove("version")
                .and_then(|v| v.as_i64())
                .and_then(|x| x.try_into().ok())
                .ok_or(BAD)?
        } else {
            0
        };
        (job, base)
    };
    let key = Uuid::parse_str(&job)
        .ok()
        .filter(|v| !v.is_nil())
        .ok_or(BAD)?;
    if update && base < 1 {
        return Err(BAD);
    }
    Ok((key.to_string(), base))
}
pub(super) async fn apply(
    tx: &Transaction<'_>,
    a: &Access,
    name: &str,
    mut args: Value,
    h: Option<&HeaderMap>,
) -> Result<Value> {
    let update = name == "update-post";
    let (request, base) = identity(&mut args, h, update)?;
    if args["meta"]
        .as_object()
        .is_some_and(|obj| obj.is_empty() || obj.values().any(Value::is_null))
    {
        return Err(BAD);
    }
    let hash = store::digest(&serde_json::to_vec(&(name, base, &args))?);
    let mut stock_meta = None;
    if let Some(meta) = args.get_mut("meta") {
        stock_meta = super::stocks::extract(a, meta)?;
    }
    let patch: Patch = serde_json::from_value(args).map_err(|_| BAD)?;
    if patch.id.is_some() != update
        || patch.id.is_some_and(|k| k <= 0)
        || !update
            && (patch.title.as_ref().is_none_or(|x| x.trim().is_empty()) || patch.content.is_none())
        || update
            && patch.title.is_none()
            && patch.content.is_none()
            && patch.status.is_none()
            && patch.categories.is_none()
            && patch.tags.is_none()
            && patch.excerpt.is_none()
            && patch.meta.is_none()
    {
        return Err(BAD);
    }
    let status = patch.status.as_deref().unwrap_or("draft");
    let action = match status {
        "publish" if a.publish => "publish",
        "publish" => return Err(staff::denied()),
        "draft" => "save",
        _ => return Err(BAD),
    };
    tx.execute(
        "SELECT pg_advisory_xact_lock(hashtextextended($1,409))",
        &[&request],
    )
    .await?;
    if let Some(prior) = tx
        .query_opt(
            "SELECT issuer::text,account::text,epoch,input_hash,article_id,result
           FROM ability_receipts WHERE request=$1::text::uuid",
            &[&request],
        )
        .await?
    {
        if prior.get::<_, &str>(0) != a.issuer
            || Some(prior.get::<_, &str>(1)) != a.actor.account.as_deref()
            || prior.get::<_, i64>(2) != a.actor.epoch
            || prior.get::<_, &str>(3) != hash
        {
            return Err(Fault::conflict());
        }
        a.actor.article(tx, prior.get(4)).await?;
        return Ok(prior.get(5));
    }
    let mut doc = if let Some(id) = patch.id {
        a.actor.article(tx, id).await?;
        // Lock just the article. A joined revision can be invisible in the
        // statement snapshot after waiting for a concurrent editor.
        let row = tx
            .query_opt(
                "SELECT head,planned IS NOT NULL FROM articles
            WHERE id=$1 AND NOT in_trash FOR UPDATE",
                &[&id],
            )
            .await?
            .ok_or_else(Fault::not_found)?;
        a.actor.article(tx, id).await?;
        if row.get::<_, i32>(0) != base || row.get::<_, bool>(1) {
            return Err(Fault::conflict());
        }
        let row=tx.query_opt("SELECT doc FROM versions WHERE article_id=$1 AND rev=$2
            AND NOT EXISTS(SELECT FROM automation_jobs WHERE article_id=$1 AND state IN ('waiting','proposal'))",
           &[&id,&base]).await?.ok_or_else(Fault::conflict)?;
        serde_json::from_value(row.get(0))?
    } else {
        Document {
            author: a.actor.byline.clone(),
            ..Document::default()
        }
    };
    if let Some(content) = patch.content {
        if doc.blocks.iter().any(|b| {
            b.source_key.is_some()
                || b.asset.is_some()
                || !matches!(b.kind.as_str(), "paragraph" | "heading" | "quote" | "list")
        }) {
            return Err(Fault::conflict());
        }
        doc.blocks = draft_blocks::blocks(&content, &Default::default()).map_err(|_| BAD)?;
    }
    if let Some(title) = patch.title {
        doc.title = title
    }
    if let Some(description) = patch.excerpt {
        doc.excerpt = description
    }
    if let Some(categories) = patch.categories {
        doc.categories = automation::terms(tx, &categories, "category").await?;
        doc.category = doc.categories.first().ok_or(BAD)?.clone();
    }
    if let Some(tags) = patch.tags {
        doc.tags = tags
    }
    if let Some(meta) = patch.meta {
        if let Some(v) = meta.rank_math_title {
            doc.seo_title = v
        }
        if let Some(v) = meta.rank_math_description {
            doc.seo_description = v
        }
        if let Some(v) = meta.rank_math_focus_keyword {
            doc.focus = v
        }
    }
    let cmd = db::Command {
        request: Uuid::new_v4().to_string(),
        base,
        id: patch.id,
        doc,
        action: action.into(),
        when: String::new(),
    };
    let row = db::save_tx(tx, &a.actor, cmd).await?;
    let id = row["id"].as_i64().ok_or(BAD)?;
    if let Some(meta) = stock_meta {
        super::stocks::save(tx, id, base + 1, meta).await?
    }
    let result = json!({"id":id,"version":row["version"],"live_version":row["liveVersion"],"status":status,
        "title":row["doc"]["title"],"link":row["livePath"].as_str().map(|p|format!("{}{}",render::ORIGIN,p)).unwrap_or_default()});
    tx.execute(
        "INSERT INTO ability_receipts(request,issuer,account,epoch,input_hash,article_id,result)
       VALUES($1::text::uuid,$2::text::uuid,$3::text::uuid,$4,$5,$6,$7)",
        &[
            &request,
            &a.issuer,
            &a.actor.account,
            &a.actor.epoch,
            &hash,
            &id,
            &result,
        ],
    )
    .await?;
    Ok(result)
}
