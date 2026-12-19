//! Private, stateless machine requests. No browser sessions, fallback to
//! tunnel credentials, external calls or implicit WordPress authentication.
mod catalog;
mod read;
mod stocks;
mod write;
use crate::{
    Fault, Result, Site,
    automation::header,
    staff::{self, Actor},
    store,
};
use axum::{
    Json,
    body::to_bytes,
    extract::Request,
    http::{HeaderMap, Method, StatusCode, Uri},
    response::{IntoResponse, Response},
};
use deadpool_postgres::Transaction;
use serde_json::{Value, json};

const REST: &str = "/wp-json/wp-abilities/v1/";
const MCP: &str = "/wp-json/mcp/mcp-adapter-default-server";
const VERSION: &str = "2025-11-25";
const BAD: Fault = Fault(
    StatusCode::BAD_REQUEST,
    "도구 요청 형식과 입력 항목을 확인해 주세요.",
);
const AUTH: Fault = Fault(StatusCode::UNAUTHORIZED, "유효한 전용 인증이 필요합니다.");
const METHOD: Fault = Fault(
    StatusCode::METHOD_NOT_ALLOWED,
    "지원하지 않는 요청 방식입니다.",
);

pub(crate) fn path(p: &str) -> bool {
    p.trim_end_matches('/') == MCP || p.starts_with(REST) || p.starts_with(stocks::ROOT)
}
struct Access {
    actor: Actor,
    issuer: String,
    write: bool,
    publish: bool,
    stocks: bool,
}
fn digest(h: &HeaderMap) -> Result<String> {
    let key = header(h, "authorization")
        .and_then(|s| s.strip_prefix("Bearer "))
        .filter(|k| {
            k.len() == 64
                && k.bytes()
                    .all(|b| b.is_ascii_digit() || (b'a'..=b'f').contains(&b))
        })
        .ok_or(AUTH)?;
    Ok(store::digest(key.as_bytes()))
}

async fn authorize(tx: &Transaction<'_>, h: &HeaderMap, hash: &str) -> Result<Access> {
    let r = tx
        .query_opt("SELECT * FROM ability_access($1)", &[&hash])
        .await?
        .ok_or(AUTH)?;
    if header(h, "host") != r.get::<_, &str>("origin").strip_prefix("http://") {
        return Err(staff::denied());
    }
    Ok(Access {
        actor: Actor::service(&r),
        issuer: r.get("issuer"),
        write: r.get("can_write"),
        publish: r.get("can_publish"),
        stocks: r.get("stocks"),
    })
}

// Only open a transaction once the entire bounded input has arrived.
// RPC errors must leave the transaction uncommitted just like REST errors.
pub(crate) async fn serve(s: &Site, req: Request) -> Result<Response> {
    let (parts, body) = req.into_parts();
    let uri = parts.uri;
    let p = uri.path().trim_end_matches('/');
    let h = &parts.headers;
    let hash = digest(h)?;
    if p == MCP && parts.method != Method::POST {
        return Err(METHOD);
    }
    if p == MCP
        && (h.contains_key("mcp-protocol-version")
            && header(h, "mcp-protocol-version") != Some(VERSION)
            || !header(h, "accept").is_some_and(|s| {
                ["application/json", "text/event-stream"]
                    .iter()
                    .all(|mime| {
                        s.split(',').any(|v| {
                            v.split(';')
                                .next()
                                .unwrap_or("")
                                .trim()
                                .eq_ignore_ascii_case(mime)
                        })
                    })
            }))
    {
        return Err(BAD);
    }
    let data = if parts.method == Method::POST {
        if uri.query().is_some()
            || !header(h, "content-type").is_some_and(|ct| {
                ct.split(';')
                    .next()
                    .unwrap_or("")
                    .trim()
                    .eq_ignore_ascii_case("application/json")
            })
        {
            return Err(BAD);
        }
        let buf = to_bytes(body, 2 * 1024 * 1024)
            .await
            .map_err(|_| Fault(StatusCode::PAYLOAD_TOO_LARGE, "입력이 너무 큽니다."))?;
        Some(serde_json::from_slice::<Value>(&buf).map_err(|_| BAD)?)
    } else if parts.method == Method::GET {
        to_bytes(body, 0).await.map_err(|_| BAD)?;
        None
    } else {
        return Err(METHOD);
    };
    let mut db = s.pool.get().await?;
    let tx = db.transaction().await?;
    tx.batch_execute("SET LOCAL lock_timeout='5s';SET LOCAL statement_timeout='12s'")
        .await?;
    let a = authorize(&tx, h, &hash).await?;
    let result = if p.starts_with(stocks::ROOT) {
        if data.is_some() {
            return Err(METHOD);
        }
        Json(stocks::query(&tx, &a, &uri).await?).into_response()
    } else if p == MCP {
        let (reply, success) = rpc(&tx, &a, data.ok_or(BAD)?).await?;
        if !success {
            return Ok(reply);
        }
        reply
    } else {
        rest(&tx, &a, &uri, h, data).await?
    };
    // Expiry can occur while waiting for a concurrent writer or rendering.
    if authorize(&tx, h, &hash).await?.issuer != a.issuer {
        return Err(AUTH);
    }
    tx.commit().await?;
    Ok(result)
}

fn read_input(uri: &Uri) -> Result<Value> {
    let Some(raw) = uri.query() else {
        return Ok(json!({}));
    };
    if raw.len() > 12288 {
        return Err(BAD);
    }
    let mut params = url::form_urlencoded::parse(raw.as_bytes());
    let (key, value) = params.next().ok_or(BAD)?;
    if key != "input" || params.next().is_some() {
        return Err(BAD);
    }
    serde_json::from_str(&value).map_err(|_| BAD)
}
async fn rest(
    tx: &Transaction<'_>,
    a: &Access,
    uri: &Uri,
    h: &HeaderMap,
    data: Option<Value>,
) -> Result<Response> {
    let path = uri
        .path()
        .trim_end_matches('/')
        .strip_prefix(REST)
        .ok_or_else(Fault::not_found)?;
    if path == "abilities" {
        if data.is_some() {
            return Err(METHOD);
        }
        return Ok(Json(catalog::all(a, false)).into_response());
    }
    let name = path
        .strip_prefix("abilities/")
        .unwrap_or(path)
        .strip_prefix("mcp/")
        .ok_or_else(Fault::not_found)?;
    let Some(action) = name.strip_suffix("/run") else {
        if data.is_some() {
            return Err(METHOD);
        }
        if !catalog::known(name) || (catalog::mutation(name) && !a.write) {
            return Err(Fault::not_found());
        }
        return Ok(Json(catalog::entry(a, name, false)).into_response());
    };
    if !catalog::known(action) {
        return Err(Fault::not_found());
    }
    if data.is_some() != catalog::mutation(action) {
        return Err(METHOD);
    }
    let args = match data {
        Some(mut v) => {
            if v.as_object().map(|m| m.len()) != Some(1) || v.get("input").is_none() {
                return Err(BAD);
            }
            v["input"].take()
        }
        None => read_input(uri)?,
    };
    Ok(Json(run(tx, a, action, args, Some(h)).await?).into_response())
}
async fn run(
    tx: &Transaction<'_>,
    a: &Access,
    name: &str,
    args: Value,
    h: Option<&HeaderMap>,
) -> Result<Value> {
    if !args
        .as_object()
        .is_some_and(|obj| obj.values().all(|v| !v.is_null()))
    {
        return Err(BAD);
    }
    if catalog::mutation(name) {
        if !a.write {
            return Err(staff::denied());
        }
        write::apply(tx, a, name, args, h).await
    } else {
        read::execute(tx, a, name, args).await
    }
}

fn json_error(id: &Value, code: i32, message: &str) -> (Response, bool) {
    (
        Json(json!({"jsonrpc":"2.0","id":id,"error":{"code":code,"message":message}}))
            .into_response(),
        false,
    )
}
async fn rpc(tx: &Transaction<'_>, a: &Access, mut v: Value) -> Result<(Response, bool)> {
    if v["jsonrpc"] != "2.0"
        || !v["method"].is_string()
        || v.get("id")
            .is_some_and(|id| !id.is_string() && !id.is_number())
    {
        return Ok(json_error(&Value::Null, -32600, "Invalid Request"));
    }
    let mut params = v
        .get_mut("params")
        .map(Value::take)
        .unwrap_or_else(|| json!({}));
    let method = v["method"].as_str().ok_or(BAD)?;
    let Some(id) = v.get("id") else {
        // A notification must never execute tools or modify a draft.
        if !method.starts_with("notifications/") {
            return Err(BAD);
        }
        return Ok((StatusCode::ACCEPTED.into_response(), true));
    };
    if !params.is_object() {
        return Ok(json_error(id, -32602, "Invalid params"));
    }
    let mut success = true;
    let result = match method {
        "initialize" => {
            if !params["protocolVersion"].is_string()
                || !params["clientInfo"].is_object()
                || !params["capabilities"].is_object()
            {
                return Ok(json_error(id, -32602, "Invalid params"));
            }
            json!({"protocolVersion":VERSION,"capabilities":{"tools":{"listChanged":false}},
                   "serverInfo":{"name":"econmingle-newsroom","version":env!("CARGO_PKG_VERSION")}})
        }
        "ping" => json!({}),
        "tools/list" => json!({"tools":catalog::all(a,true)}),
        "tools/call" => {
            let args = params
                .get_mut("arguments")
                .map(Value::take)
                .unwrap_or_else(|| json!({}));
            let Some(name) = params["name"]
                .as_str()
                .and_then(|n| n.strip_prefix("mcp-"))
                .filter(|n| catalog::known(n))
            else {
                return Ok(json_error(id, -32602, "Unknown tool"));
            };
            match run(tx, a, name, args, None).await {
                Ok(out) => {
                    json!({"content":[{"type":"text","text":out.to_string()}],"structuredContent":out,"isError":false})
                }
                Err(e) => {
                    success = false;
                    json!({"content":[{"type":"text","text":e.1}],"isError":true})
                }
            }
        }
        _ => return Ok(json_error(id, -32601, "Method not found")),
    };
    Ok((
        Json(json!({"jsonrpc":"2.0","id":id,"result":result})).into_response(),
        success,
    ))
}
