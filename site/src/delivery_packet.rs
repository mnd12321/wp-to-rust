//! Create the JSON for one dry run. There is no transport, DNS or credential
//! lookup. Only the digest and the ordered job references survive the transaction.
use crate::{domain::article_path, render::ORIGIN};
use percent_encoding::percent_decode_str;
use serde::Serialize;
use std::collections::BTreeSet;

pub(crate) const MAX_JOBS: i64 = 80;
pub(crate) struct Packet {
    pub body: Vec<u8>,
    pub positions: Vec<Option<i16>>,
    pub size: i16,
}

#[derive(Serialize)]
struct Files {
    files: Vec<String>,
}

#[derive(Serialize)]
#[serde(rename_all = "camelCase")]
struct Notice<'a> {
    host: &'a str,
    key: &'a str,
    url_list: Vec<String>,
}

// SQL also constrains the queue. Reject malformed escaping and private routes
// before constructing a request, including values restored from older records.
fn target(path: &str, index: bool) -> Option<String> {
    let plain = path.strip_suffix("?amp=1").unwrap_or(path);
    if !plain.starts_with('/')
        || plain.contains("//")
        || plain.len() > 2048
        || !plain
            .bytes()
            .all(|b| b.is_ascii_alphanumeric() || b"_-/%~.".contains(&b))
    {
        return None;
    }
    let mut bytes = plain.bytes();
    while let Some(b) = bytes.next() {
        if b == b'%' && !(bytes.next()?.is_ascii_hexdigit() && bytes.next()?.is_ascii_hexdigit()) {
            return None;
        }
    }
    for (n, s) in plain[1..].split('/').enumerate() {
        let part = percent_decode_str(s).decode_utf8().ok()?;
        if matches!(part.as_ref(), "." | "..")
            || part
                .chars()
                .any(|c| c.is_control() || matches!(c, '/' | '\\'))
        {
            return None;
        }
        if n == 0
            && matches!(
                part.to_ascii_lowercase().as_str(),
                "api" | "desk" | "preview" | "health" | "wp-json" | "wp-admin" | "wp-login.php"
            )
        {
            return None;
        }
    }
    if index {
        let (section, slug) = path.strip_prefix('/')?.strip_suffix('/')?.split_once('/')?;
        if article_path(section, slug).ok()? != path {
            return None;
        }
    }
    // Preserve the case of every byte, including escapes. No URL joining
    // or configurable authority, paths are only appended to the fixed origin.
    Some(format!("{ORIGIN}{path}"))
}

pub(crate) fn prepare<'a>(
    endpoint: &str,
    paths: impl IntoIterator<Item = &'a str>,
) -> Option<Packet> {
    let index = match endpoint {
        "purge" => false,
        "indexnow" => true,
        _ => return None,
    };
    let mut positions = Vec::new();
    let mut seen = BTreeSet::new();
    let mut urls = Vec::new();
    for path in paths {
        if positions.len() >= MAX_JOBS as usize || !seen.insert(path) {
            return None;
        }
        positions.push(target(path, index).map(|url| {
            urls.push(url);
            urls.len() as i16
        }));
    }
    if urls.is_empty() {
        return None;
    }
    let size = urls.len() as i16;
    // Malformed targets are marked as failed individually. Never record an
    // empty packet as delivered or allow one bad URL to stall the queue.
    let body = if index {
        serde_json::to_vec(&Notice {
            host: ORIGIN.strip_prefix("https://")?,
            key: "rehearsal-only",
            url_list: urls,
        })
        .ok()?
    } else {
        serde_json::to_vec(&Files { files: urls }).ok()?
    };
    Some(Packet {
        body,
        positions,
        size,
    })
}
#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;
    #[test]
    fn bodies_have_one_fixed_host_and_the_original_escaped_path() {
        let path = "/car/news-2026/";
        let korean = "/car/%ec%84%9c%ec%9a%b8/";
        let index = prepare("indexnow", [path, korean]).unwrap();
        assert_eq!(
            serde_json::from_slice::<serde_json::Value>(&index.body).unwrap(),
            json!({"host":"econmingle.com","key":"rehearsal-only",
          "urlList":["https://econmingle.com/car/news-2026/","https://econmingle.com/car/%ec%84%9c%ec%9a%b8/"]})
        );
        let purge = prepare(
            "purge",
            [
                "/",
                "/tag/%ED%95%9C%EA%B8%80/",
                "/car/news-2026/?amp=1",
                "/car/news-2026",
                "/news-sitemap.xml",
            ],
        )
        .unwrap();
        assert_eq!(
            serde_json::from_slice::<serde_json::Value>(&purge.body).unwrap(),
            json!({"files":[
          "https://econmingle.com/","https://econmingle.com/tag/%ED%95%9C%EA%B8%80/",
          "https://econmingle.com/car/news-2026/?amp=1","https://econmingle.com/car/news-2026","https://econmingle.com/news-sitemap.xml"]})
        );
        for p in [
            "/",
            "/desk/",
            "/tag/hello/",
            "/car/test/?amp=1",
            "/car/test/amp/",
            "/car/test",
            "/feed/",
            "/car/test/feed/",
            "/api/test/",
        ] {
            assert!(prepare("indexnow", [p]).is_none(), "{p}");
        }
        assert!(prepare("invalid", [path]).is_none());
        assert!(prepare("purge", []).is_none());
    }
    #[test]
    fn invalid_target_does_not_discard_the_next_valid_url() {
        let valid = "/car/news/";
        for p in [
            "//example.test/a",
            "https://example.test/",
            "/api",
            "/wp-admin",
            "/%61pi/private",
            "/preview/1/",
            "/a/../b",
            "/a/%2e./b",
            "/a/b%2Fc",
            "/abc/%zz",
            "/a/%00",
            "/a/%da",
            "/a/hi#x",
            "/a\\\\b",
            "/a?a=1",
            "/a?amp=1&x=2",
            "/a//b",
            "/a/%09",
            "/a/%0D%0A",
            "/a/%5Cb",
            "/a/b/**",
            "/desk/?amp=1",
            "/a?x=?amp=1",
        ] {
            let out = prepare("purge", [p, valid]).unwrap();
            assert_eq!(out.positions, vec![None, Some(1)], "{p}");
            assert_eq!(out.size, 1);
            assert_eq!(
                serde_json::from_slice::<serde_json::Value>(&out.body).unwrap(),
                json!({"files":["https://econmingle.com/car/news/"]})
            );
        }
    }
    #[test]
    fn generation_batches_are_bounded_and_have_unique_paths() {
        let paths = (0..81)
            .map(|i| format!("/car/item-{i}/"))
            .collect::<Vec<_>>();
        for name in ["purge", "indexnow"] {
            let batch = prepare(name, paths[..80].iter().map(String::as_str)).unwrap();
            assert_eq!(batch.size, 80);
            assert_eq!(batch.positions[79], Some(80));
            assert!(prepare(name, paths.iter().map(String::as_str)).is_none());
            assert!(prepare(name, ["/car/a/", "/car/a/"]).is_none());
        }
    }
}
