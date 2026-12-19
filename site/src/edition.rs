//! Server-rendered reader navigation. Every story is a real published URL.
use crate::channels::Channels;
use crate::domain::{SECTIONS, escape as e, kst, section};
use crate::render::{self, ORIGIN, Photos, Story};
use jiff::Timestamp;
use percent_encoding::{AsciiSet, NON_ALPHANUMERIC, utf8_percent_encode};
use serde_json::{Value, json};
use std::{collections::HashMap, fmt::Write};

const CSS: &str = include_str!("news.css");
static TOPICS: std::sync::LazyLock<String> = std::sync::LazyLock::new(|| {
    SECTIONS
        .iter()
        .map(|(code, label)| format!(r#"<a href="/category/{code}/">{label}</a>"#))
        .collect()
});
// The newsroom schema logo and the four browser icons are different assets.
const PRIVATE_ICON: &str = r#"<link rel="icon" href="data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 32 32'%3E%3Crect width='32' height='32' rx='6' fill='%23165ccc'/%3E%3Cpath fill='white' d='M5 6h23l-4 5H5zm0 8h18l-4 5H5zm0 8h23l-4 5H5z'/%3E%3C/svg%3E">"#;
pub(crate) fn icon_url(side: u16) -> String {
    format!("{ORIGIN}/wp-content/uploads/2024/08/cropped-cropped-econmingle-{side}x{side}.jpg")
}
static PUBLIC_ICONS: std::sync::LazyLock<String> = std::sync::LazyLock::new(|| {
    format!(
        r#"<link rel="icon" href="{}" sizes="32x32"><link rel="icon" href="{}" sizes="192x192"><link rel="apple-touch-icon" href="{}"><meta name="msapplication-TileImage" content="{}">"#,
        icon_url(32),
        icon_url(192),
        icon_url(180),
        icon_url(270)
    )
});
const AMP: &str = include_str!("amp.html");
const MARK: &str = r#"<svg viewBox="0 0 32 32" aria-hidden="true" width="32" height="32"><path fill="currentColor" d="M0 4h32l-5 6H0zm0 9h25l-5 6H0zm0 9h32l-5 6H0z"/></svg>"#;
const SEARCH: &str = r#"<svg viewBox="0 0 24 24" width="21" height="21" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><circle cx="10.5" cy="10.5" r="7.25"/><path d="M16 16l5 5"/></svg>"#;
const CHEVRON: &str = r#"<svg viewBox="0 0 16 16" width="15" height="15" fill="none" stroke="currentColor" stroke-width="1.65" aria-hidden="true"><path d="M6 3l5 5-5 5"/></svg>"#;
const SEGMENT: &AsciiSet = &NON_ALPHANUMERIC
    .remove(b'-')
    .remove(b'.')
    .remove(b'_')
    .remove(b'~');

#[derive(Default)]
pub struct Profile {
    pub path: String,
    pub byline: String,
    pub summary: String,
    pub desk: String,
    pub page_title: String,
    pub description: String,
}
#[derive(Default)]
pub struct Context {
    pub sharing_card: Option<Value>,
    pub publisher: Option<Value>,
    pub discussion: Option<crate::discussion::Discussion>,
    pub clips: crate::video::Clips,
    pub figures: crate::figures::Figures,
    pub info: bool,
    pub profile: Option<Profile>,
    pub others: Vec<Story>,
    pub tags: HashMap<String, String>,
}
#[derive(Default)]
pub struct Layout<'a> {
    pub publisher: Option<&'a Value>,
    pub info: bool,
    pub active: &'a str,
    pub query: &'a str,
    pub home: bool,
    pub amp: bool,
    pub preview: bool,
    pub tools: bool,
    pub channels: Option<&'a Channels>,
    pub byline: Option<&'a str>,
    pub indexable: bool,
    pub public_error: bool,
}
pub fn json_ld(data: &Value) -> String {
    let payload = data
        .to_string()
        .replace('<', "\\u003c")
        .replace('>', "\\u003e")
        .replace('&', "\\u0026");
    format!(r#"<script type="application/ld+json">{payload}</script>"#)
}
// The historical light-on-dark wordmarks and square publisher icon are
// different files. Keep the article's first picture as the priority image.
const DESKTOP: &str = "/wp-content/uploads/2026/01/cropped-econmingle-300x60-004.png";
const MOBILE: &str = "/wp-content/uploads/2023/10/이콘밍글_모바일.png";
fn imprint(org: Option<&Value>, amp: bool, size: u16) -> String {
    let Some(path) = org
        .and_then(|p| p["logo"]["url"].as_str())
        .and_then(|url| url.strip_prefix(ORIGIN))
        .filter(|path| path.starts_with("/wp-content/uploads/"))
    else {
        return String::new();
    };
    let path = e(path);
    if amp {
        format!(
            r#"<amp-img class="publisher-emblem" src="{path}" width="{size}" height="{size}" layout="fixed" alt=""></amp-img>"#
        )
    } else {
        format!(
            r#"<img class="publisher-emblem" src="{path}" width="{size}" height="{size}" alt="" decoding="async">"#
        )
    }
}
fn brand(org: Option<&Value>, amp: bool, footer: bool) -> String {
    let logo = match (org.is_some(), amp, footer) {
        (false, _, _) => format!("{MARK}이콘밍글"),
        (true, _, true) => format!("{}이콘밍글", imprint(org, amp, 30)),
        (true, false, false) => format!(
            r#"<picture class="wordmark"><source media="(max-width: 660px)" srcset="{MOBILE}"><img src="{DESKTOP}" width="268" height="60" alt="이콘밍글" decoding="async"></picture>"#
        ),
        (true, true, false) => format!(
            r#"<amp-img src="{MOBILE}" media="(max-width: 660px)" layout="fixed" width="145" height="29" alt="이콘밍글"></amp-img><amp-img src="{DESKTOP}" media="(min-width: 661px)" layout="fixed" width="166" height="37" alt="이콘밍글"></amp-img>"#
        ),
    };
    format!(r#"<a class="brand" href="/" rel="home">{logo}</a>"#)
}
fn section_link(path: &str, title: &str, current: bool) -> String {
    let state = if current {
        r#" aria-current="page""#
    } else {
        ""
    };
    format!(r#"<a href="{path}"{state}>{title}</a>"#)
}

pub fn shell(title: &str, meta: &str, body: &str, mode: Layout<'_>) -> String {
    let amp = mode.amp && !mode.preview;
    let label = match (mode.preview, mode.amp) {
        (true, true) => "AMP 정적 미리보기",
        (true, _) => "미리보기",
        _ => "개발 사이트",
    };
    let (root, style, boiler) = if amp {
        (" amp", " amp-custom", AMP)
    } else {
        ("", "", "")
    };
    let identity = mode.publisher.filter(|_| !mode.preview);
    let wordmark = brand(identity, amp, false);
    let logo = if mode.home {
        format!("<h1>{wordmark}</h1>")
    } else {
        wordmark
    };
    let mut sections = section_link("/", "최신", mode.active == "home");
    for code in ["economy", "car"] {
        sections.push_str(&section_link(
            &format!("/category/{code}/"),
            section(code).unwrap(),
            mode.active == code,
        ));
    }
    let directory = identity.is_some();
    if directory {
        if amp {
            sections.push_str(r##"<a href="#sections" aria-label="전체 분야">전체</a>"##);
        } else {
            write!(sections,r#"<details class="browse"><summary aria-label="전체 분야">전체<svg viewBox="0 0 16 16" width="16" height="16" fill="none" stroke="currentColor" stroke-width="1.8" aria-hidden="true"><path d="M3 6l5 5 5-5"/></svg></summary><div class="topics">{}</div></details>"#,*TOPICS).unwrap();
        }
    }
    let desk = if mode.preview {
        ""
    } else {
        r#"<a href="/desk">편집실 <span aria-hidden="true">↗</span></a>"#
    };
    let search = if amp {
        String::new()
    } else {
        format!(
            r#"<form role="search" action="/" method="get"><input aria-label="기사 검색" name="s" type="search" value="{}" placeholder="기사 검색" maxlength="100" required><button type="submit" aria-label="검색">{SEARCH}</button></form>"#,
            e(mode.query)
        )
    };
    let now = kst(Timestamp::now());
    let day =
        ["월", "화", "수", "목", "금", "토", "일"][now.weekday().to_monday_zero_offset() as usize];
    let date = now.strftime("%Y.%m.%d");
    let script = if (mode.tools || directory || body.contains("<picture>")) && !amp && !mode.preview
    {
        r#"<script src="/static/reader.js" defer></script>"#
    } else {
        ""
    };
    let footer_logo = brand(identity, amp, true);
    let (footer_sections, social) = if let Some(publisher) = identity {
        (
            format!(
                r#"<nav id="sections" aria-label="분야별 기사">{}</nav>"#,
                *TOPICS
            ),
            crate::publisher::social_links(publisher),
        )
    } else {
        (String::new(), String::new())
    };
    let info = if mode.info { crate::info::FOOTER } else { "" };
    let release = mode.channels.filter(|_| !mode.preview);
    let icons = if release.is_some() || mode.public_error {
        PUBLIC_ICONS.as_str()
    } else {
        PRIVATE_ICON
    };
    let robots = match release {
        None => "noindex,nofollow",
        Some(_) if mode.home => "follow, index",
        Some(_) if mode.indexable => {
            "follow, index, max-snippet:-1, max-video-preview:-1, max-image-preview:large"
        }
        Some(_) => "follow, noindex",
    };
    let extra = release.map(|v| v.head(amp)).unwrap_or_default();
    let fallback = release
        .filter(|_| !amp)
        .map(Channels::fallback)
        .unwrap_or_default();
    let after = release
        .filter(|_| !amp)
        .map(|c| c.end(mode.byline))
        .unwrap_or_default();
    let private = if release.is_some() || mode.public_error {
        String::new()
    } else {
        format!(
            r#"<div class="private" role="region" aria-label="개발 환경"><div class="wrap"><span>{label}<span class="notice"> · 외부에 발행되지 않습니다</span></span><span class="day">{date} ({day})</span>{desk}</div></div>"#
        )
    };
    format!(
        r##"<!doctype html><html{root} lang="ko"><head><meta charset="utf-8">{icons}<meta name="theme-color" content="#0b2536"><meta name="viewport" content="width=device-width,minimum-scale=1,initial-scale=1"><meta name="robots" content="{robots}"><title>{}</title>{meta}<link rel="alternate" type="application/rss+xml" href="{ORIGIN}/feed/" title="이콘밍글 RSS"><link rel="alternate" type="application/rss+xml" href="{ORIGIN}/comments/feed/" title="이콘밍글 댓글 RSS">{boiler}<style{style}>{CSS}</style>{script}{extra}</head><body>{fallback}
 <a class="skip" href="#main">본문 바로가기</a>
 {private}
 <header id="top"><div class="wrap mast">{logo}<nav aria-label="주요 메뉴">{sections}</nav>{search}</div></header>
 <main class="wrap" id="main">{body}</main>
 <footer><div class="wrap">{footer_logo}<nav aria-label="하단 메뉴">{social}<a href="/feed/">RSS</a><a href="#top">맨 위로 ↑</a></nav></div>{footer_sections}{info}<p class="imprint">© 이콘밍글 모든 콘텐츠(기사·사진)는 저작권법의 보호를 받은 바, 무단 전재, 복사, 배포 등을 금합니다. 이를 어길 시 법적 제재를 받을 수 있습니다.</p></footer>
 {after}</body></html>"##,
        e(title)
    )
}

fn card(story: &Story, photos: &Photos, kind: &str, amp: bool, priority: bool) -> String {
    let d = &story.doc;
    let lead = kind == "lead";
    let image = render::main_image(d, photos)
        .map(|p| render::card_image(p, kind, amp, priority))
        .unwrap_or_else(|| format!(r#"<div class="blank">{MARK}</div>"#));
    let headline = if matches!(kind, "mini" | "rail" | "tile") {
        "h3"
    } else {
        "h2"
    };
    let desc = if lead || kind == "row" {
        format!("<p>{}</p>", e(&render::description(d)))
    } else {
        String::new()
    };
    let author = if !d.author.is_empty() && matches!(kind, "lead" | "row") {
        format!("<span>{}</span>", e(&d.author))
    } else {
        String::new()
    };
    let date = render::date(story.published);
    let short = if matches!(kind, "mini" | "rail") {
        &date[..10]
    } else {
        &date
    };
    let section = section(&d.category).unwrap_or("뉴스");
    format!(
        r#"<a class="card {kind}" href="{}" data-story="{}"><div class="pic">{image}</div><div class="words"><span class="section">{section}</span><{headline}>{}</{headline}>{desc}<div class="credit">{author}<time datetime="{}">{short}</time></div></div></a>"#,
        e(&story.path),
        story.id,
        e(&d.title),
        render::iso(story.published)
    )
}

pub(crate) fn search_segment(q: &str) -> bool {
    !matches!(q, "" | "." | "..") && !q.contains(['/', '\\']) && !q.chars().any(char::is_control)
}

pub struct Collection<'a> {
    pub total: Option<i64>,
    pub publisher: Option<Value>,
    pub info: bool,
    pub amp: bool,
    pub here: &'a str,
    pub title: &'a str,
    pub cat: &'a str,
    pub query: &'a str,
    pub page: i64,
    pub base: &'a str,
    pub previous: &'a str,
    pub next: &'a str,
    pub profile: Option<&'a Profile>,
}
pub fn listing(
    stories: &[Story],
    photos: &Photos,
    view: Collection<'_>,
    channels: Option<&Channels>,
) -> String {
    let amp = view.amp;
    let home = view.page == 1 && view.base == "/" && view.query.is_empty();
    let mut html = String::new();
    let mut title = format!("{} - 이콘밍글", view.title);
    let mut head = String::new();
    let here = e(view.here);
    if !amp {
        let sep = if view.query.is_empty() { "?" } else { "&amp;" };
        write!(
            head,
            r#"<link rel="amphtml" href="{ORIGIN}{here}{sep}amp=1">"#
        )
        .unwrap();
    } else if !home && (view.profile.is_none() || !view.query.is_empty()) {
        write!(head, r#"<link rel="canonical" href="{ORIGIN}{here}">"#).unwrap();
    }
    if home {
        title = "이콘밍글 - 다양한 경제 정보와 뉴스가 모여 있는 이콘밍글".into();
        let desc = "다양한 경제 정보와 뉴스가 모여 있는 이콘밍글";
        write!(head,r#"<link rel="canonical" href="{ORIGIN}/"><meta name="description" content="{desc}"><meta property="og:locale" content="ko_KR"><meta property="og:type" content="website"><meta property="og:title" content="{title}"><meta property="og:description" content="{desc}"><meta property="og:url" content="{ORIGIN}/"><meta property="og:site_name" content="이콘밍글">"#).unwrap();
        let mut site = crate::search::website(view.publisher.as_ref());
        site["potentialAction"] = json!({"@type":"SearchAction","target":format!("{ORIGIN}/?s={{search_term_string}}"),"query-input":"required name=search_term_string"});
        site["@context"] = json!("https://schema.org");
        head.push_str(&json_ld(&site));
        head.push_str(&json_ld(&json!({"@context":"https://schema.org","@type":"CollectionPage","@id":format!("{ORIGIN}/#webpage"),"url":format!("{ORIGIN}/"),
         "name":title,"inLanguage":"ko-KR","isPartOf":{"@id":site["@id"]},"about":{"@id":site["publisher"]["@id"]}})));
        head.push_str(&crate::search::image_tags(&crate::search::brand_image()));
    } else {
        if view.page > 1 {
            title = format!("{} {}페이지 - 이콘밍글", view.title, view.page)
        }
        if view.page == 1 {
            if !view.query.is_empty() {
                title = format!("You searched for {} - 이콘밍글", view.query);
            } else if view.base.starts_with("/tag/") || view.base.starts_with("/category/") {
                title = format!(
                    "{} Archives - 이콘밍글",
                    view.title.strip_prefix('#').unwrap_or(view.title)
                );
            }
        }
        if let Some(p) = view.profile.filter(|_| view.query.is_empty()) {
            let mut location = format!("{ORIGIN}{}", p.path);
            if view.page > 1 {
                write!(location, "page/{}/", view.page).unwrap()
            }
            if view.page == 1 && !p.page_title.is_empty() {
                title = p.page_title.clone();
            }
            write!(head,r#"<link rel="canonical" href="{location}"><meta property="og:locale" content="ko_KR"><meta property="og:type" content="profile"><meta property="og:url" content="{location}"><meta property="og:title" content="{}"><meta property="og:site_name" content="이콘밍글">"#,e(&title)).unwrap();
            if !p.description.is_empty() {
                let desc = e(&p.description);
                write!(head,r#"<meta name="description" content="{desc}"><meta property="og:description" content="{desc}"><meta name="twitter:description" content="{desc}">"#).unwrap();
            }
            head.push_str(&crate::search::image_tags(&crate::search::brand_image()));
            let website = crate::search::website(view.publisher.as_ref());
            let identity = format!("{ORIGIN}{}", p.path);
            head.push_str(&json_ld(&json!({"@context":"https://schema.org","@type":"ProfilePage","@id":format!("{location}#webpage"),"url":location,"name":title,"inLanguage":"ko-KR",
              "isPartOf":website,"breadcrumb":{"@id":format!("{location}#breadcrumb")},
              "mainEntity":{"@type":"Person","@id":identity,"name":p.byline,"url":identity,"description":p.summary,
                "worksFor":{"@id":website["publisher"]["@id"]},"mainEntityOfPage":{"@id":format!("{location}#webpage")}}})));
            head.push_str(&json_ld(&json!({"@context":"https://schema.org","@type":"BreadcrumbList","@id":format!("{location}#breadcrumb"),"itemListElement":[
               {"@type":"ListItem","position":1,"name":"이콘밍글","item":format!("{ORIGIN}/")},
               {"@type":"ListItem","position":2,"name":p.byline,"item":location}]})));
            write!(
                html,
                r#"<div class="profile">{}<div><span class="section">{}</span><h1>{}</h1><p>{}</p></div></div>"#,
                imprint(view.publisher.as_ref(),amp,68),
                e(&p.desk),
                e(&p.byline),
                e(&p.summary)
            )
            .unwrap();
        } else {
            write!(html, r#"<h1 class="list-title">{}</h1>"#, e(view.title)).unwrap();
        }
    }
    write!(head,r#"<meta name="twitter:site" content="@econmingle"><meta name="twitter:card" content="summary_large_image"><meta name="twitter:title" content="{}">"#,e(&title)).unwrap();
    if home {
        head.push_str(r#"<meta name="twitter:description" content="다양한 경제 정보와 뉴스가 모여 있는 이콘밍글">"#);
    } else if view.profile.is_none() || !view.query.is_empty() {
        write!(head,r#"<meta property="og:locale" content="ko_KR"><meta property="og:type" content="article"><meta property="og:title" content="{}"><meta property="og:url" content="{ORIGIN}{here}"><meta property="og:site_name" content="이콘밍글">"#,e(&title)).unwrap();
        head.push_str(&crate::search::image_tags(&crate::search::brand_image()));
    }
    if let Some(total) = view.total {
        write!(head,r#"<link rel="alternate" type="application/rss+xml" href="{ORIGIN}{}feed/" title="{} RSS">"#,e(view.base),e(view.title)).unwrap();
        if let Some(p) = view.profile {
            write!(head,r#"<meta name="twitter:label1" content="이름"><meta name="twitter:data1" content="{}"><meta name="twitter:label2" content="게시물"><meta name="twitter:data2" content="{total}">"#,e(&p.byline)).unwrap();
        } else {
            write!(head,r#"<meta name="twitter:label1" content="글"><meta name="twitter:data1" content="{total}">"#).unwrap();
        }
    } else if view.base == "/" && search_segment(view.query) {
        write!(head,r#"<link rel="alternate" type="application/rss+xml" href="{ORIGIN}/search/{}/feed/rss2/" title="{} RSS">"#,utf8_percent_encode(view.query,SEGMENT),e(view.title)).unwrap();
    }
    if stories.is_empty() {
        html.push_str(r#"<section class="empty"><h2>아직 발행한 기사가 없습니다.</h2>"#);
        if channels.is_none() {
            html.push_str(r#"<a href="/desk/new">첫 글 작성</a>"#)
        }
        html.push_str("</section>")
    } else if home && stories.len() >= 4 {
        let split = stories.len().min(5);
        write!(html,r#"<div class="front">{}<section class="highlights"><h2 class="heading">주요 기사</h2>"#,card(&stories[0],photos,"lead",amp,true)).unwrap();
        for s in &stories[1..split] {
            html.push_str(&card(s, photos, "mini", amp, false))
        }
        html.push_str("</section></div>");
        if stories.len() > split {
            html.push_str(
                r#"<section class="latest"><h2 class="heading">최신 기사</h2><div class="tiles">"#,
            );
            for s in stories[split..].iter().take(3) {
                html.push_str(&card(s, photos, "tile", amp, false))
            }
            html.push_str("</div>");
            for s in stories[split..].iter().skip(3) {
                html.push_str(&card(s, photos, "row", amp, false))
            }
            html.push_str("</section>");
        }
    } else {
        html.push_str(r#"<div class="stream">"#);
        if home {
            html.push_str(r#"<h2 class="heading">최신 기사</h2>"#)
        }
        for (i, s) in stories.iter().enumerate() {
            html.push_str(&card(s, photos, "row", amp, i == 0))
        }
        html.push_str("</div>");
    }
    if !(view.previous.is_empty() && view.next.is_empty()) {
        html.push_str(r#"<nav class="pages" aria-label="페이지 이동">"#);
        for (href, rel, label) in [
            (view.previous, "prev", "이전 페이지"),
            (view.next, "next", "다음 페이지"),
        ] {
            if !href.is_empty() {
                write!(
                    html,
                    r#"<a href="{}" rel="{rel}">{label} {CHEVRON}</a>"#,
                    e(href)
                )
                .unwrap();
                write!(head, r#"<link rel="{rel}" href="{ORIGIN}{}">"#, e(href)).unwrap();
            }
        }
        html.push_str("</nav>");
    }
    let active = if view.base == "/" && view.query.is_empty() {
        "home"
    } else {
        view.cat
    };
    shell(
        &title,
        &head,
        &html,
        Layout {
            publisher: view.publisher.as_ref(),
            info: view.info,
            home,
            amp,
            active,
            channels,
            indexable: view.profile.is_some() && view.query.is_empty(),
            query: view.query,
            ..Layout::default()
        },
    )
}
pub fn related(stories: &[Story], photos: &Photos, amp: bool, first: bool) -> String {
    if stories.is_empty() {
        return String::new();
    }
    let mut result = String::from(
        r#"<aside data-related="true" class="bottom-rel-content-wrap"><h2 class="heading">함께 읽을 기사</h2>"#,
    );
    for (i, s) in stories.iter().enumerate() {
        result.push_str(&card(s, photos, "rail", amp, first && i == 0))
    }
    result.push_str("</aside>");
    result
}
pub(crate) fn tag_address(t: &str, slugs: &HashMap<String, String>) -> Option<String> {
    let slug = slugs.get(t).cloned().unwrap_or_else(|| {
        utf8_percent_encode(t, SEGMENT)
            .to_string()
            .replace('-', "%2D")
            .replace("%20", "-")
    });
    let lower = slug.to_ascii_lowercase();
    if slug.is_empty()
        || slug == "."
        || slug == ".."
        || ["%2f", "%5c", "%00"].iter().any(|s| lower.contains(s))
    {
        None
    } else {
        Some(slug)
    }
}
pub fn tag_links(tags: &[String], context: &Context) -> String {
    let mut out = String::new();
    for t in tags {
        let Some(slug) = tag_address(t, &context.tags) else {
            write!(out, "<span>#{}</span>", e(t)).unwrap();
            continue;
        };
        write!(
            out,
            r#"<a href="/tag/{}/" rel="tag">#{}</a>"#,
            e(&slug),
            e(t)
        )
        .unwrap()
    }
    if out.is_empty() {
        out
    } else {
        format!(r#"<div class="tags">{out}</div>"#)
    }
}
pub fn breadcrumb(story: &Story) -> String {
    let key = e(&story.doc.category);
    let label = section(&story.doc.category).unwrap_or("뉴스");
    format!(
        r#"<nav class="trail" aria-label="현재 위치"><a href="/">홈</a>{CHEVRON}<a href="/category/{key}/">{label}</a></nav>"#
    )
}
pub const CONTROLS: &str = r#"<div class="controls" role="group" aria-label="기사 도구">
<button type="button" id="font-size" aria-label="본문 글자 크게" aria-pressed="false" title="본문 글자 크게">가<sup>+</sup></button>
<button type="button" id="copy-link" aria-label="링크 복사" title="링크 복사"><svg width="20" height="20" viewBox="0 0 24 24" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" fill="none" aria-hidden="true"><path d="M10 13a4.7 4.7 0 0 0 7 0l3-3a4.9 4.9 0 0 0-7-7l-1.5 1.5M14 11a4.7 4.7 0 0 0-7 0l-3 3a4.9 4.9 0 0 0 7 7l1.5-1.5M9 15l6-6"/></svg></button>
<button type="button" id="print-story" aria-label="기사 인쇄" title="기사 인쇄"><svg width="20" height="20" viewBox="0 0 24 24" stroke="currentColor" stroke-width="1.8" fill="none" aria-hidden="true"><path d="M6 8V3h12v5M6 17H3V8h18v9h-3"/><path d="M6 14h12v7H6zM17 11h2"/></svg></button>
<span id="feedback" role="status"></span></div>"#;
pub fn missing(gone: bool, query: &str, public_error: bool) -> String {
    let what = if gone {
        "삭제된 기사입니다."
    } else if !query.is_empty() {
        "검색 결과가 없습니다."
    } else {
        "페이지를 찾을 수 없습니다."
    };
    let note = if !query.is_empty() {
        format!("<p>‘{}’ 대신 다른 검색어를 입력해 주세요.</p>", e(query))
    } else {
        String::new()
    };
    shell(
        what,
        "",
        &format!(
            r#"<section class="empty"><h1>{what}</h1>{note}<a href="/">최신 기사 보기</a></section>"#
        ),
        Layout {
            query,
            public_error,
            ..Layout::default()
        },
    )
}
