//! Authenticated, article-scoped feed policy. Never edits a published revision.
use crate::{
    Fault, Result, Site, pages,
    staff::{Actor, denied},
};
use axum::{
    Extension, Json,
    extract::{Path, Query, State},
};
use deadpool_postgres::Transaction;
use serde::Deserialize;
use serde_json::Value;

#[derive(Deserialize, Default)]
#[serde(default, deny_unknown_fields)]
pub(crate) struct Filter {
    q: String,
    filter: String,
    page: u16,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub(crate) struct Change {
    live: i32,
    version: i32,
    mode: String,
    headline: String,
}

async fn staff(actor: &Actor, tx: &Transaction<'_>) -> Result<()> {
    if !actor.moderation() {
        return Err(denied());
    }
    actor.current(tx).await
}

pub(crate) async fn list(
    State(s): State<Site>,
    Extension(actor): Extension<Actor>,
    Query(f): Query<Filter>,
) -> Result<Json<Value>> {
    if !matches!(
        f.filter.as_str(),
        "" | "changed" | "remove" | "expire" | "title"
    ) || f.q.len() > 256
        || f.q.chars().any(char::is_control)
        || f.page > 5000
    {
        return Err("검색어나 필터를 확인해 주세요.".into());
    }
    let mut db = s.pool.get().await?;
    let tx = db.transaction().await?;
    staff(&actor, &tx).await?;
    let q = f.q.trim();
    let skip = i64::from(f.page.max(1) - 1) * 20;
    let data=tx.query_one(r#"
    WITH selected AS MATERIALIZED (
      SELECT i.id,i.live,i.published_at,i.byline,i.section,r.version,r.at,r.mode,r.headline,
        v.doc->>'title' AS title
      FROM public_index i JOIN versions v ON (v.article_id,v.rev)=(i.id,i.live)
      LEFT JOIN feed_rules r ON r.article_id=i.id
      WHERE ($1::text='' OR i.id::text=$1 OR lower(v.doc->>'title') LIKE lower($2))
        AND CASE $3::text WHEN '' THEN true
          WHEN 'changed' THEN r.mode<>'default' OR r.headline<>''
          WHEN 'title' THEN r.headline<>''
          ELSE r.mode=$3 END
    ), slice AS (
      SELECT * FROM selected ORDER BY published_at DESC,id DESC LIMIT 20 OFFSET $4
    )
    SELECT jsonb_build_object('total',(SELECT count(*) FROM selected),'items',
     coalesce(jsonb_agg(jsonb_build_object('id',id,'live',live,'title',title,'author',byline,'category',section,
       'publishedAt',published_at,'version',coalesce(version,0),'at',at,'mode',coalesce(mode,'default'),
       'headline',coalesce(headline,'')) ORDER BY published_at DESC,id DESC),'[]')) FROM slice"#,
     &[&q,&pages::contains_text(q),&f.filter,&skip]).await?.get(0);
    tx.commit().await?;
    Ok(Json(data))
}

async fn view(tx: &Transaction<'_>, id: i64) -> Result<Value> {
    let row=tx.query_opt(r#"
     SELECT jsonb_build_object('id',p.id,'live',p.live,'title',p.doc->>'title',
        'author',p.doc->>'author','path',p.path,'publishedAt',p.published_at,'version',coalesce(r.version,0),
        'mode',coalesce(r.mode,'default'),'headline',coalesce(r.headline,''),'at',r.at,
        'history',coalesce((SELECT jsonb_agg(to_jsonb(changes) ORDER BY version DESC) FROM
          (SELECT at,version,live,mode,headline FROM distribution_changes WHERE article_id=p.id ORDER BY version DESC LIMIT 20) changes),'[]'))
      FROM published p LEFT JOIN feed_rules r ON p.id=r.article_id WHERE p.id=$1"#,&[&id]).await?.ok_or_else(Fault::not_found)?;
    Ok(row.get(0))
}

pub(crate) async fn detail(
    State(s): State<Site>,
    Extension(actor): Extension<Actor>,
    Path(id): Path<i64>,
) -> Result<Json<Value>> {
    let mut db = s.pool.get().await?;
    let tx = db.transaction().await?;
    staff(&actor, &tx).await?;
    let data = view(&tx, id).await?;
    tx.commit().await?;
    Ok(Json(data))
}

pub(crate) async fn change(
    State(s): State<Site>,
    Extension(actor): Extension<Actor>,
    Path(id): Path<i64>,
    Json(rule): Json<Change>,
) -> Result<Json<Value>> {
    let mut db = s.pool.get().await?;
    let tx = db.transaction().await?;
    staff(&actor, &tx).await?;
    let headline = rule.headline.trim();
    if !matches!(rule.mode.as_str(), "default" | "remove" | "expire")
        || rule.headline.chars().any(|c| {
            c.is_control()
                || matches!(
                    c,
                    '<' | '>' | '\u{fffe}' | '\u{ffff}' | '\u{2028}' | '\u{2029}'
                )
        })
        || headline.chars().count() > 300
        || (rule.mode == "remove" && !headline.is_empty())
    {
        return Err("송출 방법과 제휴 제목을 확인해 주세요.".into());
    }
    if tx
        .query_opt(
            "SELECT id FROM articles WHERE id=$1 AND live IS NOT NULL AND NOT in_trash FOR UPDATE",
            &[&id],
        )
        .await?
        .is_none()
    {
        return Err(Fault::not_found());
    }
    let data = view(&tx, id).await?;
    if data["live"] != rule.live || data["version"] != rule.version {
        return Err(Fault::conflict());
    }
    if data["mode"] == rule.mode && data["headline"] == headline {
        tx.commit().await?;
        return Ok(Json(data));
    }
    let next = rule.version.checked_add(1).ok_or_else(Fault::conflict)?;
    tx.execute("INSERT INTO distribution_changes(article_id,version,live,actor,mode,headline) VALUES($1,$2,$3,$4::text::uuid,$5,$6)",&[&id,&next,&rule.live,&actor.account,&rule.mode,&headline]).await?;
    let mut targets = crate::delivery::Targets::default();
    targets.article(&tx, id, false).await?;
    targets.store(&tx, "feed", id, next).await?;
    actor.log(&tx, "feed_rule", id).await?;
    let response = view(&tx, id).await?;
    tx.commit().await?;
    Ok(Json(response))
}
