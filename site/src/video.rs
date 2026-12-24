//! A video is bound to a verified source block. No author HTML becomes an iframe.
use crate::{
    Fault, Result,
    domain::escape as e,
    edition::json_ld,
    render::{ORIGIN, Story, iso},
};
use deadpool_postgres::Client;
use serde::Deserialize;
use serde_json::json;
use std::{collections::BTreeMap, fmt::Write};

const PLAYER: &str = "https://www.youtube.com/embed/";
pub type Clips = BTreeMap<String, Clip>;

#[derive(Clone, Copy)]
pub(crate) struct PublicationIds {
    pub article: i32,
    video: i32,
    pub omit_keywords: bool,
}
pub(crate) fn publication_ids(clips: &Clips) -> Option<PublicationIds> {
    clips.values().find_map(|clip| clip.ids)
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Clip {
    #[serde(skip)]
    ids: Option<PublicationIds>,
    title: String,
    description: String,
    poster: String,
    link: String,
    caption: String,
    width: u32,
    height: u32,
    duration: u32,
    date: Option<String>,
    author: String,
    profile: String,
    tags: Vec<String>,
}

fn media(path: &str) -> bool {
    path.starts_with("/wp-content/uploads/20")
        && path.len() <= 4096
        && !path.contains("..")
        && !path.contains(['?', '#', '\\'])
        && !path.chars().any(char::is_control)
}
impl Clip {
    fn youtube(&self) -> Option<&str> {
        self.link.strip_prefix(PLAYER).filter(|id| {
            id.len() == 11
                && id
                    .bytes()
                    .all(|b| b.is_ascii_alphanumeric() || b == b'-' || b == b'_')
        })
    }
    fn parse(raw: serde_json::Value) -> Result<Self> {
        let item: Self = serde_json::from_value(raw)?;
        let hosted = item
            .link
            .strip_prefix(ORIGIN)
            .is_some_and(|p| media(p) && p.ends_with(".mp4"));
        if (!hosted && item.youtube().is_none())
            || !media(&item.poster)
            || !item.profile.starts_with(&format!("{ORIGIN}/author/"))
            || item
                .date
                .as_ref()
                .is_some_and(|date| !crate::domain::rfc3339(date))
            || !(1..=28800).contains(&item.duration)
            || !(1..=8192).contains(&item.width)
            || !(1..=8192).contains(&item.height)
            || item.title.trim().is_empty()
            || item.description.trim().is_empty()
        {
            return Err(Fault::not_found());
        }
        Ok(item)
    }

    pub fn figure(&self, amp: bool, release: bool) -> String {
        let (w, h) = (self.width, self.height);
        let poster = e(&self.poster);
        let src = e(self.link.strip_prefix(ORIGIN).unwrap_or(&self.link));
        let label = e(&self.title);
        let caption = e(&self.caption);
        let body = match (self.youtube(), amp, release) {
            (Some(_), true, false) => format!(
                r#"<amp-img src="{poster}" alt="{label}" layout="responsive" width="640" height="360"></amp-img><span>개발 사이트에서는 외부 동영상을 재생하지 않습니다.</span>"#
            ),
            (Some(id), true, true) => format!(
                r#"<amp-youtube width="{w}" height="{h}" layout="responsive" data-videoid="{id}" title="{label}"></amp-youtube>"#
            ),
            (Some(_), false, true) => format!(
                r#"<iframe src="{src}" loading="lazy" allowfullscreen title="{label}" referrerpolicy="strict-origin-when-cross-origin"></iframe>"#
            ),
            (Some(_), false, false) => format!(
                r#"<img src="{poster}" alt="{label}" loading="lazy" width="640" height="360"><span>개발 사이트에서는 외부 동영상을 재생하지 않습니다.</span>"#
            ),
            (None, true, _) => format!(
                r#"<amp-video width="{w}" height="{h}" layout="responsive" controls poster="{poster}" title="{label}"><source src="{src}" type="video/mp4"></amp-video>"#
            ),
            (None, false, _) => {
                format!(
                    r#"<video controls preload="metadata" playsinline width="{w}" height="{h}" poster="{poster}" aria-label="{label}"><source src="{src}" type="video/mp4"></video>"#
                )
            }
        };
        format!(r#"<figure class="clip">{body}<figcaption>{caption}</figcaption></figure>"#)
    }

    fn map(&self, path: &str, out: &mut String) {
        let title = e(&self.title);
        let description = e(&self.description);
        let link = e(&self.link);
        let poster = e(&self.poster);
        // The video 1.1 schema defines a sequence, including the optional fields.
        write!(out, "<url><loc>{ORIGIN}{}</loc><video:video>", e(path)).unwrap();
        write!(
            out,
            "<video:thumbnail_loc>{ORIGIN}{poster}</video:thumbnail_loc>"
        )
        .unwrap();
        write!(out, "<video:title>{title}</video:title>").unwrap();
        write!(out, "<video:description>{description}</video:description>").unwrap();
        if self.youtube().is_some() {
            write!(out, "<video:player_loc>{link}</video:player_loc>").unwrap();
            write!(out, "<video:duration>{}</video:duration>", self.duration).unwrap();
        } else {
            write!(out, "<video:content_loc>{link}</video:content_loc>").unwrap();
        }
        if let Some(date) = &self.date {
            write!(
                out,
                "<video:publication_date>{}</video:publication_date>",
                e(date)
            )
            .unwrap();
        }
        for tag in &self.tags {
            write!(out, "<video:tag>{}</video:tag>", e(tag)).unwrap();
        }
        write!(out,r#"<video:family_friendly>yes</video:family_friendly><video:uploader info="{}">{}</video:uploader></video:video></url>"#,e(&self.profile),e(&self.author)).unwrap()
    }
}

pub async fn load(db: &impl deadpool_postgres::GenericClient, s: &Story) -> Result<Clips> {
    let keys: Vec<&str> = s
        .doc
        .blocks
        .iter()
        .filter(|b| b.kind == "legacy")
        .filter_map(|b| b.source_key.as_deref())
        .collect();
    let mut clips = Clips::new();
    if !keys.is_empty() {
        for row in db
            .query(
                "SELECT token,info,article_ref,video_ref,
                 (original_keywords IS FALSE AND EXISTS(SELECT FROM published WHERE id=$1 AND live=1))
                 FROM wp_videos WHERE article_id=$1 AND token=ANY($2)",
                &[&s.id, &keys],
            )
            .await?
        {
            let mut clip = Clip::parse(row.get(1))?;
            if let Some(article)=row.get::<_,Option<i32>>(2){
                clip.ids=Some(PublicationIds{article,video:row.try_get(3)?,omit_keywords:row.get(4)});
            }
            clips.insert(row.get(0),clip);
        }
    }
    Ok(clips)
}
pub fn metadata(clips: &Clips, s: &Story, amp: bool, release: bool) -> String {
    let mut out = String::new();
    let mut yt = false;
    let mut mp4 = false;
    for clip in clips.values() {
        let mut data = json!({"@context":"https://schema.org","@type":"VideoObject","name":clip.title,
            "description":clip.description,"thumbnailUrl":format!("{ORIGIN}{}",clip.poster),
            "uploadDate":clip.date.clone().unwrap_or_else(||iso(s.published)),
            "duration":format!("PT{}S",clip.duration),"isPartOf":{"@id":format!("{ORIGIN}{}",s.path)}});
        if let Some(ids) = clip.ids {
            data["@id"] = json!(format!("{ORIGIN}{}#schema-{}", s.path, ids.video));
            data["isPartOf"]["@id"] = json!(format!("{ORIGIN}{}#schema-{}", s.path, ids.article));
        }
        if clip.youtube().is_some() {
            data["embedUrl"] = json!(clip.link);
            yt = true;
        } else {
            data["contentUrl"] = json!(clip.link);
            mp4 = true;
        }
        out.push_str(&json_ld(&data));
    }
    if amp && yt && release {
        out.push_str(r#"<script async custom-element="amp-youtube" src="https://cdn.ampproject.org/v0/amp-youtube-0.1.js"></script>"#)
    }
    if amp && mp4 {
        out.push_str(r#"<script async custom-element="amp-video" src="https://cdn.ampproject.org/v0/amp-video-0.1.js"></script>"#)
    }
    out
}

pub async fn sitemap(db: &Client, out: &mut String) -> Result<()> {
    for row in db
        .query(
            "SELECT path,info FROM public_videos ORDER BY updated DESC,id DESC,token",
            &[],
        )
        .await?
    {
        Clip::parse(row.get(1))?.map(row.get(0), out);
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn video_sitemap_obeys_the_schema_sequence_for_both_sources() {
        let mut clip = Clip::parse(json!({
            "title":"제목", "description":"설명", "poster":"/wp-content/uploads/2025/01/poster.jpg",
            "link":"https://www.youtube.com/embed/abcdefghijk", "caption":"사진 설명",
            "width":1280, "height":720, "duration":100, "date":"2025-01-01T02:00:00+00:00",
            "author":"기자", "profile":"https://econmingle.com/author/example/", "tags":["첫째","둘째"]
        }))
        .unwrap();
        let fields = |clip: &Clip| {
            let mut out = String::new();
            clip.map("/car/example/", &mut out);
            out.split("<video:")
                .skip(1)
                .map(|s| s.split(['>', ' ']).next().unwrap())
                .collect::<Vec<_>>()
                .join(" ")
        };
        assert_eq!(
            fields(&clip),
            "video thumbnail_loc title description player_loc duration publication_date tag tag family_friendly uploader"
        );
        clip.link = format!("{ORIGIN}/wp-content/uploads/2025/01/sample.mp4");
        clip.date = None;
        assert_eq!(
            fields(&clip),
            "video thumbnail_loc title description content_loc tag tag family_friendly uploader"
        );
    }

    #[test]
    fn only_release_proofs_can_load_an_external_player() {
        let clip=Clip::parse(json!({"title":"공개 영상","description":"검증 예시","poster":"/wp-content/uploads/2025/01/poster.jpg",
        "link":"https://www.youtube.com/embed/abcdefghijk","caption":"사진 설명","width":1280,"height":720,"duration":100,
        "author":"기자","profile":"https://econmingle.com/author/example/","tags":[]})).unwrap();
        for amp in [false, true] {
            let preview = clip.figure(amp, false);
            assert!(
                !preview.contains("youtube")
                    && !preview.contains("iframe")
                    && preview.contains(&clip.poster)
            );
            assert!(preview.contains(if amp { "<amp-img " } else { "<img " }));
            let live = clip.figure(amp, true);
            assert!(live.contains(if amp { "<amp-youtube " } else { "<iframe " }));
        }
    }
}
