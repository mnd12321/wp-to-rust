//! Interpret one complete chart shortcode per paragraph. Only the six digits
//! can enter a URL or JSON. The display name is escaped separately.
use crate::{domain::escape, render::text_only};

pub(crate) fn render(html: &str, interactive: bool) -> Option<String> {
    if !html.trim_start().starts_with("[tradingview_chart ")
        || html.len() > 900
        || html.contains('<')
    {
        return None;
    }
    let body = text_only(html);
    let mut params = body
        .trim()
        .strip_prefix("[tradingview_chart ")?
        .strip_suffix(']')?
        .trim()
        .trim_end_matches('/')
        .trim();
    let mut symbol = None;
    let mut name = None;
    while !params.is_empty() {
        let (key, r) = params.split_once('=')?;
        let r = r.trim_start();
        let quote = r.chars().next().filter(|c| matches!(*c, '\'' | '"'))?;
        let (value, rest) = r[1..].split_once(quote)?;
        match key.trim() {
            "symbol" if symbol.is_none() => symbol = Some(value.trim()),
            "name" if name.is_none() => name = Some(value.trim()),
            _ => return None,
        }
        params = rest.trim_start()
    }
    let code = symbol?.strip_prefix("KRX:")?;
    if code.len() != 6 || !code.bytes().all(|c| c.is_ascii_digit()) {
        return None;
    }
    let label = escape(name.filter(|s| !s.is_empty()).unwrap_or(code));
    let credit = format!(
        r#"<a href="https://www.tradingview.com/symbols/KRX-{code}/" target="_blank" rel="noopener noreferrer nofollow">{label} 차트 · TradingView</a>"#
    );
    if !interactive {
        return Some(format!(r#"<p class="chart-credit">{credit}</p>"#));
    }
    let settings = serde_json::json!({"symbol":format!("KRX:{code}"),"autosize":true,
        "interval":"D","timezone":"Asia/Seoul","theme":"light","style":"1","locale":"kr",
        "allow_symbol_change":false,"calendar":false,"support_host":"https://www.tradingview.com"});
    Some(format!(
        r#"<div class="tradingview-widget-container"><div class="tradingview-widget-container__widget" style="height:400px"></div><div class="tradingview-widget-copyright">{credit}</div><script type="text/javascript" src="https://s3.tradingview.com/external-embedding/embed-widget-advanced-chart.js" async>{settings}</script></div>"#
    ))
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn charts_never_interpolate_user_markup_or_load_in_previews() {
        let src = r#"[tradingview_chart name="가나다 &amp; 회사" symbol="KRX:000123"]"#;
        let private = render(src, false).unwrap();
        assert!(
            private.contains("KRX-000123/")
                && private.contains("TradingView")
                && !private.contains("<script")
        );
        let candidate = render(src, true).unwrap();
        assert_eq!(candidate.matches("<script").count(), 1);
        assert!(candidate.contains("가나다 &amp; 회사") && candidate.contains("KRX:000123"));
        assert!(render("[tradingview_chart symbol='KRX:123456']", false).is_some());
        for x in [
            "[tradingview_chart symbol='NYSE:000123']",
            "[tradingview_chart symbol='KRX:0001234']",
            "[tradingview_chart symbol='KRX:123456' handler='x']",
            "[tradingview_chart symbol='KRX:012345'] 뒤",
            "[tradingview_chart symbol='KRX:000000' symbol='KRX:111111']",
        ] {
            assert!(render(x, true).is_none())
        }
    }
}
