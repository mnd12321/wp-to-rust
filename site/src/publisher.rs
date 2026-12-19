//! Validated public newsroom identity, kept separate from editor accounts.
use crate::{Result, render::ORIGIN, store};
use deadpool_postgres::Client;
use serde::Deserialize;
use serde_json::{Value, json};
use unicode_normalization::UnicodeNormalization;
use url::Url;

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Details {
    logo: String,
    key: String,
    links: [String; 4],
    legal: String,
    email: String,
    phone: String,
    street: String,
    city: String,
    region: String,
    postal: String,
    country: String,
    latitude: String,
    longitude: String,
}

fn social(url: &str) -> Option<&'static str> {
    let parsed = Url::parse(url).ok()?;
    if parsed.scheme() != "https"
        || parsed.username() != ""
        || parsed.password().is_some()
        || parsed.fragment().is_some()
        || parsed.port().is_some()
        || parsed.path().len() < 2
    {
        return None;
    }
    let host = match parsed.host_str()? {
        "www.linkedin.com" => "linkedin",
        "twitter.com" => "twitter",
        "www.pinterest.co.kr" => "pinterest",
        "www.facebook.com" => {
            let s = parsed.query()?.strip_prefix("id=")?;
            return (!s.is_empty()
                && s.bytes().all(|v| v.is_ascii_digit())
                && parsed.path() == "/profile.php")
                .then_some("facebook");
        }
        _ => return None,
    };
    parsed.query().is_none().then_some(host)
}
pub(crate) fn social_links(org: &Value) -> String {
    let mut html = String::new();
    for link in org["sameAs"]
        .as_array()
        .into_iter()
        .flatten()
        .filter_map(Value::as_str)
    {
        let title = match social(link) {
            Some("twitter") => "X(트위터)",
            Some("facebook") => "페이스북",
            _ => continue,
        };
        let url = crate::domain::escape(link);
        html.push_str(&format!(r#"<a href="{url}" rel="me noopener noreferrer" target="_blank" aria-label="이콘밍글 {title} (새 창)">{title}</a>"#));
    }
    html
}

const INVALID: &str = "발행사 공개 정보와 로고를 확인해 주세요.";

pub fn parse(value: Value) -> Result<Value> {
    let d: Details = serde_json::from_value(value)?;
    let file: String = d
        .logo
        .strip_prefix("/wp-content/uploads/")
        .ok_or(INVALID)?
        .nfc()
        .collect();
    let networks = d
        .links
        .iter()
        .filter_map(|v| social(v))
        .collect::<std::collections::HashSet<_>>();
    let lat = d.latitude.parse::<f64>().map_err(|_| INVALID)?;
    let lon = d.longitude.parse::<f64>().map_err(|_| INVALID)?;
    if networks.len() != 4
        || !d.email.ends_with("@econmingle.com")
        || !d.phone.starts_with("+82")
        || d.logo.contains(['?', '#', '\\', '%'])
        || file.contains("..")
        || store::digest(file.as_bytes()) != d.key
        || !(33.0..=39.0).contains(&lat)
        || !(124.0..=132.0).contains(&lon)
        || !matches!(
            d.country.as_str(),
            "KR" | "Republic of Korea" | "South Korea"
        )
    {
        return Err(INVALID.into());
    }
    let address = json!({"@type":"PostalAddress","streetAddress":d.street,"addressLocality":d.city,
       "addressRegion":d.region,"postalCode":d.postal,"addressCountry":d.country});
    let logo = format!("{ORIGIN}{}", d.logo);
    Ok(json!({
        "@type":["NewsMediaOrganization","Organization"],"@id":format!("{ORIGIN}/#organization"),
        "name":"이콘밍글","url":format!("{ORIGIN}/"),"legalName":d.legal,"sameAs":d.links,"email":d.email,
        "logo":{"@type":"ImageObject","@id":format!("{ORIGIN}/#logo"),"caption":"이콘밍글","url":logo,"contentUrl":logo,"width":512,"height":512,"inLanguage":"ko-KR"},
        "contactPoint":[{"@type":"ContactPoint","telephone":d.phone,"contactType":"customer support"}],
        "address":address,"location":{"@type":"Place","@id":format!("{ORIGIN}/#place"),"address":address,
           "geo":{"@type":"GeoCoordinates","latitude":lat,"longitude":lon},
           "hasMap":format!("https://www.google.com/maps/search/?api=1&query={},{}",d.latitude,d.longitude)}
    }))
}

pub async fn load(db: &Client) -> Result<(bool, Option<Value>)> {
    let query=db.prepare_cached("SELECT (SELECT count(*)=6 FROM info_pages),(SELECT profile FROM publisher_identity WHERE singleton)").await?;
    let row = db.query_one(&query, &[]).await?;
    Ok((
        row.get(0),
        row.get::<_, Option<Value>>(1).map(parse).transpose()?,
    ))
}

#[cfg(test)]
mod tests {
    use super::social;
    #[test]
    fn publisher_links_are_public_profiles_only() {
        for bad in [
            "http://twitter.com/example",
            "https://www.facebook.com/profile.php?id=1&key=x",
            "https://twitter.com.example.test/path",
            concat!("https://user", "@www.linkedin.com/path"),
            "https://twitter.com/test#x",
        ] {
            assert!(social(bad).is_none())
        }
        assert_eq!(
            social("https://www.facebook.com/profile.php?id=1"),
            Some("facebook")
        );
    }
}
