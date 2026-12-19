//! Parse a small, explicit Gutenberg subset. Convert to native editable blocks,
//! never retain arbitrary markup, never fetch an embedded URL.
use crate::domain::{Block, Check, escape, plain, retired, validate_text};
use html5ever::tokenizer::{
    BufferQueue, StartTag, Tag, Token, TokenSink, TokenSinkResult, Tokenizer,
};
use std::{cell::RefCell, collections::HashMap};

const INVALID: &str = "자동 원고의 문단·제목·목록·사진 형식을 확인해 주세요.";
const IMAGE: &str = "이 원고에 업로드한 이미지와 본문 주소를 확인해 주세요.";

#[derive(Default)]
struct Reading {
    blocks: Vec<Block>,
    part: Block,
    stack: Vec<String>,
    comment_asset: Option<i64>,
    failed: Option<&'static str>,
}
struct Sink<'a> {
    state: RefCell<Reading>,
    photos: &'a HashMap<String, Block>,
}
fn attr<'a>(t: &'a Tag, k: &str) -> Option<&'a str> {
    t.attrs
        .iter()
        .find(|a| &*a.name.local == k)
        .map(|a| a.value.as_ref())
}
impl Reading {
    fn flush(&mut self) -> Check<()> {
        let mut b = std::mem::take(&mut self.part);
        if b.kind == "image" {
            if b.asset.is_none() {
                return Err(IMAGE);
            }
        } else {
            b.html = b.html.trim().to_string();
            if plain(&b.html).trim().is_empty() && b.kind != "divider" {
                return Ok(());
            }
            if b.kind.is_empty() {
                b.kind = "paragraph".to_owned()
            }
        }
        if self.blocks.len() >= 800 {
            return Err(INVALID);
        }
        self.blocks.push(b);
        Ok(())
    }
    fn photo(&mut self, t: &Tag, photos: &HashMap<String, Block>) -> Check<()> {
        if !self.stack.is_empty()
            && self.stack.as_slice() != ["figure"]
            && self.stack.as_slice() != ["p"]
        {
            return Err(IMAGE);
        }
        if self.part.asset.is_some() || !self.part.html.trim().is_empty() {
            return Err(IMAGE);
        }
        let mut b = photos
            .get(attr(t, "src").ok_or(IMAGE)?)
            .ok_or(IMAGE)?
            .clone();
        if let Some(id) = self.comment_asset.take()
            && Some(id) != b.asset
        {
            return Err(IMAGE);
        }
        for word in attr(t, "class").unwrap_or("").split_whitespace() {
            if let Some(id) = word.strip_prefix("wp-image-")
                && Some(id.parse::<i64>().map_err(|_| IMAGE)?) != b.asset
            {
                return Err(IMAGE);
            }
        }
        if let Some(alt) = attr(t, "alt") {
            b.alt = alt.to_owned()
        }
        self.part = b;
        if self.stack.is_empty() {
            self.flush()?
        }
        Ok(())
    }
    fn text(&mut self, t: &str) -> Check<()> {
        if self.stack.last().is_some_and(|s| s == "figcaption") {
            self.part.caption.push_str(t);
        } else if self.part.asset.is_some()
            || self
                .stack
                .last()
                .is_some_and(|s| matches!(s.as_str(), "figure" | "ul"))
        {
            if !t.trim().is_empty() {
                return Err(INVALID);
            }
        } else {
            self.part.html.push_str(&escape(t))
        }
        Ok(())
    }
    fn read(&mut self, token: Token, photos: &HashMap<String, Block>) -> Check<()> {
        match token {
            Token::CharacterTokens(t) => self.text(&t)?,
            Token::CommentToken(t) => {
                let text = t.trim();
                if let Some(raw) = text.strip_prefix("wp:image ") {
                    let x: serde_json::Value = serde_json::from_str(raw).map_err(|_| IMAGE)?;
                    if self.comment_asset.is_some() {
                        return Err(IMAGE);
                    }
                    if let Some(id) = x.get("id") {
                        self.comment_asset = Some(id.as_i64().ok_or(IMAGE)?)
                    }
                } else if text == "/wp:image" && self.comment_asset.is_some() {
                    return Err(IMAGE);
                }
            }
            Token::TagToken(t) => {
                let k = t.name.as_ref();
                if t.had_duplicate_attributes || self.stack.len() > 32 {
                    return Err(INVALID);
                }
                let inline = matches!(
                    k,
                    "a" | "b"
                        | "strong"
                        | "u"
                        | "i"
                        | "em"
                        | "code"
                        | "del"
                        | "s"
                        | "sup"
                        | "sub"
                        | "mark"
                );
                if t.kind == StartTag {
                    if k == "img" {
                        return self.photo(&t, photos);
                    }
                    if k == "br" && self.part.asset.is_none() {
                        self.part.html.push_str("<br>");
                        return Ok(());
                    }
                    if k == "hr" && self.stack.is_empty() {
                        self.flush()?;
                        self.part.kind = "divider".into();
                        return self.flush();
                    }
                    if t.self_closing {
                        return Err(INVALID);
                    }
                    if inline && self.part.asset.is_none() {
                        self.part.html.push_str(&format!("<{k}"));
                        if k == "a"
                            && let Some(href) = attr(&t, "href")
                        {
                            self.part
                                .html
                                .push_str(&format!(" href=\"{}\"", escape(href)));
                        }
                        self.part.html.push('>');
                    } else if k == "li" && self.stack.as_slice() == ["ul"] {
                        if !self.part.html.is_empty() {
                            self.part.html.push_str("<br>")
                        }
                    } else if k == "figcaption"
                        && self.stack.as_slice() == ["figure"]
                        && self.part.asset.is_some()
                    {
                        self.part.caption.clear();
                    } else if k == "p" && self.stack.as_slice() == ["blockquote"] {
                        if !self.part.html.is_empty() {
                            self.part.html.push_str("<br>")
                        }
                    } else if self.stack.is_empty() {
                        self.flush()?;
                        self.part.kind = match k {
                            "p" => "paragraph",
                            "ul" => "list",
                            "blockquote" => "quote",
                            "figure" => "image",
                            "h2" | "h3" | "h4" | "h5" | "h6" => {
                                self.part.level = k.as_bytes()[1] - b'0';
                                "heading"
                            }
                            _ => return Err(INVALID),
                        }
                        .into();
                    } else {
                        return Err(INVALID);
                    }
                    self.stack.push(k.to_owned());
                } else {
                    if self.stack.pop().as_deref() != Some(k) {
                        return Err(INVALID);
                    }
                    if inline {
                        self.part.html.push_str(&format!("</{k}>"))
                    }
                    if self.stack.is_empty() && !inline {
                        self.flush()?
                    }
                }
            }
            Token::EOFToken => {
                if !self.stack.is_empty() || self.comment_asset.is_some() {
                    return Err(INVALID);
                }
                self.flush()?;
            }
            _ => return Err(INVALID),
        }
        Ok(())
    }
}
impl TokenSink for Sink<'_> {
    type Handle = ();
    fn process_token(&self, t: Token, _: u64) -> TokenSinkResult<()> {
        let mut r = self.state.borrow_mut();
        if r.failed.is_none() {
            r.failed = r.read(t, self.photos).err()
        }
        TokenSinkResult::Continue
    }
}
pub(super) fn blocks(raw: &str, photos: &HashMap<String, Block>) -> Check<Vec<Block>> {
    validate_text(raw, 512000)?;
    let q = BufferQueue::default();
    q.push_back(raw.into());
    let tok = Tokenizer::new(
        Sink {
            state: RefCell::default(),
            photos,
        },
        Default::default(),
    );
    let _ = tok.feed(&q);
    tok.end();
    let r = tok.sink.state.into_inner();
    if let Some(reason) = r.failed {
        return Err(reason);
    }
    if !q.is_empty()
        || r.blocks.is_empty()
        || !r.blocks.iter().any(|b| {
            matches!(b.kind.as_str(), "paragraph" | "quote" | "heading" | "list")
                && !retired(&b.html)
        })
    {
        return Err(INVALID);
    }
    Ok(r.blocks)
}
