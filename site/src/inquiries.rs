//! Private rehearsal for the contact form. Only reserved example addresses may
//! be stored. No SMTP client, live destination, client IP or user-agent log.
use crate::{
    Fault, Result, Site, info,
    staff::{Actor, denied},
};
use axum::{
    Extension, Json,
    extract::{Path, Query, State},
    http::StatusCode,
};
use deadpool_postgres::{Pool, Transaction};
use serde::Deserialize;
use serde_json::{Value, json};

// The wire format is flat. Reject unexpected keys before validation or storage.
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub(crate) struct Submission {
    pub(crate) request: String,
    pub(crate) form: i16,
    pub(crate) policy: String,
    pub(crate) website: String,
    pub(crate) name: String,
    pub(crate) email: String,
    pub(crate) message: String,
    pub(crate) consent: bool,
}

impl Submission {
    pub(crate) fn validate_fields(&self) -> Result<()> {
        info::validate_contact(&self.name, &self.email, &self.message, self.consent)
    }

    pub(crate) fn check_rehearsal(&self) -> Result<()> {
        if self.form != 3
            || self.website.len() > 512
            || !self.email.to_ascii_lowercase().ends_with("@example.test")
        {
            return Err("개발용 문의에는 example.test 이메일 주소를 사용해 주세요.".into());
        }
        Ok(())
    }
}

async fn event(tx: &Transaction<'_>, id: i64, action: &str, actor: Option<&Actor>) -> Result<()> {
    let user = actor.and_then(|a| a.account.as_deref());
    tx.execute(
        "INSERT INTO inquiry_events(inquiry_id,action,actor) VALUES($1,$2,$3::text::uuid)",
        &[&id, &action, &user],
    )
    .await?;
    Ok(())
}

pub(crate) async fn receive(
    State(s): State<Site>,
    input: crate::reader_http::FormJson<Submission>,
) -> Result<(StatusCode, Json<Value>)> {
    let sub = crate::reader_http::decode(input)?;
    sub.validate_fields()?;
    let receipt = uuid::Uuid::parse_str(&sub.request)
        .ok()
        .filter(|id| id.get_version_num() == 4)
        .ok_or("새로고침한 뒤 다시 접수해 주세요.")?
        .to_string();
    let name = sub.name.trim();
    let email = sub.email.as_str();
    let message = sub.message.trim();
    sub.check_rehearsal()?;
    let reason = if !sub.website.trim().is_empty() {
        "trap"
    } else if message.to_ascii_lowercase().matches("://").count() >= 3 {
        "links"
    } else {
        "clear"
    };
    let ok = || {
        (
            StatusCode::ACCEPTED,
            Json(json!({"accepted":true,"sent":false,"rehearsal":true})),
        )
    };
    let mut db = s.pool.get().await?;
    let tx = db.transaction().await?;
    // Keep the short frequency check and the insert atomic, including concurrent retries.
    tx.execute("SELECT pg_advisory_xact_lock(56379231)", &[])
        .await?;
    if let Some(row) = tx
        .query_opt(
            "SELECT name=$2 AND email=$3 AND message=$4 AND policy=$5 AND risk=$6
        FROM inquiries WHERE receipt=$1::text::uuid",
            &[&receipt, &name, &email, &message, &sub.policy, &reason],
        )
        .await?
    {
        return if row.get(0) {
            Ok(ok())
        } else {
            Err(Fault::conflict())
        };
    }
    let policy: String = tx
        .query_opt(
            "SELECT contents->>'consent' FROM info_pages WHERE path='/contact/'",
            &[],
        )
        .await?
        .ok_or_else(Fault::not_found)?
        .get(0);
    if policy.is_empty() || crate::store::digest(policy.as_bytes()) != sub.policy {
        return Err(Fault(
            StatusCode::CONFLICT,
            "동의 문구가 변경됐습니다. 새로고침 후 확인해 주세요.",
        ));
    }
    if tx.query_one(r#"SELECT ($1::text||' '||$2::text) ~* '[a-z0-9_.+-]+@[a-z0-9.-]+[.][a-z]{2,}|(^|[^0-9])01[016789][ .-]?[0-9]{3,4}[ .-]?[0-9]{4}($|[^0-9])'"#,&[&name,&message]).await?.get::<_,bool>(0) {
        return Err("이름이나 본문에 개인 연락처를 넣지 마세요.".into())
    }
    if tx
        .query_one(
            "SELECT count(*) FILTER(WHERE lower(email)=lower($1))>=5 OR
        count(*) FILTER(WHERE received>=now()-interval '1 minute')>=80 FROM inquiries
        WHERE received>=now()-interval '15 minutes'",
            &[&email],
        )
        .await?
        .get::<_, bool>(0)
    {
        return Err(Fault(
            StatusCode::TOO_MANY_REQUESTS,
            "문의 요청이 많습니다. 잠시 뒤 다시 시도해 주세요.",
        ));
    }
    let id:i64=tx.query_one("INSERT INTO inquiries(receipt,form,name,email,message,policy,consent,risk,state,previous,delivery,due)
        VALUES ($1::text::uuid,3,$2,$3,$4,$5,true,$6,CASE WHEN $6='clear' THEN 'pending' ELSE 'spam' END,
        CASE WHEN $6<>'clear' THEN 'pending' END,CASE WHEN $6='clear' THEN 'queued' ELSE 'held' END,
        CASE WHEN $6='clear' THEN now() END) RETURNING id",&[&receipt,&name,&email,&message,&sub.policy,&reason]).await?.get(0);
    event(&tx, id, "receive", None).await?;
    if reason != "clear" {
        event(&tx, id, "spam", None).await?
    }
    tx.commit().await?;
    Ok(ok())
}

// One queue item per transaction. A unique mailbox row and atomic transition
// let two workers, or a crashed and restarted worker, resume without duplicates.
pub async fn capture_mail(pool: &Pool) -> Result<bool> {
    let mut db = pool.get().await?;
    let tx = db.transaction().await?;
    let Some(row) = tx
        .query_opt(
            "SELECT id,attempts FROM inquiries WHERE due<=now()
        AND rehearsal AND state<>'spam' AND delivery IN ('retry','queued') ORDER BY due,id LIMIT 1
        FOR UPDATE SKIP LOCKED",
            &[],
        )
        .await?
    else {
        return Ok(false);
    };
    let id: i64 = row.get(0);
    let n: i32 = row.get::<_, i32>(1) + 1;
    let subject = format!("이콘밍글 문의 #{id} 접수");
    let body = format!("편집실 문의함에서 접수 번호 {id}의 내용을 확인해 주세요.");
    tx.batch_execute("SAVEPOINT mock_delivery").await?;
    let queued = tx
        .execute(
            "INSERT INTO inquiry_mailbox(inquiry_id,template,subject,body)
        VALUES($1,'contact-received-v1',$2,$3) ON CONFLICT(inquiry_id) DO NOTHING",
            &[&id, &subject, &body],
        )
        .await;
    let (delivery, action) = if queued.is_ok() {
        ("captured", "captured")
    } else {
        tx.batch_execute("ROLLBACK TO SAVEPOINT mock_delivery")
            .await?;
        if n >= 4 {
            ("failed", "failed")
        } else {
            ("retry", "delayed")
        }
    };
    tx.execute("UPDATE inquiries SET delivery=$2,attempts=$3,version=version+1,
        due=CASE WHEN $2='retry' THEN now()+(interval '30 seconds' * ($3::int*$3::int)) END WHERE id=$1",&[&id,&delivery,&n]).await?;
    event(&tx, id, action, None).await?;
    tx.commit().await?;
    Ok(true)
}

#[derive(Default, Deserialize)]
#[serde(default, deny_unknown_fields)]
pub(crate) struct Filter {
    state: String,
    page: i64,
}

async fn admin(actor: &Actor, tx: &Transaction<'_>) -> Result<()> {
    if !actor.management() {
        return Err(denied());
    }
    actor.current(tx).await
}
async fn page(s: Site, actor: Actor, filter: Filter, include: bool) -> Result<Json<Value>> {
    if !(0..=100000).contains(&filter.page)
        || !matches!(filter.state.as_str(), "" | "pending" | "resolved" | "spam")
    {
        return Err("문의 목록 조건을 확인해 주세요.".into());
    }
    let offset = (filter.page.max(1) - 1) * 20;
    let mut db = s.pool.get().await?;
    let tx = db.transaction().await?;
    admin(&actor, &tx).await?;
    let result:Value=tx.query_one("WITH recent AS (
      SELECT * FROM inquiries WHERE $1='' OR state=$1 ORDER BY id DESC LIMIT 20 OFFSET $2
    ) SELECT jsonb_build_object('rehearsal',true,'total',(SELECT count(*) FROM inquiries WHERE $1='' OR state=$1),
        'counts',(SELECT coalesce(jsonb_object_agg(state,n),'{}') FROM (SELECT state,count(*) n FROM inquiries GROUP BY state) x),
        'items',coalesce((SELECT jsonb_agg(jsonb_build_object('id',id,'version',version,'state',state,'delivery',delivery,
        'risk',risk,'received',received,'attempts',attempts) || CASE WHEN $3 THEN
        jsonb_build_object('name',name,'email',email,'message',message,'policy',policy) ELSE '{}'::jsonb END
        ORDER BY id DESC) FROM recent),'[]'))",&[&filter.state,&offset,&include]).await?.get(0);
    if include {
        actor.log(&tx, "inquiry_export", offset / 20 + 1).await?
    }
    tx.commit().await?;
    Ok(Json(result))
}

pub(crate) async fn list(
    State(s): State<Site>,
    Extension(actor): Extension<Actor>,
    Query(filter): Query<Filter>,
) -> Result<Json<Value>> {
    page(s, actor, filter, false).await
}
pub(crate) async fn export(
    State(s): State<Site>,
    Extension(actor): Extension<Actor>,
    Json(filter): Json<Filter>,
) -> Result<Json<Value>> {
    page(s, actor, filter, true).await
}

pub(crate) async fn detail(
    State(s): State<Site>,
    Extension(actor): Extension<Actor>,
    Path(id): Path<i64>,
) -> Result<Json<Value>> {
    let mut db = s.pool.get().await?;
    let tx = db.transaction().await?;
    admin(&actor, &tx).await?;
    let row=tx.query_opt("SELECT jsonb_build_object('id',i.id,'version',version,'state',state,'delivery',delivery,'due',due,
        'received',i.received,'form',form,'risk',risk,'attempts',attempts,'name',name,'email',email,'message',message,'policy',policy,
        'rehearsal',i.rehearsal,'subject',m.subject,'notice',m.body,
        'history',(SELECT jsonb_agg(jsonb_build_object('time',time_at,'action',action) ORDER BY e.id DESC)
        FROM (SELECT * FROM inquiry_events WHERE inquiry_id=i.id ORDER BY id DESC LIMIT 100) e))
        FROM inquiries i LEFT JOIN inquiry_mailbox m ON m.inquiry_id=i.id WHERE i.id=$1",&[&id]).await?.ok_or_else(Fault::not_found)?;
    actor.log(&tx, "inquiry_read", id).await?;
    tx.commit().await?;
    Ok(Json(row.get(0)))
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub(crate) struct Action {
    action: String,
    version: i32,
}

pub(crate) async fn change(
    State(s): State<Site>,
    Extension(actor): Extension<Actor>,
    Path(id): Path<i64>,
    Json(input): Json<Action>,
) -> Result<Json<Value>> {
    let mut db = s.pool.get().await?;
    let tx = db.transaction().await?;
    admin(&actor, &tx).await?;
    let row = tx
        .query_opt(
            "SELECT state,previous,delivery,version FROM inquiries WHERE id=$1 FOR UPDATE",
            &[&id],
        )
        .await?
        .ok_or_else(Fault::not_found)?;
    if row.get::<_, i32>(3) != input.version {
        return Err(Fault::conflict());
    }
    let before: &str = row.get(0);
    let delivery: &str = row.get(2);
    let op = input.action.as_str();
    let (state, previous, after) = match (before, op) {
        ("pending", "resolve") => ("resolved", None, delivery),
        ("resolved", "reopen") => ("pending", None, delivery),
        ("pending" | "resolved", "spam") => (
            "spam",
            Some(before),
            if delivery == "captured" {
                "captured"
            } else {
                "held"
            },
        ),
        ("spam", "restore") => (
            row.get::<_, &str>(1),
            None,
            if delivery == "captured" {
                "captured"
            } else {
                "queued"
            },
        ),
        ("pending" | "resolved", "retry") if matches!(delivery, "retry" | "failed") => {
            (before, None, "queued")
        }
        _ => return Err(Fault::conflict()),
    };
    tx.execute(
        "UPDATE inquiries SET state=$2,previous=$3,delivery=$4,version=version+1,due=CASE
        WHEN $4='queued' THEN now() WHEN $4='retry' THEN due END WHERE id=$1",
        &[&id, &state, &previous, &after],
    )
    .await?;
    event(&tx, id, op, Some(&actor)).await?;
    actor.log(&tx, "inquiry_update", id).await?;
    tx.commit().await?;
    Ok(Json(json!({"id":id,"state":state,"delivery":after})))
}
