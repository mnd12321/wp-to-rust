//! Reconstruct the small public information section from typed, inert content.
use crate::{
    Channels, Fault, Result,
    domain::escape as e,
    edition::{self, Layout},
    render::{ORIGIN, iso},
};
use axum::{
    Json,
    response::{Html, IntoResponse, Response},
};
use deadpool_postgres::Client;
use jiff::Timestamp;
use serde::Deserialize;
use serde_json::{Value, json};
use std::{collections::BTreeMap, fmt::Write};

pub const PATHS: [&str; 6] = [
    "/about/",
    "/contact/",
    "/editorial-guidelines/",
    "/terms/",
    "/privacy/",
    "/youthpolicy/",
];
pub const FOOTER: &str = r#"<nav class="legal" aria-label="매체 안내"><a href="/privacy/">개인정보처리방침</a><a href="/contact/">문의하기</a><a href="/terms/">이용약관</a><a href="/youthpolicy/">청소년보호정책</a><a href="/editorial-guidelines/">편집 지침</a><a href="/about/">매체 소개</a></nav>"#;

pub async fn ready(db: &Client) -> Result<bool> {
    Ok(db
        .query_one("SELECT count(*)=6 FROM info_pages", &[])
        .await?
        .get(0))
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Picture {
    src: String,
    alt: String,
    width: u32,
    height: u32,
}
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Document {
    title: String,
    meta: BTreeMap<String, String>,
    image: Option<Picture>,
    events: Vec<(String, String)>,
    consent: String,
}

fn form(consent: &str, public: bool) -> String {
    let policy = crate::store::digest(consent.as_bytes());
    let (action, note, buttons) = if public {
        (
            "/api/reader/contact",
            "",
            r#"<button type="submit" id="contact-save" disabled>문의 접수</button>"#,
        )
    } else {
        (
            "/api/contact-test",
            r#"<p class="trial" id="trial">개발용입니다. 실제 개인정보를 입력하지 마세요. 입력 확인은 저장되지 않습니다. 예시 접수는 example.test 주소만 사용하며 개발 문의함에 저장됩니다. 메일은 발송되지 않습니다.</p>"#,
            r#"<button type="submit" aria-describedby="trial" disabled>입력 확인</button>
        <button type="button" id="contact-example" disabled>예시 채우기</button>
        <button type="submit" id="contact-save" aria-describedby="trial" disabled>예시 접수</button>"#,
        )
    };
    format!(
        r#"<form data-policy="{policy}" id="contact-form" action="{action}" method="post" autocomplete="off">
    {note}
    <label for="writer">이름</label><input id="writer" type="text" name="name" maxlength="100" required>
    <label for="reply">이메일</label><input id="reply" type="email" name="email" maxlength="254" required>
    <label for="question">문의 내용</label><textarea id="question" name="message" rows="6" maxlength="5000" required></textarea>
    <div class="terms" id="consent-text">{}</div>
    <label class="check"><input type="checkbox" name="consent" required aria-describedby="consent-text">개인정보 수집과 이용에 동의합니다.</label>
    <input type="text" name="website" autocomplete="off" tabindex="-1" hidden aria-label="빈칸">
    {buttons}
    <noscript>확인 기능을 사용하려면 자바스크립트를 켜 주세요.</noscript>
    <p role="status" aria-live="polite"></p></form><script defer src="/static/contact.js"></script>"#,
        e(consent)
    )
}

impl Document {
    fn content(&self, path: &str, amp: bool, public: bool) -> Result<String> {
        let mut out = String::new();
        let mut stack = Vec::new();
        let mut form_seen = false;
        let mut image_seen = false;
        for (op, tag) in &self.events {
            match op.as_str() {
                // Preserve the archived document. Only the standalone, unexpanded
                // WordPress contact marker has no reader-facing content.
                "text"
                    if path == "/contact/"
                        && tag.trim().eq_ignore_ascii_case("[rank_math_contact_info]") => {}
                "text" => out.push_str(&e(tag)),
                "br" => out.push_str("<br>"),
                "open"
                    if matches!(
                        tag.as_str(),
                        "p" | "h2"
                            | "ol"
                            | "ul"
                            | "li"
                            | "strong"
                            | "figure"
                            | "table"
                            | "tbody"
                            | "tr"
                            | "th"
                            | "td"
                            | "a"
                    ) && stack.len() < 24 =>
                {
                    if tag == "a" {
                        out.push_str(r#"<a href="/contact/">"#)
                    } else {
                        write!(out, "<{tag}>").unwrap()
                    }
                    stack.push(tag);
                }
                "close" if stack.pop() == Some(tag) => write!(out, "</{tag}>").unwrap(),
                "image" if path == "/about/" && !image_seen => {
                    image_seen = true;
                    let p = self.image.as_ref().ok_or_else(Fault::not_found)?;
                    if !p.src.starts_with("/wp-content/uploads/20")
                        || ["?", "#", "\\", "..", "\0"]
                            .iter()
                            .any(|part| p.src.contains(*part))
                        || !(1..=16384).contains(&p.width)
                        || !(1..=16384).contains(&p.height)
                    {
                        return Err(Fault::not_found());
                    }
                    let attrs = format!(
                        r#"src="{}" alt="{}" width="{}" height="{}""#,
                        e(&p.src),
                        e(&p.alt),
                        p.width,
                        p.height
                    );
                    if amp {
                        write!(out, r#"<amp-img {attrs} layout="responsive"></amp-img>"#).unwrap()
                    } else {
                        write!(out, r#"<img {attrs} decoding="async">"#).unwrap()
                    }
                }
                "contact"
                    if path == "/contact/" && !form_seen && !self.consent.trim().is_empty() =>
                {
                    form_seen = true;
                    if amp {
                        out.push_str(r#"<p><a href="/contact/">문의 양식 열기</a></p>"#);
                    } else {
                        out.push_str(&form(&self.consent, public));
                    }
                }
                _ => return Err(Fault::not_found()),
            }
        }
        if !stack.is_empty()
            || form_seen != (path == "/contact/")
            || image_seen != (path == "/about/")
        {
            return Err(Fault::not_found());
        }
        if form_seen {
            // The stored page ends with an empty paragraph after the old widget.
            out.truncate(out.trim_end_matches("<p></p>").len());
        }
        Ok(out)
    }
}

pub async fn page(
    db: &Client,
    path: &str,
    amp: bool,
    channels: Option<&Channels>,
) -> Result<Response> {
    let row = db
        .query_opt(
            "SELECT published,modified,contents,(SELECT profile FROM publisher_identity WHERE singleton),id FROM info_pages WHERE path=$1",
            &[&path],
        )
        .await?
        .ok_or_else(Fault::not_found)?;
    let published: Timestamp = row.get(0);
    let modified: Timestamp = row.get(1);
    let data: Document = serde_json::from_value(row.get(2))?;
    let publisher = row
        .get::<_, Option<serde_json::Value>>(3)
        .map(crate::publisher::parse)
        .transpose()?;
    let url = format!("{ORIGIN}{path}");
    let id: i64 = row.get(4);
    let mut head = format!(
        r#"<link rel="canonical" href="{url}"><link rel="shortlink" href="{ORIGIN}/?p={id}">"#
    );
    if !amp {
        write!(head, r#"<link rel="amphtml" href="{url}?amp=1">"#).unwrap()
    }
    for (name, value) in &data.meta {
        let key = if name.starts_with("og:") || name.starts_with("article:") {
            "property"
        } else if matches!(name.as_str(), "description" | "keywords")
            || name.starts_with("twitter:")
        {
            "name"
        } else {
            continue;
        };
        write!(head, r#"<meta {key}="{}" content="{}">"#, e(name), e(value)).unwrap();
    }
    let kind = match path {
        "/contact/" => "ContactPage",
        "/about/" => "AboutPage",
        _ => "WebPage",
    };
    let mut web = json!({"@type":kind,"@id":format!("{url}#webpage"),"url":url,"name":data.title,"inLanguage":"ko-KR",
        "datePublished":iso(published),"dateModified":iso(modified),"isPartOf":{"@id":format!("{ORIGIN}/#website")},
        "breadcrumb":{"@id":format!("{url}#breadcrumb")}});
    if let Some(d) = data.meta.get("description") {
        web["description"] = json!(d);
    }
    if let Some(p) = &data.image {
        web["primaryImageOfPage"] = json!({"@type":"ImageObject","url":format!("{ORIGIN}{}",p.src),"width":p.width,"height":p.height});
    }
    head.push_str(&edition::json_ld(
        &json!({"@context":"https://schema.org","@graph":[
        crate::search::website(publisher.as_ref()),
        {"@type":"BreadcrumbList","@id":format!("{url}#breadcrumb"),"itemListElement":[
          {"@type":"ListItem","position":1,"name":"이콘밍글","item":format!("{ORIGIN}/")},
          {"@type":"ListItem","position":2,"name":data.title,"item":url}]},web]}),
    ));
    let title = e(&data.title);
    let body = format!(
        r#"<article class="info"><nav class="trail" aria-label="현재 위치"><a href="/">이콘밍글</a><span aria-hidden="true">›</span><span>{title}</span></nav><h1>{title}</h1><div class="policy">{}</div></article>"#,
        data.content(path, amp, channels.is_some())?
    );
    Ok(Html(edition::shell(
        &data.title,
        &head,
        &body,
        Layout {
            amp,
            channels,
            indexable: true,
            publisher: publisher.as_ref(),
            info: true,
            ..Default::default()
        },
    ))
    .into_response())
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Inquiry {
    pub(crate) name: String,
    pub(crate) email: String,
    pub(crate) message: String,
    pub(crate) consent: bool,
}

/// The isolated developer endpoint has no mailer or storage handle.
pub async fn check_contact(payload: crate::reader_http::FormJson<Inquiry>) -> Result<Json<Value>> {
    let input = crate::reader_http::decode(payload)?;
    validate_contact(&input.name, &input.email, &input.message, input.consent)?;
    Ok(Json(json!({"valid": true, "saved": false, "sent": false})))
}

pub(crate) fn validate_contact(
    name: &str,
    email: &str,
    message: &str,
    consent: bool,
) -> Result<()> {
    let valid = email.is_ascii()
        && email.len() <= 254
        && !email
            .bytes()
            .any(|b| b.is_ascii_control() || b.is_ascii_whitespace())
        && email.split_once('@').is_some_and(|(user, host)| {
            (1..=64).contains(&user.len())
                && !user.starts_with('.')
                && !user.ends_with('.')
                && !user.contains("..")
                && user
                    .bytes()
                    .all(|b| b.is_ascii_alphanumeric() || b".!#$%&'*+/=?^_`{|}~-".contains(&b))
                && host.contains('.')
                && host.split('.').all(|part| {
                    (1..=63).contains(&part.len())
                        && !part.starts_with('-')
                        && !part.ends_with('-')
                        && part.bytes().all(|b| b.is_ascii_alphanumeric() || b == b'-')
                })
        });
    if !consent
        || !valid
        || name.trim().is_empty()
        || name.chars().count() > 100
        || name.chars().any(char::is_control)
        || message.trim().is_empty()
        || message.chars().count() > 5000
        || message
            .chars()
            .any(|c| c.is_control() && !matches!(c, '\n' | '\r' | '\t'))
    {
        return Err("이름, 이메일, 문의 내용과 동의 항목을 확인해 주세요.".into());
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn archived_contact_widget_is_not_visible_in_any_profile() {
        let data: Document = serde_json::from_value(json!({
            "title":"문의", "meta":{}, "image":null, "consent":"동의 안내",
            "events":[
                ["open","p"],["text","[제보] 연락 방법은 아래와 같습니다."],["close","p"],
                ["contact",""],["text","\n[rank_math_contact_info]\n"],
                ["open","p"],["close","p"]
            ]
        }))
        .unwrap();
        for amp in [false, true] {
            for public in [false, true] {
                let html = data.content("/contact/", amp, public).unwrap();
                assert!(!html.contains("rank_math_contact_info"));
                assert!(!html.contains("<p></p>"));
                assert!(html.starts_with("<p>[제보] 연락 방법은 아래와 같습니다.</p>"));
                assert_eq!(html.matches("문의 양식 열기").count(), usize::from(amp));
                assert_eq!(
                    html.matches(r#"id="contact-form""#).count(),
                    usize::from(!amp)
                );
                assert_eq!(html.contains("동의 안내"), !amp);
            }
        }
        assert!(data.content("/about/", false, true).is_err());
    }
}
