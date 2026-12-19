//! Single private process. Challenges and session handles never reach disk.
//! Every process restart invalidates both. Passkey material is public-key only.
use crate::{
    Fault, Result, Site,
    staff::{self, Actor, login_required},
    store::digest,
};
use axum::{
    Extension, Json,
    extract::State,
    http::{HeaderMap, StatusCode, header},
    response::{IntoResponse, Response},
};
use serde::Deserialize;
use serde_json::{Value, json};
use std::{
    collections::{HashMap, VecDeque},
    sync::Mutex,
    time::{Duration, Instant},
};
use webauthn_rs::prelude::{
    Passkey, PasskeyAuthentication, PasskeyRegistration, Url, Uuid, Webauthn, WebauthnBuilder,
};

const IDLE: Duration = Duration::from_secs(45 * 60);
const LIFETIME: Duration = Duration::from_secs(8 * 3600);
const WINDOW: Duration = Duration::from_secs(120);
struct Session {
    id: String,
    epoch: i64,
    opened: Instant,
    last: Instant,
}
enum Ceremony {
    Enroll(String, PasskeyRegistration),
    SignIn(PasskeyAuthentication, Vec<Passkey>),
}
struct Pending {
    id: String,
    epoch: i64,
    created: Instant,
    kind: Ceremony,
}
#[derive(Default)]
pub(crate) struct Registry {
    sessions: HashMap<String, Session>,
    tickets: HashMap<String, Pending>,
    attempts: VecDeque<(Instant, String)>,
}
impl Registry {
    fn sweep(&mut self) {
        self.tickets.retain(|_, t| t.created.elapsed() < WINDOW);
        self.sessions
            .retain(|_, t| t.opened.elapsed() < LIFETIME && t.last.elapsed() < IDLE);
        while self
            .attempts
            .front()
            .is_some_and(|(at, _)| at.elapsed().as_secs() >= 60)
        {
            self.attempts.pop_front();
        }
    }
    fn budget(&mut self, name: &str) -> Result<()> {
        self.sweep();
        if self.tickets.len() >= 128
            || self.attempts.len() >= 60
            || self.attempts.iter().filter(|(_, key)| key == name).count() >= 8
        {
            return Err(Fault(
                StatusCode::TOO_MANY_REQUESTS,
                "잠시 후 다시 시도해 주세요.",
            ));
        }
        self.attempts.push_back((Instant::now(), name.to_owned()));
        Ok(())
    }
    fn open(&mut self, actor: Session) -> Result<String> {
        self.sweep();
        if self.sessions.len() >= 256 {
            return Err(Fault(
                StatusCode::SERVICE_UNAVAILABLE,
                "새 세션을 만들 수 없습니다.",
            ));
        }
        let value = random();
        self.sessions.insert(digest(value.as_bytes()), actor);
        Ok(value)
    }
}
pub(crate) type Memory = Mutex<Registry>;
fn registry(s: &Site) -> Result<std::sync::MutexGuard<'_, Registry>> {
    s.sessions.lock().map_err(|_| login_required())
}
fn random() -> String {
    format!("{}{}", Uuid::new_v4().simple(), Uuid::new_v4().simple())
}
fn strict_hex(s: &str) -> bool {
    s.len() == 64
        && s.bytes()
            .all(|b| b.is_ascii_digit() || (b'a'..=b'f').contains(&b))
}
fn failure() -> Fault {
    Fault(
        StatusCode::UNAUTHORIZED,
        "초대 코드 또는 패스키를 확인해 주세요.",
    )
}
fn binding(origin: &str, headers: &HeaderMap) -> Result<&'static str> {
    match (
        origin,
        headers.get(header::HOST).and_then(|v| v.to_str().ok()),
    ) {
        ("http://localhost:4280", Some("localhost:4280")) => Ok("__Host-econ4280"),
        ("http://localhost:4281", Some("localhost:4281")) => Ok("__Host-econ4281"),
        _ => Err(login_required()),
    }
}
fn webauthn(origin: &str, headers: &HeaderMap) -> Result<Webauthn> {
    binding(origin, headers)?;
    if headers.get(header::ORIGIN).and_then(|h| h.to_str().ok()) != Some(origin) {
        return Err(staff::denied());
    }
    let url = Url::parse(origin).map_err(|_| failure())?;
    WebauthnBuilder::new("localhost", &url)
        .map_err(|_| failure())?
        .rp_name("이콘밍글 편집실 개발판")
        .timeout(WINDOW)
        .build()
        .map_err(|_| failure())
}

fn cookie(headers: &HeaderMap, name: &str) -> Option<String> {
    let mut pairs = headers
        .get_all(header::COOKIE)
        .iter()
        .filter_map(|v| v.to_str().ok())
        .flat_map(|s| s.split(';'))
        .filter_map(|s| s.trim().split_once('='))
        .filter(|(n, _)| *n == name);
    let (_, token) = pairs.next()?;
    (pairs.next().is_none() && strict_hex(token)).then(|| digest(token.as_bytes()))
}
pub(crate) fn authenticated(s: &Site, headers: &HeaderMap, origin: &str) -> Result<(String, i64)> {
    let key = cookie(headers, binding(origin, headers)?).ok_or_else(login_required)?;
    let mut memory = registry(s)?;
    memory.sweep();
    let details = memory.sessions.get_mut(&key).ok_or_else(login_required)?;
    details.last = Instant::now();
    Ok((details.id.clone(), details.epoch))
}
fn reply(name: &str, token: &str, life: u64) -> Response {
    let value =
        format!("{name}={token}; Path=/; Max-Age={life}; HttpOnly; Secure; SameSite=Strict");
    ([(header::SET_COOKIE, value)], Json(json!({"ok":true}))).into_response()
}
pub(crate) async fn profile(Extension(actor): Extension<Actor>) -> Json<Value> {
    Json(actor.profile())
}
pub(crate) async fn logout(
    State(s): State<Site>,
    headers: HeaderMap,
    Extension(actor): Extension<Actor>,
) -> Result<Response> {
    let origin = staff::origin(&s).await?.ok_or_else(staff::denied)?;
    let name = binding(&origin, &headers)?;
    if let Some(key) = cookie(&headers, name) {
        registry(&s)?.sessions.remove(&key);
    }
    s.pool
        .get()
        .await?
        .execute(
            "INSERT INTO staff_audit(account,action) VALUES($1::text::uuid,'logout')",
            &[&actor.account],
        )
        .await?;
    Ok(reply(name, "", 0))
}
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub(crate) struct Start {
    login: String,
    invite: Option<String>,
}
async fn start_inner(s: &Site, headers: &HeaderMap, input: Start) -> Result<Value> {
    let origin = staff::origin(s).await?.ok_or_else(staff::denied)?;
    let web = webauthn(&origin, headers)?;
    let login = input.login.trim().to_ascii_lowercase();
    registry(s)?.budget(&login)?;
    if !(3..=48).contains(&login.len()) {
        return Err(failure());
    }
    let db = s.pool.get().await?;
    let row = db
        .query_opt(
            "SELECT id::text,byline,epoch FROM staff_accounts WHERE active AND login=$1",
            &[&login],
        )
        .await?
        .ok_or_else(failure)?;
    let id: String = row.get(0);
    let epoch: i64 = row.get(2);
    let mut creds = Vec::new();
    for key in db
        .query(
            "SELECT passkey FROM staff_keys WHERE account=$1::text::uuid ORDER BY added_at",
            &[&id],
        )
        .await?
    {
        creds.push(serde_json::from_value::<Passkey>(key.get(0))?);
    }
    let create = input.invite.is_some();
    let (options, kind) = if let Some(invite) = input.invite {
        if !strict_hex(&invite) || creds.len() >= 8 {
            return Err(failure());
        }
        let fingerprint = digest(invite.as_bytes());
        if !db
            .query_one(
                "SELECT staff_invitation($1,$2,$3)",
                &[&id, &epoch, &fingerprint],
            )
            .await?
            .get::<_, bool>(0)
        {
            return Err(failure());
        }
        let known = creds.iter().map(|v| v.cred_id().clone()).collect();
        let (opts, state) = web
            .start_passkey_registration(
                Uuid::parse_str(&id).map_err(|_| failure())?,
                &login,
                row.get(1),
                Some(known),
            )
            .map_err(|_| failure())?;
        (json!(opts), Ceremony::Enroll(fingerprint, state))
    } else {
        if creds.is_empty() {
            return Err(failure());
        }
        let (opts, state) = web
            .start_passkey_authentication(&creds)
            .map_err(|_| failure())?;
        (json!(opts), Ceremony::SignIn(state, creds))
    };
    let ticket = random();
    registry(s)?.tickets.insert(
        digest(ticket.as_bytes()),
        Pending {
            id,
            epoch,
            created: Instant::now(),
            kind,
        },
    );
    Ok(json!({"ticket":ticket,"options":options["publicKey"],"enroll":create}))
}
async fn failed(s: &Site) -> Result<()> {
    s.pool
        .get()
        .await?
        .execute(
            "INSERT INTO staff_audit(action) VALUES('login_failed')",
            &[],
        )
        .await?;
    Ok(())
}
pub(crate) async fn start(
    State(s): State<Site>,
    headers: HeaderMap,
    Json(input): Json<Start>,
) -> Result<Json<Value>> {
    let result = start_inner(&s, &headers, input).await;
    if result
        .as_ref()
        .is_err_and(|e| e.0 == StatusCode::UNAUTHORIZED)
    {
        failed(&s).await?;
    }
    result.map(Json)
}
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub(crate) struct Finish {
    ticket: String,
    credential: Value,
}

async fn finish_inner(s: &Site, headers: &HeaderMap, input: Finish) -> Result<Response> {
    let origin = staff::origin(s).await?.ok_or_else(staff::denied)?;
    let web = webauthn(&origin, headers)?;
    let name = binding(&origin, headers)?;
    let Pending {
        id, epoch, kind, ..
    } = {
        let mut memory = registry(s)?;
        memory.sweep();
        let Some(pending) = memory.tickets.remove(&digest(input.ticket.as_bytes())) else {
            memory.budget("!invalid-ticket")?;
            return Err(failure());
        };
        pending
    };
    let mut db = s.pool.get().await?;
    let tx = db.transaction().await?;
    if !tx
        .query_one("SELECT staff_current($1,$2)", &[&id, &epoch])
        .await?
        .get::<_, bool>(0)
    {
        return Err(failure());
    }
    let action = match kind {
        Ceremony::Enroll(token, state) => {
            let reg = serde_json::from_value(input.credential).map_err(|_| failure())?;
            let key = web
                .finish_passkey_registration(&reg, &state)
                .map_err(|_| failure())?;
            let hash = digest(key.cred_id().as_ref());
            if !tx
                .query_one(
                    "SELECT staff_enroll($1,$2,$3,$4,$5)",
                    &[&id, &epoch, &token, &hash, &json!(key)],
                )
                .await?
                .get::<_, bool>(0)
            {
                return Err(failure());
            }
            "enrolled"
        }
        Ceremony::SignIn(state, mut before) => {
            let proof = serde_json::from_value(input.credential).map_err(|_| failure())?;
            let auth = web
                .finish_passkey_authentication(&proof, &state)
                .map_err(|_| failure())?;
            if !auth.user_verified() {
                return Err(failure());
            }
            let hash = digest(auth.cred_id().as_ref());
            let key = before
                .iter_mut()
                .find(|k| k.cred_id() == auth.cred_id())
                .ok_or_else(failure)?;
            let original = json!(&key);
            key.update_credential(&auth).ok_or_else(failure)?;
            if !tx
                .query_one(
                    "SELECT staff_counter($1,$2,$3,$4)",
                    &[&hash, &id, &json!(key), &original],
                )
                .await?
                .get::<_, bool>(0)
            {
                return Err(failure());
            }
            "login"
        }
    };
    tx.execute(
        "INSERT INTO staff_audit(action,account) VALUES($1,$2::text::uuid)",
        &[&action, &id],
    )
    .await?;
    tx.commit().await?;
    let mut memory = registry(s)?;
    if let Some(previous) = cookie(headers, name) {
        memory.sessions.remove(&previous);
    }
    let now = Instant::now();
    let token = memory.open(Session {
        id,
        epoch,
        opened: now,
        last: now,
    })?;
    Ok(reply(name, &token, LIFETIME.as_secs()))
}
pub(crate) async fn finish(
    State(s): State<Site>,
    headers: HeaderMap,
    Json(input): Json<Finish>,
) -> Result<Response> {
    let result = finish_inner(&s, &headers, input).await;
    if result
        .as_ref()
        .is_err_and(|e| e.0 == StatusCode::UNAUTHORIZED)
    {
        failed(&s).await?;
    }
    result
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn sessions_are_short_lived_and_opaque() {
        let mut data = Registry::default();
        for (age, idle) in [(LIFETIME, Duration::ZERO), (IDLE, IDLE)] {
            let now = Instant::now();
            let token = data
                .open(Session {
                    id: "sample".into(),
                    epoch: 1,
                    opened: now - age,
                    last: now - idle,
                })
                .unwrap();
            assert!(!data.sessions.contains_key(&token));
            data.sweep();
            assert!(data.sessions.is_empty());
        }
        for _ in 0..8 {
            data.budget("one").unwrap();
        }
        assert_eq!(
            data.budget("one").unwrap_err().0,
            StatusCode::TOO_MANY_REQUESTS
        );
        assert!(data.budget("two").is_ok());
    }
    #[test]
    fn strict_host_cookie() {
        let mut h = HeaderMap::new();
        let v = random();
        h.insert(header::COOKIE, format!("sid={v}").parse().unwrap());
        assert_eq!(cookie(&h, "sid"), Some(digest(v.as_bytes())));
        h.insert(header::COOKIE, format!("sid={v}; sid={v}").parse().unwrap());
        assert_eq!(cookie(&h, "sid"), None);
    }
}
