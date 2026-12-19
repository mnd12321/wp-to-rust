//! Typed publisher settings. No captured script, credential, CLI argument or HTTP
//! parameter can add a tag to development pages. Release proofs are stdout only.
use crate::{Fault, Result, Site, render::ORIGIN};
use axum::extract::State;
use deadpool_postgres::Client;
use serde::Deserialize;
use std::fmt::Write;

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Channels {
    analytics: String,
    container: String,
    client: String,
    slot: String,
    publisher: String,
    push: String,
    google: [String; 3],
    naver: String,
    pub ads: String,
}

fn digits(s: &str, min: usize, max: usize) -> bool {
    (min..=max).contains(&s.len()) && s.bytes().all(|b| b.is_ascii_digit())
}
fn google_id(value: &str, prefix: &str, min: usize) -> bool {
    value.strip_prefix(prefix).is_some_and(|s| {
        (min..=16).contains(&s.len())
            && s.bytes()
                .all(|c| c.is_ascii_uppercase() || c.is_ascii_digit())
    })
}
fn token(s: &str) -> bool {
    s.bytes()
        .all(|b| b.is_ascii_alphanumeric() || b == b'_' || b == b'-')
}

impl Channels {
    pub fn parse(profile: serde_json::Value) -> Result<Self> {
        let c: Self = serde_json::from_value(profile)?;
        let valid = google_id(&c.analytics, "G-", 8)
            && google_id(&c.container, "GTM-", 6)
            && c.client
                .strip_prefix("ca-pub-")
                .is_some_and(|v| digits(v, 16, 16))
            && digits(&c.slot, 6, 14)
            && digits(&c.push, 1, 16)
            && (1..=64).contains(&c.publisher.len())
            && token(&c.publisher)
            && c.google
                .iter()
                .enumerate()
                .all(|(i, k)| k.len() == 43 && token(k) && !c.google[..i].contains(k))
            && c.naver.len() == 40
            && c.naver.bytes().all(|c| c.is_ascii_hexdigit())
            && (1..65536).contains(&c.ads.len())
            && c.ads
                .bytes()
                .all(|b| b.is_ascii_alphanumeric() || b" .,_-\r\n".contains(&b))
            && c.ads.lines().any(|line| {
                let mut fields = line.split(',').map(str::trim);
                fields.next() == Some("google.com")
                    && fields.next() == c.client.strip_prefix("ca-")
                    && fields.next() == Some("DIRECT")
            });
        if !valid {
            return Err("매체 설정을 검증하지 못했습니다.".into());
        }
        Ok(c)
    }

    pub async fn load(db: &Client) -> Result<Self> {
        let r = db
            .query_opt("SELECT profile FROM channel_config WHERE singleton", &[])
            .await?
            .ok_or_else(Fault::not_found)?;
        Self::parse(r.get(0))
    }

    pub fn head(&self, amp: bool) -> String {
        let mut tags = String::new();
        for key in &self.google {
            write!(
                tags,
                r#"<meta name="google-site-verification" content="{key}">"#
            )
            .unwrap();
        }
        write!(
            tags,
            r#"<meta name="naver-site-verification" content="{}">"#,
            self.naver
        )
        .unwrap();
        if amp {
            tags.push_str(r#"<script async custom-element="amp-ad" src="https://cdn.ampproject.org/v0/amp-ad-0.1.js"></script>"#);
        } else {
            tags.push_str(&r#"<script async src="https://www.googletagmanager.com/gtag/js?id=$GA"></script>
<script>window.dataLayer=window.dataLayer||[];function gtag(){dataLayer.push(arguments)}gtag('js',new Date());gtag('config','$GA');</script>
<script>window.dataLayer.push({'gtm.start':Date.now(),event:'gtm.js'});</script>
<script async src="https://www.googletagmanager.com/gtm.js?id=$GTM"></script>
<script async crossorigin="anonymous" src="https://pagead2.googlesyndication.com/pagead/js/adsbygoogle.js?client=$CLIENT"></script>
<script>window._taboola=window._taboola||[];window._taboola.push({article:'auto'});</script>
<script async id="tb_loader_script" src="https://cdn.taboola.com/libtrc/$PUB/loader.js"></script>
<script defer src="https://cdn.taboola.com/webpush/publishers/$PUSH/taboola-push-sdk.js"></script>"#
             .replace("$GA",&self.analytics).replace("$GTM",&self.container).replace("$CLIENT",&self.client)
             .replace("$PUB",&self.publisher).replace("$PUSH",&self.push));
        }
        tags
    }

    pub fn fallback(&self) -> String {
        format!(
            r#"<noscript><iframe title="Google Tag Manager" src="https://www.googletagmanager.com/ns.html?id={}" height="0" width="0" hidden></iframe></noscript>"#,
            self.container
        )
    }

    pub fn ad(&self, amp: bool) -> String {
        let client = &self.client;
        let slot = &self.slot;
        if amp {
            format!(
                r#"<div class="amp-slot"><amp-ad width="336" height="280" layout="responsive" type="adsense" data-ad-client="{client}" data-ad-slot="{slot}"></amp-ad></div>"#
            )
        } else {
            format!(
                r#"<div class="ad-slot"><ins class="adsbygoogle" style="display:block" data-ad-client="{client}" data-ad-slot="{slot}" data-ad-format="auto" data-full-width-responsive="true"></ins><script>(window.adsbygoogle=window.adsbygoogle||[]).push({{}});</script></div>"#
            )
        }
    }
    pub fn below_article(&self, amp: bool) -> String {
        if amp {
            format!(
                r#"<amp-embed width="100" height="100" layout="responsive" type="taboola" data-publisher="{}" data-mode="alternating-thumbnails-a" data-placement="Below Article Thumbnails AMP" data-target_type="mix" data-article="auto" data-url=""></amp-embed>"#,
                self.publisher
            )
        } else {
            r#"<div id="taboola-below-article-thumbnails"></div><script>window._taboola.push({mode:'alternating-thumbnails-a',container:'taboola-below-article-thumbnails',placement:'Below Article Thumbnails',target_type:'mix'});</script>"#.into()
        }
    }
    pub fn end(&self, author: Option<&str>) -> String {
        Self::end_for(author, &self.analytics)
    }
    fn end_for(author: Option<&str>, destination: &str) -> String {
        let mut output = String::from("<script>window._taboola.push({flush:true});");
        if let Some(byline) = author {
            let name = serde_json::json!(byline)
                .to_string()
                .replace('<', "\\u003c")
                .replace('>', "\\u003e")
                .replace('&', "\\u0026");
            write!(
                output,
                "gtag('event','view_post',{{'send_to':'{destination}','author_name':{name}}});"
            )
            .unwrap();
            // The published GTM visibility trigger looks up its selector just once.
            // Run after the list is parsed, before the deferred reader handles resizing.
            output.push_str("if(window.matchMedia('(max-width: 767px)').matches)document.querySelector('aside[data-related]')?.classList.add('rel-mobile');");
        }
        output.push_str("</script>");
        output
    }
}

// The root worker can persist after a deployment. Never register or serve it
// on the private origin. Only include its response in the offline projection.
pub fn worker_proof() -> serde_json::Value {
    serde_json::json!({
        "path": "/sw.js",
        "body": r#"importScripts("https://cdn.taboola.com/webpush/tsw.js");"#,
        "headers": {
            "Content-Type": "application/javascript; charset=utf-8",
            "X-Content-Type-Options": "nosniff",
            "Cache-Control": "no-cache",
            "Service-Worker-Allowed": "/",
            "Content-Security-Policy": "script-src 'self' https://cdn.taboola.com"
        }
    })
}

pub fn robots() -> String {
    format!(
        "Sitemap: {ORIGIN}/sitemap_index.xml\nSitemap: {ORIGIN}/news-sitemap.xml\n\nUser-agent: *\nAllow: /\nDisallow: /wp-admin/\nDisallow: /desk\nDisallow: /api/\nDisallow: /preview/\n\nUser-agent: OctenSearchBot\nDisallow: /\n"
    )
}

pub async fn sellers(State(s): State<Site>) -> Result<String> {
    let db = s.pool.get().await?;
    Ok(Channels::load(&db).await?.ads)
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn byline_does_not_break_out_of_the_event() {
        let out = Channels::end_for(Some("보도 \"A\" & </script><script>"), "G-00000000");
        assert_eq!(out.matches("<script>").count(), 1);
        assert_eq!(out.matches("</script>").count(), 1);
        assert!(out.contains("\\u003c/script\\u003e") && out.contains("\\u0026"));
        assert_eq!(out.matches("view_post").count(), 1);
        assert!(out.contains("'send_to':'G-00000000'"));
        assert!(out.contains("classList.add('rel-mobile')"));
        assert!(!Channels::end_for(None, "G-00000000").contains("rel-mobile"));
        assert!(!Channels::end_for(None, "G-00000000").contains("view_post"));
    }
}
