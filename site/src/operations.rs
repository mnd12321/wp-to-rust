//! Process diagnostics keep no visitor identifiers, paths, SQL, query parameters or bodies.
use crate::{
    Fault, Result, Site,
    staff::{Actor, denied},
};
use axum::{Extension, Json, extract::State, http::StatusCode};
use serde::Deserialize;
use serde_json::{Value, json};
use std::{
    collections::{BTreeMap, VecDeque},
    sync::Mutex,
    time::Instant,
};
use uuid::Uuid;

#[derive(Default)]
struct Times {
    count: u64,
    errors: u64,
    bins: [u64; 7],
}
const THRESHOLDS: [u64; 6] = [5, 20, 50, 100, 300, 1000];
impl Times {
    fn add(&mut self, ms: u64, status: StatusCode) {
        self.count += 1;
        self.errors += u64::from(status.is_server_error());
        self.bins[THRESHOLDS.partition_point(|bound| *bound < ms)] += 1;
    }
    fn report(&self) -> Value {
        let mut sum = 0;
        let bucket = self.bins.iter().position(|n| {
            sum += n;
            sum >= (self.count * 95).div_ceil(100)
        });
        json!({"count":self.count,"errors":self.errors,"p95UpperMs":bucket.and_then(|n|THRESHOLDS.get(n))})
    }
}
#[derive(Default)]
struct Metrics {
    groups: BTreeMap<&'static str, Times>,
    recent: VecDeque<Value>,
    total: u64,
    moved: u64,
    not_found: u64,
    gone: u64,
    errors: u64,
    denied: u64,
}
pub(crate) struct Monitor {
    start: Instant,
    metrics: Mutex<Metrics>,
}
impl Default for Monitor {
    fn default() -> Self {
        Self {
            start: Instant::now(),
            metrics: Mutex::default(),
        }
    }
}
pub(crate) fn group(path: &str) -> &'static str {
    if path.starts_with("/api/reader/") {
        "interaction"
    } else if path.starts_with("/api/")
        || path.starts_with("/preview/")
        || path.starts_with("/desk")
    {
        "desk"
    } else if path.starts_with("/wp-json/") {
        "automation"
    } else if path.starts_with("/wp-content/") || path.starts_with("/static/") {
        "files"
    } else if path.contains("/feed/") || path.ends_with("/feed") {
        "feeds"
    } else if path.ends_with(".xml") || path.ends_with(".kml") {
        "maps"
    } else if path.starts_with("/realestate/lotto-apartment-in-dontan") {
        "legacyProperty"
    } else if path.starts_with("/uncategorized/highest-number-of-recalls-ever-this-year/") {
        "legacyRecall"
    } else if crate::domain::section(path.split('/').nth(1).unwrap_or_default()).is_some() {
        "article"
    } else {
        "navigation"
    }
}
impl Monitor {
    pub(crate) fn record(&self, group: &'static str, status: StatusCode, start: Instant) -> String {
        let ms = start.elapsed().as_micros().div_ceil(1000) as u64;
        let id = Uuid::new_v4().to_string();
        let mut m = self.metrics.lock().unwrap_or_else(|e| e.into_inner());
        m.total += 1;
        m.moved += u64::from(matches!(status.as_u16(), 301 | 308));
        m.not_found += u64::from(status == StatusCode::NOT_FOUND);
        m.gone += u64::from(status == StatusCode::GONE);
        m.errors += u64::from(status.is_server_error());
        m.denied += u64::from(matches!(status.as_u16(), 401 | 403 | 429));
        m.groups.entry(group).or_default().add(ms, status);
        if status.is_server_error() || status == StatusCode::NOT_FOUND || ms > 300 {
            if m.recent.len() == 40 {
                m.recent.pop_back();
            }
            m.recent.push_front(json!({"at":jiff::Timestamp::now().to_string(),"id":id,"group":group,"ms":ms,"status":status.as_u16()}));
        }
        id
    }
    fn report(&self) -> Value {
        let m = self.metrics.lock().unwrap_or_else(|e| e.into_inner());
        let groups = m
            .groups
            .iter()
            .map(|(name, r)| (name, r.report()))
            .collect::<BTreeMap<_, _>>();
        json!({"uptime":self.start.elapsed().as_secs(),"responses":{"total":m.total,"moved":m.moved,"notFound":m.not_found,"gone":m.gone,"errors":m.errors,"denied":m.denied},"groups":groups,"recent":m.recent})
    }
}

pub(crate) async fn report(
    State(s): State<Site>,
    Extension(actor): Extension<Actor>,
) -> Result<Json<Value>> {
    if !actor.management() {
        return Err(denied());
    }
    let start = Instant::now();
    let mut db = s.pool.get().await?;
    let tx = db.transaction().await?;
    actor.current(&tx).await?;
    let r=tx.query_one("SELECT epoch,enabled,version, (SELECT jsonb_build_object('planned',count(*),
        'late',count(*) FILTER(WHERE due<=statement_timestamp()),'held',count(*) FILTER(WHERE permission_hold OR retry_at IS NOT NULL),
        'next',min(due)) FROM articles WHERE planned IS NOT NULL),
        (SELECT count(*) FROM delivery_jobs WHERE state='failed')
        FROM reader_freshness WHERE singleton",&[]).await?;
    tx.commit().await?;
    drop(db);
    let elapsed = start.elapsed().as_micros().div_ceil(1000) as u64;
    let mut result = s.monitor.report();
    let epoch: i64 = r.get(0);
    let mut cache = s.cache.stats(epoch);
    cache["epoch"] = json!(epoch);
    cache["enabled"] = json!(r.get::<_, bool>(1));
    cache["version"] = json!(r.get::<_, i32>(2));
    result["cache"] = cache;
    result["scheduled"] = r.get::<_, Value>(3);
    result["failedJobs"] = json!(r.get::<_, i64>(4));
    let pool = s.pool.status();
    result["database"] =
        json!({"ms":elapsed,"waiting":pool.waiting,"size":pool.size,"capacity":pool.max_size});
    Ok(Json(result))
}
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub(crate) struct Command {
    action: String,
    version: i32,
}
pub(crate) async fn control(
    State(s): State<Site>,
    Extension(actor): Extension<Actor>,
    Json(cmd): Json<Command>,
) -> Result<Json<Value>> {
    if !actor.management() {
        return Err(denied());
    }
    let (state, reason) = match cmd.action.as_str() {
        "clear" => (None, "reader_clear"),
        "enable" => (Some(true), "reader_enable"),
        "disable" => (Some(false), "reader_disable"),
        _ => return Err("요청한 캐시 설정을 확인해 주세요.".into()),
    };
    let mut db = s.pool.get().await?;
    let tx = db.transaction().await?;
    actor.current(&tx).await?;
    let changed = tx
        .query_opt(
            "UPDATE reader_freshness SET version=version+1,enabled=coalesce($2::boolean,enabled)
      WHERE singleton AND version=$1 RETURNING version,enabled",
            &[&cmd.version, &state],
        )
        .await?
        .ok_or_else(Fault::conflict)?;
    let version: i32 = changed.get(0);
    actor.log(&tx, reason, version.into()).await?;
    tx.commit().await?;
    s.cache.clear();
    Ok(Json(
        json!({"version":version,"enabled":changed.get::<_,bool>(1)}),
    ))
}
