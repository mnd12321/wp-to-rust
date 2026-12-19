//! Staff authority is assigned by account UUID. The public byline is only a label.
use crate::{Fault, Result, Site, session};
use axum::{
    extract::Request,
    http::{HeaderMap, StatusCode},
    middleware::Next,
    response::{IntoResponse, Redirect, Response},
};
use deadpool_postgres::Transaction;
use serde_json::{Value, json};

pub(crate) fn denied() -> Fault {
    Fault(StatusCode::FORBIDDEN, "이 작업을 할 권한이 없습니다.")
}
pub(crate) fn login_required() -> Fault {
    Fault(StatusCode::UNAUTHORIZED, "편집실 로그인이 필요합니다.")
}

#[derive(Clone)]
pub(crate) struct Actor {
    pub(crate) account: Option<String>,
    pub(crate) epoch: i64,
    pub(crate) byline: String,
    role: String,
    own_only: bool,
    may_delete: bool,
}
impl Actor {
    pub(crate) fn service(row: &tokio_postgres::Row) -> Self {
        Self {
            account: Some(row.get("account")),
            epoch: row.get("epoch"),
            byline: row.get("byline"),
            role: row.get("role"),
            own_only: row.get("own_only"),
            may_delete: false,
        }
    }
    fn tunnel() -> Self {
        Self {
            account: None,
            epoch: 0,
            byline: String::new(),
            role: "admin".to_owned(),
            own_only: false,
            may_delete: true,
        }
    }
    pub fn scope(&self) -> Option<&str> {
        if self.own_only {
            self.account.as_deref()
        } else {
            None
        }
    }
    pub fn moderation(&self) -> bool {
        !self.own_only && matches!(self.role.as_str(), "admin" | "editor")
    }
    pub fn publish(&self) -> bool {
        self.role != "contributor"
    }
    pub fn management(&self) -> bool {
        self.role == "admin" && !self.own_only
    }

    pub(crate) fn profile(&self) -> Value {
        json!({
            "mode":if self.account.is_some(){"passkey"}else{"tunnel"},
            "id":self.account,"role":self.role,"byline":self.byline,
            "canPublish":self.publish(),"canModerate":self.moderation(),
            "ownOnly":self.own_only,"canDelete":self.may_delete,"admin":self.management()
        })
    }

    pub async fn current(&self, tx: &Transaction<'_>) -> Result<()> {
        if !tx
            .query_one("SELECT staff_current($1,$2)", &[&self.account, &self.epoch])
            .await?
            .get::<_, bool>(0)
        {
            return Err(login_required());
        }
        Ok(())
    }
    pub async fn log(&self, tx: &Transaction<'_>, action: &str, object: i64) -> Result<()> {
        if self.account.is_some() {
            tx.execute(
                "INSERT INTO staff_audit(account,action,object_id) VALUES($1::text::uuid,$2,$3)",
                &[&self.account, &action, &object],
            )
            .await?;
        }
        Ok(())
    }
    pub fn command(&self, action: &str) -> Result<()> {
        if (!self.may_delete && matches!(action, "trash" | "unpublish" | "restore"))
            || (!self.publish() && action != "save")
        {
            return Err(denied());
        }
        Ok(())
    }
    pub async fn article(&self, tx: &Transaction<'_>, id: i64) -> Result<()> {
        if let Some(key) = self.scope() {
            let ok=tx.query_opt("SELECT 1 FROM article_owners o JOIN articles a ON a.id=o.article_id
                WHERE o.article_id=$1 AND o.account=$2::text::uuid AND ($3 OR (a.live IS NULL AND a.planned IS NULL AND NOT a.in_trash))",
                &[&id,&key,&self.publish()]).await?;
            if ok.is_none() {
                return Err(Fault::not_found());
            }
        }
        Ok(())
    }
    pub async fn images(&self, tx: &Transaction<'_>, ids: &[i64]) -> Result<()> {
        if ids.is_empty() {
            return Ok(());
        }
        if let Some(key) = self.scope() {
            let count:i64=tx.query_one("SELECT count(*) FROM media m WHERE id=ANY($1) AND
                (m.wp_source OR EXISTS (SELECT FROM media_owners WHERE media_id=m.id AND account=$2::text::uuid)
                 OR EXISTS (SELECT FROM public_assets WHERE media_id=m.id))",&[&ids,&key]).await?.get(0);
            if count != ids.len() as i64 {
                return Err(Fault::not_found());
            }
        }
        Ok(())
    }
}
pub(crate) async fn origin(s: &Site) -> Result<Option<String>> {
    let row=s.pool.get().await?.query_opt(
        "SELECT origin FROM staff_control WHERE singleton AND (origin IS NOT NULL OR NOT EXISTS(SELECT FROM staff_accounts))",
        &[]).await?.ok_or_else(denied)?;
    Ok(row.get(0))
}
pub(crate) async fn identity(s: &Site, headers: &HeaderMap) -> Result<Actor> {
    let Some(site) = origin(s).await? else {
        return Ok(Actor::tunnel());
    };
    let (id, epoch) = session::authenticated(s, headers, &site)?;
    let db = s.pool.get().await?;
    let row = db
        .query_opt(
            "SELECT byline,role,(own_only OR role IN ('author','contributor')),may_delete
         FROM staff_accounts WHERE id=$1::text::uuid AND epoch=$2 AND active",
            &[&id, &epoch],
        )
        .await?
        .ok_or_else(login_required)?;
    Ok(Actor {
        account: Some(id),
        epoch,
        byline: row.get(0),
        role: row.get(1),
        own_only: row.get(2),
        may_delete: row.get(3),
    })
}

// Login and registered public forms are the only exceptions under /api.
// Never use a claimed identity from a browser or proxy header.
pub(crate) async fn route(s: &Site, mut req: Request, next: Next) -> Result<Response> {
    if crate::abilities::path(req.uri().path()) {
        return crate::abilities::serve(s, req).await;
    }
    if req.uri().path().starts_with("/wp-json/wp/v2/") {
        crate::automation::identify(s, &mut req).await?;
        return Ok(next.run(req).await);
    }
    let path = req.uri().path();
    if matches!(
        path,
        "/desk/sign-in"
            | "/api/session/start"
            | "/api/session/finish"
            | "/api/contact-test"
            | "/api/reader/contact"
            | "/api/reader/comments"
    ) || !(path == "/desk"
        || ["/desk/", "/api/", "/preview/"]
            .iter()
            .any(|prefix| path.starts_with(prefix)))
    {
        return Ok(next.run(req).await);
    }
    let actor = match identity(s, req.headers()).await {
        Err(err)
            if err.0 == StatusCode::UNAUTHORIZED
                && (path == "/desk" || path.starts_with("/desk/")) =>
        {
            let dest = match origin(s).await?.as_deref() {
                Some("http://localhost:4281") => "http://localhost:4281/desk/sign-in",
                Some("http://localhost:4280") => "http://localhost:4280/desk/sign-in",
                _ => return Err(denied()),
            };
            return Ok(Redirect::to(dest).into_response());
        }
        value => value?,
    };
    let observed = req
        .headers()
        .get("x-econ-actor")
        .and_then(|h| h.to_str().ok());
    let writing = !matches!(
        *req.method(),
        axum::http::Method::GET | axum::http::Method::HEAD
    );
    if actor.account.is_some()
        && (writing || observed.is_some())
        && observed != actor.account.as_deref()
    {
        return Err(login_required());
    }
    let restricted = (matches!(
        path.trim_end_matches('/'),
        "/api/comments"
            | "/desk/comments"
            | "/api/review"
            | "/desk/review"
            | "/api/delivery"
            | "/desk/delivery"
            | "/api/distribution"
            | "/desk/distribution"
            | "/api/automation"
            | "/desk/automation"
    ) || path.starts_with("/api/comments/")
        || path.starts_with("/api/delivery/")
        || path.starts_with("/api/distribution/")
        || path.starts_with("/api/automation/")
        || path.starts_with("/api/review/"))
        && !actor.moderation();
    let restricted = restricted
        || ((!actor.management())
            && (matches!(
                path.trim_end_matches('/'),
                "/desk/inquiries"
                    | "/desk/operations"
                    | "/api/operations"
                    | "/api/redirects"
                    | "/desk/redirects"
            ) || path == "/api/inquiries"
                || path.starts_with("/api/inquiries/")));
    let key = actor.account.clone();
    let result = if restricted {
        denied().into_response()
    } else {
        req.extensions_mut().insert(actor);
        next.run(req).await
    };
    if result.status() == StatusCode::FORBIDDEN && key.is_some() {
        s.pool
            .get()
            .await?
            .execute(
                "INSERT INTO staff_audit(account,action) VALUES($1::text::uuid,'denied')",
                &[&key],
            )
            .await?;
    }
    Ok(result)
}

pub(crate) async fn reservation(tx: &Transaction<'_>, id: i64, rev: i32) -> Result<bool> {
    let row = tx.query_one("SELECT (SELECT origin IS NULL FROM staff_control WHERE singleton)
         OR EXISTS (SELECT FROM version_actors v JOIN staff_accounts u ON u.id=v.account AND u.epoch=v.epoch
            WHERE v.article_id=$1 AND v.rev=$2 AND u.active AND u.role<>'contributor'
            AND (NOT u.own_only AND u.role IN ('admin','editor') OR EXISTS
               (SELECT FROM article_owners WHERE article_id=$1 AND account=u.id))
            AND staff_current(u.id::text,u.epoch))",&[&id,&rev]).await?;
    Ok(row.get::<_, Option<bool>>(0).unwrap_or(false))
}
