//! All read paths use the same article visibility predicate, including totals.
use super::{Access, BAD, Value, json};
use crate::{Fault, Result, domain::section, figures, pages, render, video};
use deadpool_postgres::Transaction;
use serde::Deserialize;

#[derive(Deserialize, Default)]
#[serde(deny_unknown_fields, default)]
struct Search {
    per_page: Option<i64>,
    page: Option<i64>,
    status: Option<String>,
    category: Option<i64>,
    order: Option<String>,
    orderby: Option<String>,
    search: Option<String>,
    query: Option<String>,
}
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Id {
    id: i64,
}

pub(super) async fn execute(
    tx: &Transaction<'_>,
    a: &Access,
    name: &str,
    args: Value,
) -> Result<Value> {
    match name {
        "list-posts" | "search-posts" => {
            list(
                tx,
                a,
                name == "search-posts",
                serde_json::from_value(args).map_err(|_| BAD)?,
            )
            .await
        }
        "get-post" => {
            let Id { id } = serde_json::from_value(args).map_err(|_| BAD)?;
            if id <= 0 {
                return Err(BAD);
            }
            get(tx, a, id).await
        }
        "list-categories" if args == json!({}) => categories(tx, a).await,
        _ => Err(BAD),
    }
}
async fn categories(tx: &Transaction<'_>, a: &Access) -> Result<Value> {
    let rows = tx
        .query(
            "WITH assigned AS (
     SELECT DISTINCT i.id,unnest(i.categories) AS slug FROM public_index i
       WHERE $1::text IS NULL OR staff_article(i.id,$1,$2)
    ) SELECT t.id,t.name,t.slug,count(x.id) FROM automation_terms t LEFT JOIN assigned x USING(slug)
    WHERE t.kind='category' GROUP BY t.id ORDER BY t.name,t.id",
            &[&a.actor.scope(), &a.actor.publish()],
        )
        .await?;
    let categories: Vec<_> = rows
        .iter()
        .map(|r| {
            json!({"id":r.get::<_,i64>(0),"name":r.get::<_,&str>(1),
    "slug":r.get::<_,&str>(2),"count":r.get::<_,i64>(3),"parent":0})
        })
        .collect();
    Ok(json!({"categories":categories}))
}

async fn get(tx: &Transaction<'_>, a: &Access, id: i64) -> Result<Value> {
    let row = tx
        .query_opt(
            "SELECT e.id,version,live,coalesce(live_path,'') AS path,
    coalesce(published_at,v.saved_at,changed_at) AS published_at,changed_at AS updated,status,e.doc
    FROM editor_rows e LEFT JOIN versions v ON v.article_id=e.id AND v.rev=1
    WHERE e.id=$1 AND status <> 'trash' AND staff_article(e.id,$2,$3)",
            &[&id, &a.actor.scope(), &a.actor.publish()],
        )
        .await?
        .ok_or_else(Fault::not_found)?;
    let s = render::unpack(&row)?;
    let pics = render::photos(tx, std::slice::from_ref(&s)).await?;
    let figs = figures::load(tx, std::slice::from_ref(&s)).await?;
    let clips = video::load(tx, &s).await?;
    let d = &s.doc;
    let html = render::story_body(d, &pics, false, true, None, Some(&clips), Some(&figs));
    let status = match row.get::<_, &str>("status") {
        "published" => "publish",
        "scheduled" => "future",
        _ => "draft",
    };
    let categories: Vec<_> = d.categories.iter().filter_map(|c| section(c)).collect();
    let mut out = json!({"id":id,"version":row.get::<_,i32>("version"),"live_version":row.get::<_,Option<i32>>("live"),
     "title":d.title,"author":d.author,"status":status,"content":html,"excerpt":d.excerpt,
     "date":s.published.with_timezone(&crate::domain::time_kst()).format("%Y-%m-%d %H:%M:%S").to_string(),
     "modified":s.updated.with_timezone(&crate::domain::time_kst()).format("%Y-%m-%d %H:%M:%S").to_string(),
     "link":if s.path.is_empty(){String::new()}else{format!("{}{}",render::ORIGIN,s.path)},
     "categories":categories,"tags":d.tags,"meta":{"rank_math_description":d.seo_description,
        "rank_math_title":d.seo_title,"rank_math_focus_keyword":d.focus}});
    if a.stocks {
        super::stocks::append(tx, id, row.get("version"), &mut out["meta"]).await?;
    }
    Ok(out)
}

async fn list(tx: &Transaction<'_>, a: &Access, search: bool, args: Search) -> Result<Value> {
    if search
        && (args.search.is_some()
            || args.category.is_some()
            || args.order.is_some()
            || args.orderby.is_some())
        || !search && args.query.is_some()
    {
        return Err(BAD);
    }
    let page = args.page.unwrap_or(1);
    let size = args.per_page.unwrap_or(10);
    let term = if search {
        args.query.as_deref().ok_or(BAD)?
    } else {
        args.search.as_deref().unwrap_or("")
    }
    .trim();
    if !(1..=100).contains(&size)
        || !(1..=100000).contains(&page)
        || search && term.is_empty()
        || term.chars().count() > 300
        || term.contains('\0')
        || args.category.is_some_and(|x| x <= 0)
    {
        return Err(BAD);
    }
    let status = match args
        .status
        .as_deref()
        .unwrap_or(if search { "any" } else { "publish" })
    {
        "any" => "",
        "publish" => "published",
        "future" => "scheduled",
        "draft" => "draft",
        _ => return Err(BAD),
    };
    // Interpolate two fixed SQL fragments only. Bind all request values.
    let field = match args.orderby.as_deref().unwrap_or("date") {
        "date" => "created",
        "modified" => "changed_at",
        "title" => "title",
        "id" | "ID" => "id",
        _ => return Err(BAD),
    };
    let order = match args.order.as_deref().unwrap_or("DESC") {
        "ASC" => "ASC",
        "DESC" => "DESC",
        _ => return Err(BAD),
    };
    let q = format!(
        r#"WITH matching AS MATERIALIZED (
       SELECT d.id,d.version,d.title,d.author,d.status,d.live,d.live_path,d.changed_at,
         coalesce(h.published_at,first.saved_at,d.changed_at) AS created
       FROM desk_items d JOIN articles h ON h.id=d.id
       LEFT JOIN versions first ON first.article_id=h.id AND first.rev=1
       LEFT JOIN public_index i ON i.id=d.id AND i.live=d.version
       JOIN versions v ON v.article_id=d.id AND v.rev=d.version
       WHERE d.status <> 'trash' AND ($1::text='' OR d.status=$1)
         AND ($2::text IS NULL OR (d.id IN (SELECT article_id FROM article_owners WHERE account=$2::text::uuid)
             AND staff_article(d.id,$2,$3)))
         AND ($4::text='' OR coalesce(i.searchable,(reader_entry(d.id,d.version,d.changed_at,v.doc)).searchable) LIKE lower($4))
         AND ($5::bigint IS NULL OR (SELECT slug FROM automation_terms WHERE kind='category' AND id=$5)
            =ANY(coalesce(i.categories,(reader_entry(d.id,d.version,d.changed_at,v.doc)).categories)))
    ), shown AS (
      SELECT *,row_number() OVER (ORDER BY {field} {order},id {order}) pos
          FROM matching ORDER BY {field} {order},id {order} LIMIT $6 OFFSET $7
    ) SELECT (SELECT count(*) FROM matching),coalesce(jsonb_agg(jsonb_build_object(
       'id',s.id,'title',s.title,'author',s.author,'version',s.version,'live_version',s.live,
       'status',CASE s.status WHEN 'published' THEN 'publish' WHEN 'scheduled' THEN 'future' ELSE 'draft' END,
       'link',coalesce($8::text||s.live_path,''),'excerpt',coalesce(v.doc->>'excerpt',''),
       'date',to_char(s.created AT TIME ZONE 'Asia/Seoul','YYYY-MM-DD HH24:MI:SS'),
       'modified',to_char(s.changed_at AT TIME ZONE 'Asia/Seoul','YYYY-MM-DD HH24:MI:SS'))
        ORDER BY pos),'[]') FROM shown s JOIN versions v ON v.article_id=s.id AND v.rev=s.version"#
    );
    let row = tx
        .query_one(
            &q,
            &[
                &status,
                &a.actor.scope(),
                &a.actor.publish(),
                &pages::contains_text(term),
                &args.category,
                &size,
                &((page - 1) * size),
                &render::ORIGIN,
            ],
        )
        .await?;
    let n: i64 = row.get(0);
    let values: Value = row.get(1);
    Ok(
        json!({(if search{"results"}else{"posts"}):values,"total":n,"total_pages":(n+size-1)/size,"page":page,"per_page":size}),
    )
}
