//! Exact, internal-only redirects and bounded, anonymous address diagnostics.
use crate::{
    Fault, Result, Site,
    delivery::Targets,
    domain::{article_path, section},
    staff::{Actor, denied},
};
use axum::{
    Extension, Json,
    extract::{Query, State},
    http::StatusCode,
};
use deadpool_postgres::{Client, Transaction};
use percent_encoding::percent_decode_str;
use serde::Deserialize;
use serde_json::{Value, json};
use sha2::{Digest, Sha256};
use std::{
    collections::{BTreeMap, HashMap, VecDeque},
    sync::Mutex,
};
use unicode_normalization::UnicodeNormalization;
use uuid::Uuid;

pub(crate) const GONE: &[&str] = &[
    "hwang-jae-gyuns-delayed-divorce-rumor",
    "bmw-i7-mdrive50",
    "namjin-past-news",
    "tens-of-millions-of-won-for-two-weeks",
];
pub(crate) const LEGACY: [(&str, &str); 2] = [
    (
        "/realestate/lotto-apartment-in-dontan",
        "/economy/lotto-apartment-in-dontan/",
    ),
    (
        "/uncategorized/highest-number-of-recalls-ever-this-year/",
        "/car/highest-number-of-recalls-ever-this-year/",
    ),
];
// Exact redirects from the previous publisher. Keep the digest of the
// observed request path, never a pattern, a query, or an external URL.
// Bound to the imported article number and its original active path.
const VERIFIED: [(usize, &str, i64, &str); 3] = [
    (
        51,
        "e2bb8e029e4d72d2887c59542b0041058b3ed95ff841e69c96a6e3a909398be6",
        85449,
        "f4ecdf7cec452563b888e50592351f8aecfd017dd6aafd2b28455bdb71783a1f",
    ),
    (
        50,
        "348b733d03168c6048142d0f16abb99af783d4e6b6df03bd7dbef97db20e37a6",
        97640,
        "05aa383dfeb05101ceb8828b208cc3fa1c62504717f528882409b7882846c94b",
    ),
    (
        116,
        "39ddfcf490c87d7fdbec30c148a42255ec58127e9a07e2e2673bc145308e4b8a",
        76625,
        "562353fb74b4500b371ad59d35dd02a69c18cae4bf3d1d38929b41faa08af94c",
    ),
];

pub(crate) fn historical(path: &str) -> Option<(i64, &'static str)> {
    if !VERIFIED.iter().any(|v| v.0 == path.len()) {
        return None;
    }
    let key = crate::store::digest(path.as_bytes());
    VERIFIED.iter().find(|v| v.1 == key).map(|v| (v.2, v.3))
}

pub(crate) async fn historical_target(
    db: &Client,
    record: (i64, &str),
    source: &str,
) -> Result<Option<String>> {
    // The request must never take priority over a current address. A draft,
    // a different import, or a withdrawn target cannot produce a redirect.
    let result = db
        .query_opt(
            "SELECT p.path FROM published p JOIN wp_imports w ON p.id=w.article_id
        WHERE p.id=$1 AND NOT EXISTS(SELECT FROM paths a WHERE a.path=$3 AND a.active)
        AND EXISTS(SELECT FROM paths a WHERE a.article_id=p.id AND a.active
                   AND encode(sha256(convert_to(a.path,'UTF8')),'hex')=$2)",
            &[&record.0, &record.1, &source],
        )
        .await?;
    Ok(result
        .map(|r| r.get::<_, String>(0))
        .filter(|p| !reserved(p) && p != source))
}

pub(crate) fn reserved(path: &str) -> bool {
    historical(path).is_some()
        || LEGACY.iter().any(|(prefix, _)| path.starts_with(prefix))
        || path
            .trim_end_matches('/')
            .strip_prefix("/entertainment/")
            .is_some_and(|slug| GONE.contains(&slug))
}
const INVALID: &str = "기존 기사 경로만 입력해 주세요. 삭제·이동 주소, 쿼리와 파일은 제외합니다.";
fn normalized(path: &str) -> Result<String> {
    let raw = path.strip_prefix('/').ok_or(INVALID)?;
    let (cat, slug) = raw
        .strip_suffix('/')
        .unwrap_or(raw)
        .split_once('/')
        .ok_or(INVALID)?;
    let clean = article_path(cat, slug).map_err(|_| INVALID)?;
    let decoded = percent_decode_str(slug)
        .decode_utf8()
        .map_err(|_| INVALID)?;
    if clean.len() > 640
        || reserved(&clean)
        || matches!(&*decoded, "feed" | "amp" | "attachment" | "embed")
        || decoded.starts_with("comment-page-")
        || !decoded
            .chars()
            .all(|c| c.is_alphanumeric() || matches!(c, '-' | '_'))
        || !decoded.nfc().eq(decoded.chars())
    {
        return Err(INVALID.into());
    }
    Ok(clean)
}

// Never keep client information, query strings, or unrecognized raw paths.
// An administrator can check a known article path (for example from Search
// Console) while counters survive. A fresh process uses a fresh salt.
const CAP: usize = 2048;
#[derive(Default, Clone, serde::Serialize)]
struct Counts {
    moved: u64,
    missing: u64,
    last: Option<String>,
}
#[derive(Default)]
struct Records {
    hits: HashMap<[u8; 32], Counts>,
    order: VecDeque<[u8; 32]>,
    missed: BTreeMap<&'static str, u64>,
    evicted: u64,
}
pub(crate) struct Tracker {
    salt: Uuid,
    records: Mutex<Records>,
}
impl Default for Tracker {
    fn default() -> Self {
        Self {
            salt: Uuid::new_v4(),
            records: Mutex::default(),
        }
    }
}
impl Tracker {
    fn key(&self, path: &str) -> [u8; 32] {
        Sha256::new()
            .chain_update(self.salt.as_bytes())
            .chain_update(path.as_bytes())
            .finalize()
            .into()
    }
    fn visits(&self, path: &str) -> Counts {
        let id = self.key(path);
        self.records
            .lock()
            .unwrap_or_else(|e| e.into_inner())
            .hits
            .get(&id)
            .cloned()
            .unwrap_or_default()
    }
    fn totals(&self) -> Value {
        let r = self.records.lock().unwrap_or_else(|e| e.into_inner());
        json!({"missingBySection":r.missed,"paths":r.hits.len(),"limit":CAP,"evicted":r.evicted})
    }
    pub(crate) fn observe(&self, p: &str, status: StatusCode) {
        if !matches!(
            status,
            StatusCode::MOVED_PERMANENTLY | StatusCode::NOT_FOUND
        ) || p.len() > 1024
        {
            return;
        }
        let first = p.split('/').nth(1).unwrap_or_default();
        let Some(name) = section(first) else { return };
        let addr;
        let source =
            if let Some(&(key, _)) = LEGACY.iter().find(|(prefix, _)| p.starts_with(prefix)) {
                key
            } else {
                let base = p.trim_end_matches('/');
                let Ok(key) = normalized(base.strip_suffix("/amp").unwrap_or(base)) else {
                    return;
                };
                addr = key;
                &addr
            };
        let id = self.key(source);
        let mut r = self.records.lock().unwrap_or_else(|e| e.into_inner());
        if !r.hits.contains_key(&id) {
            if r.order.len() >= CAP
                && let Some(expired) = r.order.pop_front()
            {
                r.hits.remove(&expired);
                r.evicted += 1;
            }
            r.order.push_back(id);
        }
        let hit = r.hits.entry(id).or_default();
        hit.last = Some(
            jiff::Timestamp::now()
                .strftime("%Y-%m-%dT%H:%M:%SZ")
                .to_string(),
        );
        if status == StatusCode::MOVED_PERMANENTLY {
            hit.moved += 1
        } else {
            hit.missing += 1;
            *r.missed.entry(name).or_default() += 1;
        }
    }
}

// The admin view must show the same destination that readers actually receive.
pub(crate) async fn fixed_target(
    db: &impl deadpool_postgres::GenericClient,
    original: &str,
) -> Result<Option<String>> {
    let row = db.query_opt(
        "SELECT p.path FROM paths a LEFT JOIN published p ON p.id=a.article_id WHERE a.path=$1 AND a.active",
        &[&original]
    ).await?;
    Ok(match row {
        None => Some(original.to_owned()),
        Some(r) => r.get::<_, Option<String>>(0).filter(|s| !reserved(s)),
    })
}

// An existing published, renamed or withdrawn address always wins. A timed
// reservation is not publicly visible until the publisher activates it.
pub(crate) async fn resolve(db: &Client, source: &str) -> Result<Option<String>> {
    let Some(row) = db
        .query_opt(
            "SELECT p.path FROM reader_redirects r
      JOIN published p ON p.id=r.article_id
      WHERE r.source=$1 AND r.enabled AND p.path<>r.source
      AND NOT EXISTS (SELECT FROM paths a WHERE a.path=r.source AND a.active)",
            &[&source],
        )
        .await?
    else {
        return Ok(None);
    };
    let target: String = row.get(0);
    Ok((!reserved(&target)).then_some(target))
}

#[derive(Deserialize, Default)]
#[serde(default, deny_unknown_fields)]
pub(crate) struct Filter {
    q: String,
    page: i64,
}
const SUMMARY:&str="SELECT r.source,r.version,r.enabled,r.changed,r.article_id,
  p.path, p.doc->>'title' AS title, EXISTS(SELECT 1 FROM paths a WHERE a.path=r.source AND a.active) AS occupied
  FROM reader_redirects r LEFT JOIN published p ON p.id=r.article_id ";
fn item(row: &tokio_postgres::Row, tracker: &Tracker) -> Value {
    let source: &str = row.get("source");
    let path: Option<&str> = row.get("path");
    let state = if !row.get::<_, bool>("enabled") {
        "disabled"
    } else if row.get::<_, bool>("occupied") {
        "occupied"
    } else if path.is_none_or(reserved) {
        "withdrawn"
    } else {
        "active"
    };
    let target = if path.is_some_and(|p| !reserved(p)) {
        json!({"id":row.get::<_,i64>("article_id"),"path":path,"title":row.get::<_,Option<&str>>("title")})
    } else {
        Value::Null
    };
    json!({"source":source,"version":row.get::<_,i32>("version"),
     "state":state,"target":target,"changed":row.get::<_,jiff::Timestamp>("changed"),
     "visits":tracker.visits(source)})
}
pub(crate) async fn report(
    State(s): State<Site>,
    Extension(actor): Extension<Actor>,
    Query(filter): Query<Filter>,
) -> Result<Json<Value>> {
    if !actor.management() {
        return Err(denied());
    }
    if filter.q.len() > 240 || !(0..=100_000).contains(&filter.page) {
        return Err("검색어와 페이지를 확인해 주세요.".into());
    }
    let page = filter.page.max(1);
    let mut db = s.pool.get().await?;
    let tx = db.transaction().await?;
    actor.current(&tx).await?;
    let total: i64 = tx
        .query_one("SELECT count(*) FROM reader_redirects", &[])
        .await?
        .get(0);
    let query = format!("{SUMMARY}ORDER BY r.changed DESC,r.id DESC LIMIT 15 OFFSET $1");
    let items = tx
        .query(query.as_str(), &[&((page - 1) * 15)])
        .await?
        .iter()
        .map(|r| item(r, &s.redirects))
        .collect::<Vec<_>>();
    let q = filter.q.trim().to_lowercase();
    let targets=tx.query("SELECT p.id,p.path,p.doc->>'title' FROM published p JOIN public_index i ON (p.id,p.live)=(i.id,i.live)
      WHERE $1::text='' OR p.id::text=$1 OR strpos(lower(p.path),$1)>0 OR
        (strpos(i.searchable,$1)>0 AND strpos(lower(p.doc->>'title'),$1)>0)
      ORDER BY i.published_at DESC,i.id DESC LIMIT 10",&[&q]).await?.into_iter()
        .filter(|r|!reserved(r.get(1))).map(|r|json!({"id":r.get::<_,i64>(0),"path":r.get::<_,&str>(1),
        "title":r.get::<_,&str>(2)})).collect::<Vec<_>>();
    let mut fixed = Vec::new();
    for (k, v) in LEGACY {
        let target = fixed_target(&tx, v).await?;
        fixed.push(json!({"prefix":k,"target":target,"original":v,"visits":s.redirects.visits(k)}));
    }
    tx.commit().await?;
    Ok(Json(
        json!({"items":items,"targets":targets,"fixed":fixed,"gone":GONE.len(),
      "total":total,"page":page,"summary":s.redirects.totals()}),
    ))
}

#[derive(Deserialize)]
#[serde(tag = "action", rename_all = "lowercase", deny_unknown_fields)]
pub(crate) enum Command {
    Inspect {
        source: String,
    },
    Save {
        source: String,
        article: i64,
        version: i32,
    },
    Disable {
        source: String,
        version: i32,
    },
}
async fn inspect(tx: &Transaction<'_>, tracker: &Tracker, key: &str) -> Result<Value> {
    let query = format!("{SUMMARY}WHERE r.source=$1");
    let rule = tx
        .query_opt(query.as_str(), &[&key])
        .await?
        .map(|row| item(&row, tracker));
    let occupied: bool = tx
        .query_one("SELECT EXISTS(SELECT FROM paths WHERE path=$1)", &[&key])
        .await?
        .get(0);
    let history=tx.query("SELECT h.version,h.enabled,h.changed,h.by_member,h.article_id
      FROM redirect_history h JOIN reader_redirects r ON r.id=h.rule_id
      WHERE r.source=$1 ORDER BY h.version DESC LIMIT 20",&[&key]).await?.iter().map(|r|
       json!({"version":r.get::<_,i32>(0),"enabled":r.get::<_,bool>(1),
       "changed":r.get::<_,jiff::Timestamp>(2),"member":r.get::<_,bool>(3),"article":r.get::<_,i64>(4)})).collect::<Vec<_>>();
    Ok(
        json!({"source":key,"occupied":occupied,"rule":rule,"history":history,"visits":tracker.visits(key)}),
    )
}

async fn change(
    tx: &Transaction<'_>,
    actor: &Actor,
    key: &str,
    id: Option<i64>,
    version: i32,
) -> Result<Value> {
    let conflict = || {
        Fault(
            StatusCode::CONFLICT,
            "이미 사용 중인 주소이거나 규칙이 변경되었습니다. 다시 확인해 주세요.",
        )
    };
    if let Some(article) = id {
        if tx
            .query_one("SELECT EXISTS(SELECT FROM paths WHERE path=$1)", &[&key])
            .await?
            .get::<_, bool>(0)
        {
            return Err(conflict());
        }
        let target=tx.query_opt("SELECT p.path FROM articles a JOIN published p USING(id) WHERE a.id=$1 FOR SHARE OF a",
            &[&article]).await?;
        if target.is_none_or(|row| reserved(row.get(0)) || row.get::<_, &str>(0) == key) {
            return Err("현재 공개 중인 기사만 선택할 수 있습니다.".into());
        }
    }
    let row=if version==0 && id.is_some(){
        tx.query_opt("INSERT INTO reader_redirects(source,article_id) VALUES($1,$2) ON CONFLICT DO NOTHING RETURNING id,version",
            &[&key,&id]).await?
    }else{
        tx.query_opt("UPDATE reader_redirects SET article_id=coalesce($2::bigint,article_id),enabled=($2::bigint IS NOT NULL),
          version=version+1,changed=clock_timestamp()
          WHERE source=$1 AND version=$3 AND (enabled IS DISTINCT FROM ($2::bigint IS NOT NULL)
          OR ($2::bigint IS NOT NULL AND article_id<>$2)) RETURNING id,version",&[&key,&id,&version]).await?
    }.ok_or_else(conflict)?;
    let rule: i64 = row.get(0);
    let rev: i32 = row.get(1);
    tx.execute(
        "INSERT INTO redirect_history(rule_id,version,article_id,enabled,changed,by_member)
        SELECT id,version,article_id,enabled,changed,$2 FROM reader_redirects WHERE id=$1",
        &[&rule, &actor.account.is_some()],
    )
    .await?;
    actor
        .log(
            tx,
            if id.is_some() {
                "redirect_save"
            } else {
                "redirect_stop"
            },
            rule,
        )
        .await?;
    let mut targets = Targets::default();
    targets.alias(key);
    targets.store(tx, "redirect", rule, rev).await?;
    Ok(json!({"version":rev,"enabled":id.is_some()}))
}

pub(crate) async fn manage(
    State(s): State<Site>,
    Extension(actor): Extension<Actor>,
    Json(cmd): Json<Command>,
) -> Result<Json<Value>> {
    if !actor.management() {
        return Err(denied());
    }
    let mut db = s.pool.get().await?;
    let tx = db.transaction().await?;
    actor.current(&tx).await?;
    let response = match cmd {
        Command::Inspect { source } => inspect(&tx, &s.redirects, &normalized(&source)?).await?,
        Command::Save {
            source,
            article,
            version,
        } => change(&tx, &actor, &normalized(&source)?, Some(article), version).await?,
        Command::Disable { source, version } => {
            change(&tx, &actor, &normalized(&source)?, None, version).await?
        }
    };
    tx.commit().await?;
    Ok(Json(response))
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn anonymous_misses_are_bounded_and_derived_only_from_supported_article_paths() {
        let m = Tracker::default();
        for p in [
            "/api/admin",
            "/news/credentials?email=private",
            "/desk/",
            "/news/a.b/",
            "/news/<svg>/",
            "/news/%2F/",
            "/news//foo/",
            "/news/..//",
        ] {
            m.observe(p, StatusCode::NOT_FOUND);
        }
        assert_eq!(m.totals()["paths"], 0);
        for n in 0..100_000 {
            m.observe(&format!("/car/legacy-{n}/"), StatusCode::NOT_FOUND)
        }
        assert_eq!(m.visits("/car/legacy-0/").missing, 0);
        assert_eq!(m.visits("/car/legacy-99999/").missing, 1);
        assert_eq!(m.totals()["paths"], CAP);
        assert_eq!(m.totals()["evicted"], 100_000 - CAP);
        assert!(!m.totals().to_string().contains("legacy-"));
        let p = normalized("/news/한글").unwrap();
        assert_eq!(normalized("/news/%ED%95%9C%EA%B8%80/").unwrap(), p);
        assert!(normalized("/news/한글/".nfd().collect::<String>().as_str()).is_err());
        assert!(normalized("/news/%E2%80%AE/").is_err());
        for &(slug, _) in LEGACY.iter() {
            assert!(normalized(slug).is_err())
        }
        for slug in GONE {
            assert!(normalized(&format!("/entertainment/{slug}/")).is_err())
        }
    }
}
