//! Transactional rehearsal of change notifications. There is no network adapter:
//! workers record a receipt in PostgreSQL and cannot contact a search engine or CDN.
use crate::{
    Fault, Result, Site, edition,
    staff::{Actor, denied},
};
use axum::{
    Extension, Json,
    extract::{Path, Query, State},
    http::StatusCode,
};
use deadpool_postgres::{Pool, Transaction};
use serde::Deserialize;
use serde_json::Value;
use std::collections::{BTreeSet, HashMap};

#[derive(Default)]
pub(crate) struct Targets {
    purge: BTreeSet<String>,
    index: BTreeSet<String>,
}
impl Targets {
    fn add(&mut self, path: &str) {
        self.purge.insert(path.to_owned());
    }
    fn pair(&mut self, path: &str) {
        self.add(path);
        self.add(&format!("{path}?amp=1"));
    }
    pub(crate) fn alias(&mut self, path: &str) {
        self.pair(path);
        self.pair(path.trim_end_matches('/'));
        self.add(&format!("{path}amp/"));
        self.add(&format!("{path}amp"));
    }
    fn feed(&mut self, path: &str) {
        for suffix in ["feed/", "feed/rss2/", "feed/atom/"] {
            self.add(&format!("{path}{suffix}"));
        }
    }
    fn directory(&mut self, path: &str) {
        self.pair(path);
        self.feed(path);
    }
    fn feeds(&mut self) {
        self.feed("/");
        self.add("/feed/csfeed/");
        self.add("/feed/mdfeed/");
    }

    // Use the publication before and after the edit. A draft title, temporary
    // path, arbitrary URL or admin credential must never be queued.
    pub(crate) async fn article(
        &mut self,
        tx: &Transaction<'_>,
        id: i64,
        notify: bool,
    ) -> Result<()> {
        let Some(row) = tx
            .query_opt(
                "
          SELECT p.path,i.categories,a.path,p.doc->'tags',
             (SELECT coalesce(jsonb_object_agg(t.name,t.slug),'{}'::jsonb) FROM reader_tags t
                 WHERE t.name IN (SELECT jsonb_array_elements_text(p.doc->'tags'))),
             (SELECT count(*) FROM visible_comments c WHERE c.article_id=p.id AND c.parent IS NULL)
          FROM published p JOIN public_index i ON (i.id,i.live)=(p.id,p.live)
          LEFT JOIN reader_authors a ON a.byline=i.byline WHERE p.id=$1",
                &[&id],
            )
            .await?
        else {
            return Ok(());
        };
        let path: &str = row.get(0);
        self.pair(path);
        self.add(&format!("{path}feed/"));
        self.add(&format!("{path}feed/atom/"));
        self.add("/comments/feed/");
        self.add("/comments/feed/atom/");
        self.pair("/");
        self.feeds();
        if notify {
            self.alias(path);
            self.index.insert(path.to_owned());
            for alias in tx
                .query(
                    "SELECT source FROM reader_redirects WHERE enabled AND article_id=$1
             UNION SELECT path FROM paths WHERE active AND article_id=$1 AND path<>$2",
                    &[&id, &path],
                )
                .await?
            {
                self.alias(alias.get(0));
            }
        }
        for key in row.get::<_, Vec<String>>(1) {
            if crate::domain::section(&key).is_some() {
                self.directory(&format!("/category/{key}/"));
            }
        }
        if let Some(writer) = row.get::<_, Option<&str>>(2) {
            self.directory(writer)
        }
        let tags: Vec<String> = serde_json::from_value(
            row.get::<_, Option<Value>>(3)
                .unwrap_or_else(|| serde_json::json!([])),
        )?;
        let slugs: HashMap<String, String> = serde_json::from_value(row.get(4))?;
        for name in tags {
            if let Some(key) = edition::tag_address(&name, &slugs) {
                self.directory(&format!("/tag/{key}/"));
            }
        }
        let roots: i64 = row.get(5);
        for n in 1..=(roots + 9) / 10 {
            self.pair(&format!("{path}comment-page-{n}/"));
        }
        Ok(())
    }

    pub(crate) async fn maps(&mut self, tx: &Transaction<'_>) -> Result<()> {
        let row=tx.query_one("SELECT count(*),count(*) FILTER(WHERE published_at>statement_timestamp()-interval '48 hours') FROM sitemap_entries",&[]).await?;
        let posts: i64 = row.get(0);
        let news: i64 = row.get(1);
        for name in [
            "sitemap_index",
            "author-sitemap",
            "page-sitemap",
            "video-sitemap",
            "news-sitemap",
        ] {
            self.add(&format!("/{name}.xml"));
        }
        for n in 1..=((posts + 200) / 201).max(1) {
            self.add(&format!("/post-sitemap{n}.xml"));
        }
        for n in 2..=(news + 999) / 1000 {
            self.add(&format!("/news-sitemap{n}.xml"));
        }
        Ok(())
    }
    // Always lock job rows in the same order. Repeated edits to one resource
    // advance a generation and leave one pending request for the latest state.
    pub(crate) async fn store(
        &self,
        tx: &Transaction<'_>,
        cause: &str,
        subject: i64,
        revision: i32,
    ) -> Result<()> {
        if self.purge.is_empty() {
            return Ok(());
        }
        let fail = |_: tokio_postgres::Error| {
            Fault(
                StatusCode::SERVICE_UNAVAILABLE,
                "알림을 기록하지 못했습니다. 잠시 후 다시 시도해 주세요.",
            )
        };
        let change:i64=tx.query_one("INSERT INTO delivery_changes(cause,subject,revision) VALUES($1,$2,$3) RETURNING id",&[&cause,&subject,&revision]).await.map_err(fail)?.get(0);
        for (endpoint, keys) in [("purge", &self.purge), ("indexnow", &self.index)] {
            if keys.is_empty() {
                continue;
            }
            let paths = keys.iter().map(|s| s.as_str()).collect::<Vec<_>>();
            tx.execute("
            WITH advanced AS (
             INSERT INTO delivery_jobs AS j (endpoint,path,change_id,state,due)
             SELECT $2,v,$1,'queued',statement_timestamp()+interval '1 second'
              FROM unnest($3::text[]) AS v ORDER BY v COLLATE \"C\"
             ON CONFLICT (endpoint,path) DO UPDATE SET
               change_id=EXCLUDED.change_id,generation=j.generation+1,attempts=0,state='queued',
               due=CASE WHEN j.state='queued' THEN least(j.due,EXCLUDED.due) ELSE EXCLUDED.due END,updated=clock_timestamp()
             RETURNING id,generation
            ) INSERT INTO delivery_intents(change_id,job_id,generation) SELECT $1,id,generation FROM advanced",
            &[&change,&endpoint,&paths]).await.map_err(fail)?;
        }
        Ok(())
    }
}

// A single body receives a single local response. If the receiver rejects it,
// none of its URLs are acknowledged. Other destinations use a separate transaction.
pub async fn record_local(pool: &Pool, endpoint: &str) -> Result<usize> {
    let mut db = pool.get().await?;
    let tx = db.transaction().await?;
    let work = tx
        .query(
            "SELECT id,path FROM delivery_jobs
       WHERE endpoint=$1 AND due<=statement_timestamp() AND state IN ('queued','retry')
       ORDER BY due,id LIMIT $2 FOR UPDATE SKIP LOCKED",
            &[&endpoint, &crate::delivery_packet::MAX_JOBS],
        )
        .await?;
    if work.is_empty() {
        tx.commit().await?;
        return Ok(0);
    }
    let ids: Vec<i64> = work.iter().map(|r| r.get(0)).collect();
    let packet = crate::delivery_packet::prepare(endpoint, work.iter().map(|r| r.get(1)));
    let batch = uuid::Uuid::new_v4().to_string();
    let (positions, size, digest) = packet
        .map(|p| (p.positions, p.size, crate::store::digest(&p.body)))
        .unwrap_or_else(|| (vec![None; ids.len()], 0, String::new()));
    let statement = tx
        .prepare(
            "
        WITH outcome AS (
           SELECT j.id,j.generation,j.attempts+1 attempt,p.ordinal,
             CASE WHEN p.ordinal IS NULL THEN 'failed' WHEN $6::boolean THEN 'captured'
                 WHEN (j.attempts+1)%3=0 THEN 'failed' ELSE 'retry' END result
           FROM unnest($1::bigint[],$2::smallint[]) p(id,ordinal)
           JOIN delivery_jobs j USING(id)
        ), receipts AS (
           INSERT INTO delivery_attempts(job_id,generation,attempt,result,
                    packet_id,packet_position,packet_size,request_digest)
           SELECT id,generation,attempt,result,
               CASE WHEN ordinal IS NOT NULL THEN $3::text::uuid END,ordinal,
               CASE WHEN ordinal IS NOT NULL THEN $4::smallint END,
               CASE WHEN ordinal IS NOT NULL THEN $5::text END
           FROM outcome
           RETURNING job_id,generation,attempt,result
        )
        UPDATE delivery_jobs j SET attempts=r.attempt,state=r.result,updated=clock_timestamp(),
          due=CASE WHEN r.result='retry' THEN clock_timestamp() +
              (CASE WHEN r.attempt%3=1 THEN interval '30 seconds' ELSE interval '2 minutes' END) END
        FROM receipts r WHERE (j.id,j.generation)=(r.job_id,r.generation)",
        )
        .await?;
    tx.batch_execute("SAVEPOINT receipt").await?;
    let acknowledged = tx
        .execute(
            &statement,
            &[&ids, &positions, &batch, &size, &digest, &true],
        )
        .await;
    let count = match acknowledged {
        Ok(n) => n,
        Err(_) => {
            tx.batch_execute("ROLLBACK TO SAVEPOINT receipt").await?;
            tx.execute(
                &statement,
                &[&ids, &positions, &batch, &size, &digest, &false],
            )
            .await?
        }
    };
    if count != ids.len() as u64 {
        return Err(Fault::conflict());
    }
    tx.commit().await?;
    Ok(work.len())
}

#[derive(Deserialize, Default)]
#[serde(default, deny_unknown_fields)]
pub(crate) struct Filter {
    state: String,
    endpoint: String,
    page: u16,
}

pub(crate) async fn list(
    State(s): State<Site>,
    Extension(actor): Extension<Actor>,
    Query(f): Query<Filter>,
) -> Result<Json<Value>> {
    if !actor.moderation() {
        return Err(denied());
    }
    if !matches!(
        f.state.as_str(),
        "" | "pending" | "retry" | "queued" | "failed" | "captured"
    ) || !matches!(f.endpoint.as_str(), "" | "indexnow" | "purge")
    {
        return Err("작업 상태를 확인해 주세요.".into());
    }
    let mut db = s.pool.get().await?;
    let tx = db.transaction().await?;
    actor.current(&tx).await?;
    let offset = i64::from(f.page.max(1) - 1) * 30;
    let result=tx.query_one("WITH scoped AS MATERIALIZED (
        SELECT j.* FROM delivery_jobs j WHERE $1::text='' OR endpoint=$1
      ), records AS MATERIALIZED (
        SELECT * FROM scoped WHERE $2::text='' OR ($2='pending' AND state<>'captured') OR state=$2
      ), recent AS (
        SELECT r.id,r.endpoint,r.path,r.state,r.due,r.updated,r.generation,r.attempts,c.cause,c.subject,c.revision
         FROM records r JOIN delivery_changes c ON c.id=r.change_id ORDER BY r.updated DESC,r.id DESC LIMIT 30 OFFSET $3
      ) SELECT jsonb_build_object('rehearsal',true,'total',(SELECT count(*) FROM records),
       'counts',(SELECT coalesce(jsonb_object_agg(state,n),'{}') FROM (SELECT state,count(*) n FROM scoped GROUP BY state) counted),
       'items',coalesce(jsonb_agg(to_jsonb(recent) ORDER BY updated DESC,id DESC),'[]')) FROM recent",
       &[&f.endpoint,&f.state,&offset]).await?.get(0);
    tx.commit().await?;
    Ok(Json(result))
}
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub(crate) struct Retry {
    generation: i64,
    attempts: i32,
}
pub(crate) async fn retry(
    State(s): State<Site>,
    Extension(actor): Extension<Actor>,
    Path(id): Path<i64>,
    Json(input): Json<Retry>,
) -> Result<Json<Value>> {
    if !actor.management() {
        return Err(denied());
    }
    let mut db = s.pool.get().await?;
    let tx = db.transaction().await?;
    actor.current(&tx).await?;
    if tx.execute("UPDATE delivery_jobs SET due=clock_timestamp(),state='queued',updated=clock_timestamp()
          WHERE id=$1 AND generation=$2 AND attempts=$3 AND state='failed'",
         &[&id,&input.generation,&input.attempts]).await?!=1 {return Err(Fault::conflict())}
    tx.execute("INSERT INTO delivery_retries(job_id,generation,attempts,actor) VALUES($1,$2,$3,$4::text::uuid)",
       &[&id,&input.generation,&input.attempts,&actor.account]).await?;
    actor.log(&tx, "delivery_retry", id).await?;
    tx.commit().await?;
    Ok(Json(serde_json::json!({"queued":true,"rehearsal":true})))
}
