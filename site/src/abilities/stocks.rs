//! Optional article metadata. This module never fetches market data or calls
//! a third party. Database constraints cover draft, live and scheduled names.
use super::{Access, BAD, Value, json};
use crate::{Fault, Result, render, staff};
use axum::http::{StatusCode, Uri};
use deadpool_postgres::Transaction;
use std::collections::BTreeMap;
use unicode_normalization::UnicodeNormalization;

pub(super) const ROOT: &str = "/wp-json/related-stocks/v1/";
const PREFIX: &str = "_related_stocks_";
const FIELDS: [&str; 6] = [
    "content_type",
    "version",
    "theme_key",
    "theme_aliases",
    "stock_code",
    "run_id",
];
fn invalid(message: &'static str) -> Fault {
    Fault(StatusCode::BAD_REQUEST, message)
}
fn text(s: &str) -> Result<String> {
    if s.chars().count() > 200
        || s.contains(['<', '>', '\0'])
        || s.chars().any(|c| c.is_control() && !c.is_whitespace())
    {
        return Err(BAD);
    }
    Ok(s.split_whitespace().collect::<Vec<_>>().join(" "))
}
fn normalized(raw: &str) -> Result<String> {
    text(&text(raw)?.nfkc().collect::<String>().to_lowercase())
}
fn code(input: &str) -> Result<String> {
    let s = input.trim();
    let digits = s.strip_prefix("KRX:").unwrap_or(s);
    if s.is_empty() || digits.len() == 6 && digits.bytes().all(|v| v.is_ascii_digit()) {
        Ok(digits.into())
    } else {
        Err(invalid("invalid_stock_code"))
    }
}
pub(super) fn schema(props: &mut Value) {
    for field in FIELDS {
        props[format!("{PREFIX}{field}")] = if field == "theme_aliases" {
            json!({"type":"array","maxItems":100,"items":{"type":"string","maxLength":200}})
        } else {
            json!({"type":"string","maxLength":200})
        };
    }
}
pub(super) fn extract(a: &Access, meta: &mut Value) -> Result<Option<Value>> {
    let Some(obj) = meta.as_object_mut() else {
        return Ok(None);
    };
    let mut patch = json!({});
    for field in FIELDS {
        if let Some(val) = obj.remove(&format!("{PREFIX}{field}")) {
            if !a.stocks {
                return Err(staff::denied());
            }
            patch[field] = val;
        }
    }
    Ok((patch != json!({})).then_some(patch))
}
async fn active(tx: &Transaction<'_>, id: i64, rev: i32) -> Result<Value> {
    let r = tx
        .query_opt(
            "SELECT jsonb_build_object('content_type',content_type,'version',version,
        'theme_key',theme_key,'theme_aliases',aliases,'stock_code',stock_code,'run_id',run_id)
        FROM stock_versions WHERE article_id=$1 AND rev<=$2 ORDER BY rev DESC LIMIT 1",
            &[&id, &rev],
        )
        .await?;
    Ok(r.map(|x| x.get(0)).unwrap_or_else(|| json!({})))
}
pub(super) async fn append(
    tx: &Transaction<'_>,
    id: i64,
    rev: i32,
    meta: &mut Value,
) -> Result<()> {
    let fields = active(tx, id, rev).await?;
    for (key, val) in fields.as_object().ok_or(BAD)? {
        meta[format!("{PREFIX}{key}")] = val.clone()
    }
    Ok(())
}

pub(super) async fn save(tx: &Transaction<'_>, id: i64, rev: i32, patch: Value) -> Result<()> {
    let prior = active(tx, id, rev - 1).await?;
    let field = |key: &str| patch.get(key).or_else(|| prior.get(key));
    let string = |key: &str| field(key).map(|v| v.as_str().ok_or(BAD)).unwrap_or(Ok(""));
    let name = normalized(string("theme_key")?)?;
    let symbol = code(string("stock_code")?)?;
    let kind = text(string("content_type")?)?;
    let run = text(string("run_id")?)?;
    let version = text(string("version")?)?;
    let mut aliases = vec![];
    if let Some(items) = field("theme_aliases") {
        let items = items.as_array().filter(|v| v.len() <= 100).ok_or(BAD)?;
        for item in items {
            let v = normalized(item.as_str().ok_or(BAD)?)?;
            if !v.is_empty() && v != name && !aliases.contains(&v) {
                aliases.push(v)
            }
        }
    }
    if name.is_empty() && !aliases.is_empty() {
        return Err(invalid("theme_identity_required"));
    }
    tx.execute("INSERT INTO stock_versions(article_id,rev,content_type,theme_key,aliases,stock_code,run_id,version)
           VALUES ($1,$2,$3,$4,$5,$6,$7,$8)",
       &[&id,&rev,&kind,&name,&aliases,&symbol,&run,&version]).await?;
    Ok(())
}

pub(super) async fn query(tx: &Transaction<'_>, a: &Access, uri: &Uri) -> Result<Value> {
    if !a.stocks {
        return Err(staff::denied());
    }
    let mut fields = BTreeMap::new();
    let raw = uri.query().unwrap_or("");
    if raw.len() > 4096 {
        return Err(BAD);
    }
    for (key, val) in url::form_urlencoded::parse(raw.as_bytes()) {
        if fields.insert(key.to_string(), val.to_string()).is_some() {
            return Err(BAD);
        }
    }
    match uri.path().trim_end_matches('/').strip_prefix(ROOT) {
        Some("lookup") => {
            fields.retain(|_, v| !v.trim().is_empty());
            if fields.len() > 1 {
                return Err(invalid("one_lookup_only"));
            }
            let (kind, raw) = fields
                .pop_first()
                .ok_or_else(|| invalid("missing_lookup"))?;
            let value = match kind.as_str() {
                "theme_key" | "alias" => normalized(&raw)?,
                "stock_code" => code(&raw)?,
                "run_id" => text(&raw)?,
                _ => return Err(BAD),
            };
            let rows=tx.query("SELECT jsonb_build_object('id',d.id,
                  'status',CASE WHEN d.status='published' THEN 'publish' ELSE 'draft' END,
                  'modified_gmt',to_char(d.changed_at AT TIME ZONE 'UTC','YYYY-MM-DD HH24:MI:SS'),
                  'link',coalesce($5::text||d.live_path,''),'theme_key',s.theme_key,
                  'stock_code',s.stock_code,'run_id',s.run_id)
               FROM stock_current s JOIN desk_items d ON d.id=s.article_id
               WHERE d.status IN ('published','draft') AND staff_article(d.id,$1,$2)
               AND CASE $3::text WHEN 'theme_key' THEN s.theme_key=$4 WHEN 'alias' THEN $4=ANY(s.aliases)
                   WHEN 'stock_code' THEN s.stock_code=$4 WHEN 'run_id' THEN s.run_id=$4 ELSE false END
               ORDER BY d.changed_at DESC,d.id DESC LIMIT 20",
               &[&a.actor.scope(),&a.actor.publish(),&kind,&value,&render::ORIGIN]).await?;
            let posts: Vec<Value> = rows.iter().map(|r| r.get(0)).collect();
            Ok(json!({"posts":posts}))
        }
        Some("themes") => {
            let mut number = |k: &str, default: i64, max: i64| -> Result<i64> {
                fields
                    .remove(k)
                    .map(|x| x.parse().ok().filter(|n| (1..=max).contains(n)).ok_or(BAD))
                    .unwrap_or(Ok(default))
            };
            let page = number("page", 1, 100000)?;
            let size = number("per_page", 50, 100)?;
            if !fields.is_empty() {
                return Err(BAD);
            }
            let r=tx.query_one("WITH hits AS MATERIALIZED(
                SELECT d.id AS post_id,s.theme_key,s.aliases FROM stock_current s JOIN desk_items d ON d.id=s.article_id
                WHERE d.status IN ('published','draft') AND s.theme_key<>'' AND staff_article(d.id,$1,$2))
                SELECT (SELECT count(*) FROM hits),coalesce(jsonb_agg(to_jsonb(x) ORDER BY post_id DESC),'[]')
                FROM (SELECT * FROM hits ORDER BY post_id DESC LIMIT $3 OFFSET $4) x",
                &[&a.actor.scope(),&a.actor.publish(),&size,&((page-1)*size)]).await?;
            let n: i64 = r.get(0);
            Ok(
                json!({"themes":r.get::<_,Value>(1),"total":n,"total_pages":(n+size-1)/size,"page":page,"per_page":size}),
            )
        }
        _ => Err(Fault::not_found()),
    }
}
