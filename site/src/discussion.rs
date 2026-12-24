//! Approved reader comments are separate from editor history and outgoing feeds.
use crate::{
    Fault, Result, Site,
    domain::escape as e,
    render::{Story, date, iso},
};
use axum::{
    Json,
    extract::{Path, Query, State},
    http::StatusCode,
};
use deadpool_postgres::Client;
use jiff::Timestamp;
use serde::{Deserialize, Serialize};
use serde_json::{Value, json};
use std::fmt::Write;

#[derive(Serialize)]
struct Reply {
    id: i64,
    parent: i64,
    depth: i32,
    author: String,
    content: String,
    posted: String,
    date: String,
}

#[derive(Serialize)]
pub struct Discussion {
    pub total: i64,
    accepting: bool,
    page: i64,
    pages: i64,
    more: bool,
    items: Vec<Reply>,
}

pub async fn load(
    db: &Client,
    article: i64,
    number: Option<i64>,
    offset: Option<i64>,
) -> Result<Discussion> {
    let limit = if offset.is_some() { 5_i64 } else { 10 };
    let start = offset.or_else(|| number.map(|p| (p - 1) * limit));
    // Each page counts top-level comments. Replies stay with the root on every page.
    let query=db.prepare_cached(r#"
      WITH visible AS MATERIALIZED (SELECT * FROM visible_comments WHERE article_id=$1),
      counts AS (SELECT count(*) total,count(*) FILTER(WHERE parent IS NULL) roots FROM visible),
      batch AS (
        SELECT id,posted FROM visible WHERE parent IS NULL
        ORDER BY CASE WHEN $4 THEN posted END DESC,CASE WHEN $4 THEN id END DESC,posted,id
        OFFSET coalesce($2,(SELECT greatest(roots-1,0)/$3*$3 FROM counts)) LIMIT $3
      )
      SELECT coalesce(d.accepting,true) accepting,n.total,n.roots,c.id,c.parent,c.depth,c.author,c.content,c.posted
        FROM articles a CROSS JOIN counts n LEFT JOIN discussion_settings d ON d.article_id=a.id
        LEFT JOIN batch b ON true LEFT JOIN visible c ON b.id=c.root_id
        WHERE a.id=$1 AND a.live IS NOT NULL AND NOT a.in_trash AND a.published_at<=statement_timestamp()
        ORDER BY CASE WHEN $4 THEN b.posted END DESC,CASE WHEN $4 THEN b.id END DESC,b.posted,b.id,c.posted,c.id
    "#).await?;
    let rows = db
        .query(&query, &[&article, &start, &limit, &offset.is_some()])
        .await?;
    let meta = rows.first().ok_or_else(Fault::not_found)?;
    let roots = meta.get::<_, i64>("roots");
    let pages = ((roots + limit - 1) / limit).max(1);
    let page = number.unwrap_or(pages);
    if page < 1 || page > pages {
        return Err(Fault::not_found());
    }
    let accepting = meta.get("accepting");
    let total = meta.get("total");
    let mut items = Vec::new();
    for row in rows {
        let Some(id) = row.get::<_, Option<i64>>("id") else {
            continue;
        };
        let time = row.get::<_, Timestamp>("posted");
        let name = row.get::<_, String>("author");
        items.push(Reply {
            id,
            parent: row.get::<_, Option<i64>>("parent").unwrap_or(0),
            depth: row.get("depth"),
            author: if name.trim().is_empty() {
                "익명".into()
            } else {
                name
            },
            content: row.get("content"),
            posted: iso(time),
            date: date(time),
        });
    }
    Ok(Discussion {
        total,
        accepting,
        page,
        pages,
        more: offset.is_some_and(|s| s + limit < roots),
        items,
    })
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Window {
    article: i64,
    #[serde(default)]
    offset: i64,
}

pub async fn window(State(s): State<Site>, Query(w): Query<Window>) -> Result<Json<Discussion>> {
    if !(0..=1_000_000).contains(&w.offset) {
        return Err(Fault::not_found());
    }
    let db = s.pool.get().await?;
    Ok(Json(load(&db, w.article, None, Some(w.offset)).await?))
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Submission {
    pub(crate) article: i64,
    pub(crate) parent: i64,
    content: String,
    pub(crate) request: String,
    #[serde(default)]
    pub(crate) website: String,
}

impl Submission {
    pub(crate) fn validated_text(&self) -> Result<&str> {
        let text = self.content.trim();
        if !self.website.is_empty()
            || self.parent < 0
            || text.len() > 300
            || !text.chars().any(char::is_alphanumeric)
            || text
                .chars()
                .any(|c| c.is_control() && !matches!(c, '\n' | '\t'))
        {
            return Err("글자나 숫자를 포함해 300바이트 안으로 작성해 주세요.".into());
        }
        Ok(text)
    }
}

pub async fn submit(
    State(s): State<Site>,
    payload: crate::reader_http::FormJson<Submission>,
) -> Result<(StatusCode, Json<Value>)> {
    let input = crate::reader_http::decode(payload)?;
    let id = uuid::Uuid::parse_str(&input.request)
        .map_err(|_| "요청 번호를 확인해 주세요.")?
        .to_string();
    let text = input.validated_text()?;
    let suspect = ["http://", "https://", "www."]
        .iter()
        .any(|prefix| text.to_lowercase().contains(prefix));
    let parent = (input.parent != 0).then_some(input.parent);
    let mut db = s.pool.get().await?;
    let tx = db.transaction().await?;
    if tx.query_one(r#"SELECT $1::text ~* '[a-z0-9_.+-]+@[a-z0-9.-]+[.][a-z]{2,}|(^|[^0-9])01[016789][ .-]?[0-9]{3,4}[ .-]?[0-9]{4}($|[^0-9])|(^|[^0-9])([0-9]{1,3}[.]){3}[0-9]{1,3}($|[^0-9])'"#,&[&text]).await?.get::<_,bool>(0){
       return Err("개인 연락처를 지운 뒤 등록해 주세요.".into());
    }
    let ok = || (StatusCode::ACCEPTED, Json(json!({"accepted":true})));
    tx.execute(
        "SELECT pg_advisory_xact_lock(hashtextextended($1,1))",
        &[&id],
    )
    .await?;
    if let Some(row)=tx.query_opt("SELECT article_id=$1 AND parent IS NOT DISTINCT FROM $2 AND content=$3 FROM reader_comments WHERE receipt=$4::text::uuid",
        &[&input.article,&parent,&text,&id]).await?{
        return if row.get(0){Ok(ok())}else{Err(Fault::conflict())}
    }
    let article = tx
        .query_opt(
            "SELECT coalesce(d.accepting,true) FROM articles a
        LEFT JOIN discussion_settings d ON d.article_id=a.id
        WHERE a.id=$1 AND a.live IS NOT NULL AND NOT a.in_trash AND a.published_at<=statement_timestamp() FOR SHARE OF a",
            &[&input.article],
        )
        .await?
        .ok_or_else(Fault::not_found)?;
    if !article.get::<_, bool>(0) {
        return Err(Fault(
            StatusCode::FORBIDDEN,
            "댓글 작성이 종료된 기사입니다.",
        ));
    }
    if let Some(p) = parent
        && tx
            .query_opt(
                "SELECT id FROM visible_comments WHERE article_id=$1 AND id=$2 AND depth<3",
                &[&input.article, &p],
            )
            .await?
            .is_none()
    {
        return Err("답글을 달 수 없는 댓글입니다.".into());
    }
    tx.execute(
        "SELECT pg_advisory_xact_lock(hashtextextended($1::bigint::text,2))",
        &[&input.article],
    )
    .await?;
    let recent=tx.query_one("SELECT count(*) FROM reader_comments WHERE article_id=$1 AND receipt IS NOT NULL AND posted>now()-interval '1 minute'",&[&input.article]).await?;
    if recent.get::<_, i64>(0) >= 100 {
        return Err(Fault(
            StatusCode::TOO_MANY_REQUESTS,
            "잠시 후 다시 시도해 주세요.",
        ));
    }
    tx.execute(
        "INSERT INTO reader_comments(article_id,parent,content,receipt,suspect)
                VALUES($1,$2,$3,$4::text::uuid,$5)",
        &[&input.article, &parent, &text, &id, &suspect],
    )
    .await?;
    tx.commit().await?;
    Ok(ok())
}

#[derive(Deserialize, Default)]
#[serde(default, deny_unknown_fields)]
pub struct Filters {
    status: String,
    page: i64,
    q: String,
}
pub async fn queue(State(s): State<Site>, Query(f): Query<Filters>) -> Result<Json<Value>> {
    if !matches!(
        f.status.as_str(),
        "" | "pending" | "approved" | "spam" | "trash"
    ) || f.q.chars().count() > 150
    {
        return Err("검색 조건을 확인해 주세요.".into());
    }
    let status = if f.status.is_empty() {
        "pending"
    } else {
        &f.status
    };
    let data=s.pool.get().await?.query_one(r#"
      WITH matched AS MATERIALIZED (
         SELECT id,posted FROM reader_comments WHERE status=$1 AND ($2='' OR content ILIKE $2 OR author ILIKE $2)
      ), selection AS (SELECT * FROM matched ORDER BY posted DESC,id DESC LIMIT 24 OFFSET $3)
      SELECT jsonb_build_object('total',(SELECT count(*) FROM matched),
       'counts',(SELECT coalesce(jsonb_object_agg(status,n),'{}') FROM
          (SELECT status,count(*) n FROM reader_comments GROUP BY status) z),
       'items',coalesce((SELECT jsonb_agg(jsonb_build_object(
        'id',c.id,'parent',c.parent,'author',c.author,'content',c.content,'posted',c.posted,
        'status',c.status,'suspect',c.suspect,'version',c.version,'path',a.live_path,'article',a.id,
        'title',h.title,'visible',v.id IS NOT NULL) ORDER BY c.posted DESC,c.id DESC)
        FROM selection b JOIN reader_comments c USING(id) JOIN articles a ON c.article_id=a.id
        JOIN desk_heads h ON h.id=a.id LEFT JOIN visible_comments v ON v.id=c.id),'[]'))
    "#,&[&status,&crate::pages::contains_text(f.q.trim()),&((f.page.clamp(1,100000)-1)*24)]).await?;
    Ok(Json(data.get(0)))
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Action {
    action: String,
    version: i32,
}
pub async fn moderate(
    State(s): State<Site>,
    axum::Extension(actor): axum::Extension<crate::staff::Actor>,
    Path(id): Path<i64>,
    Json(cmd): Json<Action>,
) -> Result<Json<Value>> {
    let mut db = s.pool.get().await?;
    let tx = db.transaction().await?;
    actor.current(&tx).await?;
    if !actor.moderation() {
        return Err(crate::staff::denied());
    }
    actor.log(&tx, "moderation", id).await?;
    let row = tx
        .query_opt(
            "SELECT status,previous,version,article_id FROM reader_comments WHERE id=$1 FOR UPDATE",
            &[&id],
        )
        .await?
        .ok_or_else(Fault::not_found)?;
    if cmd.version != row.get::<_, i32>(2) {
        return Err(Fault::conflict());
    }
    let before = row.get::<_, &str>(0);
    let change = match (before, cmd.action.as_str()) {
        ("pending", "approve") => ("approved", None),
        ("approved", "pending") => ("pending", None),
        ("approved" | "pending", op @ ("spam" | "trash")) => (op, Some(before)),
        ("spam" | "trash", "restore") => (row.get::<_, &str>(1), None),
        _ => return Err("변경할 수 없는 상태입니다.".into()),
    };
    let mut targets = crate::delivery::Targets::default();
    let article: i64 = row.get(3);
    if before == "approved" {
        targets.article(&tx, article, false).await?;
    }
    tx.execute(
        "UPDATE reader_comments SET status=$2,previous=$3,version=version+1 WHERE id=$1",
        &[&id, &change.0, &change.1],
    )
    .await?;
    if change.0 == "approved" {
        targets.article(&tx, article, false).await?;
    }
    targets.store(&tx, "comment", id, cmd.version + 1).await?;
    tx.execute(
        "INSERT INTO comment_actions(comment_id,version,old_status,new_status) VALUES($1,$2,$3,$4)",
        &[&id, &(cmd.version + 1), &before, &change.0],
    )
    .await?;
    tx.commit().await?;
    Ok(Json(
        json!({"status":change.0,"id":id,"version":cmd.version+1}),
    ))
}

impl Discussion {
    fn lines(&self, parent: i64, amp: bool, output: &mut String) {
        for item in self.items.iter().filter(|c| c.parent == parent) {
            let id = item.id;
            // Preserve the theme's Comment microdata on the actual visible text.
            // Replies are properties of their parent, not separate forum posts.
            let link = if parent == 0 {
                ""
            } else {
                r#" itemprop="comment""#
            };
            write!(output,r##"<li id="comment-{id}" class="response"{link} itemscope itemtype="https://schema.org/Comment"><div class="response-by"><span itemprop="author" itemscope itemtype="https://schema.org/Person"><strong itemprop="name">{}</strong></span><a href="#comment-{id}"><time itemprop="datePublished" datetime="{}">{}</time></a></div><p itemprop="text">{}</p>"##,
                e(&item.author),item.posted,e(&item.date),e(&item.content)).unwrap();
            if self.accepting && !amp && item.depth < 3 {
                write!(
                    output,
                    r#"<button type="button" class="respond" data-parent="{id}">답글</button>"#
                )
                .unwrap();
            }
            if self.items.iter().any(|c| c.parent == id) {
                output.push_str("<ol>");
                self.lines(id, amp, output);
                output.push_str("</ol>");
            }
            output.push_str("</li>");
        }
    }
    pub fn html(&self, s: &Story, amp: bool) -> String {
        let path = e(&s.path);
        let mut html = format!(
            r#"<section class="discussion" id="comments" aria-labelledby="thread-title" data-article="{}"><div class="thread-head"><h2 id="thread-title">댓글 <span>{}</span></h2>"#,
            s.id, self.total
        );
        if !amp {
            html.push_str(r#"<button type="button" id="ssb-share-btn"><svg viewBox="0 0 20 20" width="18" height="18" fill="none" stroke="currentColor" stroke-width="1.5" aria-hidden="true"><path d="M10 13V2m-4 4 4-4 4 4M5 9H3v9h14V9h-2"/></svg>공유</button>"#);
        }
        html.push_str("</div>");
        if self.accepting {
            if amp {
                write!(
                    &mut html,
                    r#"<a href="{path}#respond" class="respond">댓글 쓰기</a>"#
                )
                .unwrap();
            } else {
                html.push_str(r#"<div id="respond"><form id="response-form" method="post" action="/api/reader/comments">
                <div class="reply-to" hidden><span></span><button type="button">답글 취소</button></div>
                <label for="reader-response">익명으로 댓글 남기기</label>
                <textarea placeholder="다른 독자를 존중해 주세요. 개인정보는 남기지 마세요." id="reader-response" rows="3" maxlength="300" required></textarea>
                <input type="text" name="website" tabindex="-1" autocomplete="off" hidden>
                <div class="response-action"><small>검토 후 공개됩니다.</small><span id="byte-meter">0 / 300B</span><button type="submit">등록</button></div></form>
                <p id="response-status" role="status"></p></div>"#);
            }
        } else {
            html.push_str("<p>댓글 작성이 종료됐습니다.</p>")
        }
        if self.total > 0 {
            if !amp && self.total > 5 {
                html.push_str(r#"<div class="thread-switch"><button type="button" id="thread-order" aria-pressed="false">최신순으로 보기</button></div>"#);
            }
            html.push_str(r#"<ol id="thread-list">"#);
            self.lines(0, amp, &mut html);
            html.push_str("</ol>");
            if !amp {
                html.push_str(
                    r#"<button type="button" id="thread-more" hidden>댓글 5개 더 보기</button>"#,
                )
            }
            if self.pages > 1 {
                html.push_str(r#"<nav class="thread-pages" aria-label="댓글 페이지">"#);
                for n in 1..=self.pages {
                    if n != 1 && n != self.pages && (n - self.page).abs() > 2 {
                        if n == self.page - 3 || n == self.page + 3 {
                            html.push_str("<span>…</span>")
                        }
                        continue;
                    }
                    let current = if n == self.page {
                        r#" aria-current="page""#
                    } else {
                        ""
                    };
                    let suffix = if amp { "?amp=1" } else { "" };
                    write!(
                        &mut html,
                        r#"<a href="{path}comment-page-{n}/{suffix}#comments"{current}>{n}</a>"#
                    )
                    .unwrap();
                }
                html.push_str("</nav>")
            }
        }
        html.push_str("</section>");
        html
    }
}

pub async fn jump(State(s): State<Site>, Path(id): Path<i64>) -> Result<axum::response::Redirect> {
    let row=s.pool.get().await?.query_opt(
      "SELECT a.live_path, (SELECT count(*) FROM visible_comments c WHERE c.article_id=r.article_id
         AND c.parent IS NULL AND (c.posted,c.id)<(r.posted,r.id))/10+1 page
       FROM visible_comments v JOIN reader_comments r ON r.id=v.root_id
       JOIN articles a ON a.id=v.article_id WHERE v.id=$1",&[&id]).await?.ok_or_else(Fault::not_found)?;
    let path = row.get::<_, &str>(0);
    let page = row.get::<_, i64>(1);
    if !path.starts_with('/')
        || path.starts_with("//")
        || !path
            .bytes()
            .all(|b| b.is_ascii_graphic() && !matches!(b, b'?' | b'#' | b'\\'))
    {
        return Err(Fault::not_found());
    }
    Ok(axum::response::Redirect::temporary(&format!(
        "{path}comment-page-{page}/#comment-{id}"
    )))
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn only_visible_replies_have_structured_text_once() {
        let reply = |id, parent, depth| Reply {
            id,
            parent,
            depth,
            author: "<기자> & 독자".to_string(),
            content: "제목 & 사진 <b>확인</b>".to_string(),
            posted: "2026-01-02T12:34:56+09:00".into(),
            date: "오후".into(),
        };
        let thread = Discussion {
            total: 34,
            accepting: true,
            page: 2,
            pages: 3,
            more: false,
            items: vec![
                reply(1, 0, 1),
                reply(2, 1, 2),
                reply(3, 2, 3),
                reply(4, 88, 2),
            ],
        };
        for amp in [false, true] {
            let mut dom = String::new();
            thread.lines(0, amp, &mut dom);
            for name in [
                r#"itemtype="https://schema.org/Comment""#,
                r#"itemprop="author" itemscope itemtype="https://schema.org/Person""#,
                r#"itemprop="name">&lt;기자&gt; &amp; 독자"#,
                r#"itemprop="datePublished" datetime="2026-01-02T12:34:56+09:00""#,
                r#"itemprop="text">제목 &amp; 사진 &lt;b&gt;확인&lt;/b&gt;"#,
            ] {
                assert_eq!(dom.matches(name).count(), 3, "{name}");
            }
            assert_eq!(dom.matches(r#"itemprop="comment""#).count(), 2);
            assert!(!dom.contains("comment-4") && !dom.contains("DiscussionForumPosting"));
        }
    }
}
