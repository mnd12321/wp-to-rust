use crate::{
    Fault, Result, Site,
    domain::{MAX_CAPTION, time_kst, validate_text},
    media::{self, Upload},
};
use crate::{staff::Actor, store};
use axum::{
    Extension, Json,
    extract::{Multipart, Path, Query, State},
};
use chrono::Utc;
use serde::Deserialize;
use serde_json::Value;

#[derive(Deserialize, Default)]
#[serde(default)]
pub struct QueryMedia {
    q: String,
    month: String,
    page: i64,
    ids: String,
}

pub async fn index(
    State(s): State<Site>,
    Extension(actor): Extension<Actor>,
    Query(q): Query<QueryMedia>,
) -> Result<Json<Value>> {
    let ids: Vec<i64> = q
        .ids
        .split(',')
        .filter(|s| !s.is_empty())
        .map(|k| k.parse::<i64>().map_err(|_| "사진 번호를 확인해 주세요."))
        .collect::<std::result::Result<_, _>>()?;
    if ids.len() > 900 {
        return Err("한 번에 너무 많은 사진을 요청했습니다.".into());
    }
    let limit: i64 = if ids.is_empty() { 36 } else { 900 };
    let db = s.pool.get().await?;
    let row = db
        .query_one(
            "WITH chosen AS NOT MATERIALIZED (SELECT id,created_at,
        CASE WHEN $6::text IS NULL OR EXISTS(SELECT FROM media_owners WHERE media_id=media_rows.id AND account=$6::text::uuid) THEN item ELSE item || jsonb_build_object('readOnly',true) END AS item
        FROM media_rows
      WHERE ($1::text='' OR strpos(searchable,lower($1))>0)
        AND ($2::text='' OR to_char(created_at AT TIME ZONE 'Asia/Seoul','YYYY-MM')=$2)
        AND (cardinality($3::bigint[])=0 OR id=ANY($3)) AND staff_photo(id,$6)),
  shown AS (SELECT * FROM chosen ORDER BY created_at DESC,id DESC LIMIT $4 OFFSET $5)
  SELECT jsonb_build_object('total',(SELECT count(*) FROM chosen),'items',
   coalesce((SELECT jsonb_agg(item ORDER BY created_at DESC,id DESC) FROM shown),'[]'))",
            &[
                &q.q.trim(),
                &q.month,
                &ids,
                &limit,
                &((q.page.clamp(1, 100000) - 1) * limit),
                &actor.scope(),
            ],
        )
        .await?;
    Ok(Json(row.get(0)))
}
pub async fn one(
    State(s): State<Site>,
    Extension(actor): Extension<Actor>,
    Path(id): Path<i64>,
) -> Result<Json<Value>> {
    let row = s
        .pool
        .get()
        .await?
        .query_opt(
            "SELECT CASE WHEN $2::text IS NULL OR EXISTS(SELECT FROM media_owners WHERE media_id=media_rows.id AND account=$2::text::uuid) THEN item ELSE item || jsonb_build_object('readOnly',true) END FROM media_rows WHERE id=$1 AND staff_photo(id,$2)",
            &[&id, &actor.scope()],
        )
        .await?
        .ok_or_else(Fault::not_found)?;
    Ok(Json(row.get(0)))
}
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Details {
    version: i32,
    alt: String,
    caption: String,
    credit: String,
    description: String,
}
pub async fn edit(
    State(s): State<Site>,
    Extension(actor): Extension<Actor>,
    Path(id): Path<i64>,
    Json(d): Json<Details>,
) -> Result<Json<Value>> {
    validate_text(&d.caption, MAX_CAPTION)?;
    for k in [&d.alt, &d.credit, &d.description] {
        validate_text(k, 2000)?;
    }
    let mut db = s.pool.get().await?;
    let tx = db.transaction().await?;
    actor.current(&tx).await?;
    if let Some(owner) = actor.scope()
        && tx
            .query_opt(
                "SELECT 1 FROM media_owners WHERE media_id=$1 AND account=$2::text::uuid",
                &[&id, &owner],
            )
            .await?
            .is_none()
    {
        return Err(Fault::not_found());
    }
    actor.log(&tx, "photo_edited", id).await?;
    let updated=tx.execute("UPDATE media SET alt=$3,caption=$4,credit=$5,description=$6,version=version+1 WHERE id=$1 AND version=$2",
  &[&id,&d.version,&d.alt,&d.caption,&d.credit,&d.description]).await?;
    if updated != 1 {
        return Err(Fault::conflict());
    }
    let mut targets = crate::delivery::Targets::default();
    for row in tx
        .query(
            "SELECT a.id FROM versions v JOIN articles a ON (v.article_id,v.rev)=(a.id,a.live)
             WHERE NOT a.in_trash AND a.published_at<=statement_timestamp()
               AND sitemap_assets(v.doc) @> ARRAY[$1::bigint] ORDER BY a.id",
            &[&id],
        )
        .await?
    {
        targets.article(&tx, row.get(0), false).await?;
    }
    targets.store(&tx, "media", id, d.version + 1).await?;
    let row = tx
        .query_one("SELECT CASE WHEN $2::text IS NULL OR EXISTS(SELECT FROM media_owners WHERE media_id=media_rows.id AND account=$2::text::uuid) THEN item ELSE item || jsonb_build_object('readOnly',true) END FROM media_rows WHERE id=$1", &[&id,&actor.scope()])
        .await?;
    tx.commit().await?;
    Ok(Json(row.get(0)))
}

pub(crate) fn valid_filename(name: &str, mime: &str) -> bool {
    if name
        .chars()
        .any(|c| c.is_control() || matches!(c, '/' | '\\'))
    {
        return false;
    }
    let Some((base, ext)) = name.rsplit_once('.') else {
        return false;
    };
    !base.is_empty()
        && matches!(
            (mime, ext.to_ascii_lowercase().as_str()),
            ("image/jpeg", "jpg" | "jpeg") | ("image/png", "png") | ("image/webp", "webp")
        )
}
pub async fn upload(
    State(s): State<Site>,
    Extension(actor): Extension<Actor>,
    mut input: Multipart,
) -> Result<Json<Value>> {
    let error = "사진을 한 장씩 12MB 이하로 선택해 주세요.";
    let permit = s.images.clone().acquire_owned().await.map_err(|_| error)?;
    let file = input.next_field().await.map_err(|_| error)?.ok_or(error)?;
    if file.name() != Some("file") {
        return Err(error.into());
    }
    let name = file.file_name().ok_or(error)?.to_owned();
    validate_text(&name, 255)?;
    let mime = file.content_type().ok_or(error)?.to_ascii_lowercase();
    if !valid_filename(&name, &mime) {
        return Err("JPG, PNG, WebP 확장자와 형식을 확인해 주세요.".into());
    }
    let bytes = file.bytes().await.map_err(|_| error)?;
    if input.next_field().await.map_err(|_| error)?.is_some() {
        return Err(error.into());
    }
    let upload = tokio::task::spawn_blocking(move || {
        let _slot = permit;
        media::transcode(&bytes, &mime)
    })
    .await
    .map_err(|_| error)??;
    let mut db = s.pool.get().await?;
    let tx = db.transaction().await?;
    actor.current(&tx).await?;
    let id = store_upload(&tx, upload, &name, Owner::Editor(&actor)).await?;
    let row = tx
        .query_one("SELECT CASE WHEN $2::text IS NULL OR EXISTS(SELECT FROM media_owners WHERE media_id=media_rows.id AND account=$2::text::uuid) THEN item ELSE item || jsonb_build_object('readOnly',true) END FROM media_rows WHERE id=$1", &[&id,&actor.scope()])
        .await?;
    tx.commit().await?;
    Ok(Json(row.get(0)))
}

pub(crate) enum Owner<'a> {
    Editor(&'a Actor),
    Automation {
        source: &'a str,
        alt: &'a str,
        caption: &'a str,
        description: &'a str,
    },
}

// All uploads use the same decoder, metadata stripping, digest lock and atomic file installation.
pub(crate) async fn store_upload(
    tx: &deadpool_postgres::Transaction<'_>,
    upload: Upload,
    name: &str,
    owner: Owner<'_>,
) -> Result<i64> {
    let Upload {
        hash,
        full,
        thumbnail,
        mime,
        extension,
        width,
        height,
    } = upload;
    tx.execute(
        "SELECT pg_advisory_xact_lock(hashtextextended($1,1))",
        &[&hash],
    )
    .await?;
    let id = if let Some(row) = tx
        .query_opt(
            "SELECT id FROM media WHERE digest=$1 AND NOT wp_source",
            &[&hash],
        )
        .await?
    {
        let existing: i64 = row.get(0);
        match owner{
            Owner::Editor(actor)=>actor.images(tx, &[existing]).await?,
            Owner::Automation{source,..}=>{
                if tx.query_opt("SELECT 1 WHERE EXISTS(SELECT FROM public_assets WHERE media_id=$1)
                  OR EXISTS (SELECT FROM automation_photos p JOIN automation_jobs j USING(article_id)
                  WHERE p.media_id=$1 AND j.source_id=$2::text::uuid)",&[&existing,&source]).await?.is_none(){
                    return Err(Fault::conflict());
                }
            }
        }
        existing
    } else {
        let month = Utc::now()
            .with_timezone(&time_kst())
            .format("%Y/%m")
            .to_string();
        let base = format!("/wp-content/uploads/{month}/{hash}");
        let url = format!("{base}.{extension}");
        let thumb = format!("{base}-480.webp");
        store::install(tx, &format!("{hash}-full"), &full).await?;
        store::install(tx, &format!("{hash}-thumb"), &thumbnail).await?;
        let (alt, caption, description) = match owner {
            Owner::Editor(_) => ("", "", ""),
            Owner::Automation {
                alt,
                caption,
                description,
                ..
            } => (alt, caption, description),
        };
        let created=tx.query_one("INSERT INTO media(filename,digest,path,thumb,mime,width,height,alt,caption,description) VALUES($1,$2,$3,$4,$5,$6,$7,$8,$9,$10) RETURNING id",
      &[&name,&hash,&url,&thumb,&mime,&(width as i32),&(height as i32),&alt,&caption,&description]).await?.get::<_,i64>(0);
        if let Owner::Editor(actor) = owner {
            if actor.account.is_some() {
                tx.execute(
                    "INSERT INTO media_owners(media_id,account) VALUES($1,$2::text::uuid)",
                    &[&created, &actor.account],
                )
                .await?;
            }
            actor.log(tx, "photo_uploaded", created).await?;
        }
        created
    };
    Ok(id)
}
