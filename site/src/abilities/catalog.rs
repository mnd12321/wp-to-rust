//! One roster for tool discovery and execution. A read-only key cannot
//! discover writes. The server still checks permissions at execution time.
use super::{Access, Value, json};
const TOOLS: [(&str, &str); 6] = [
    (
        "list-posts",
        "볼 수 있는 기사와 임시글을 조건별로 찾습니다.",
    ),
    ("get-post", "현재 작업판과 공개판 번호, 본문을 확인합니다."),
    (
        "list-categories",
        "분류와 열람할 수 있는 발행 글 수를 확인합니다.",
    ),
    ("search-posts", "볼 수 있는 글의 제목과 내용을 검색합니다."),
    ("create-post", "새 글을 만듭니다. 기본값은 임시 저장입니다."),
    (
        "update-post",
        "현재 작업판 번호를 확인한 뒤 선택한 항목만 수정합니다.",
    ),
];
pub(super) fn mutation(n: &str) -> bool {
    matches!(n, "create-post" | "update-post")
}
pub(super) fn known(n: &str) -> bool {
    TOOLS.iter().any(|(k, _)| *k == n)
}
pub(super) fn all(a: &Access, mcp: bool) -> Vec<Value> {
    TOOLS
        .iter()
        .filter(|(n, _)| a.write || !mutation(n))
        .map(|(n, _)| entry(a, n, mcp))
        .collect()
}
pub(super) fn entry(a: &Access, name: &str, mcp: bool) -> Value {
    let description = TOOLS
        .iter()
        .find(|(k, _)| *k == name)
        .map(|(_, v)| *v)
        .unwrap_or_default();
    let number = json!({"type":"integer","minimum":1});
    let mut props = json!({});
    let mut required = Vec::new();
    if matches!(name, "get-post" | "update-post") {
        props["id"] = number.clone();
        required.push("id")
    }
    if matches!(name, "list-posts" | "search-posts") {
        props["per_page"] = json!({"type":"integer","minimum":1,"maximum":100,"default":10});
        props["page"] = json!({"type":"integer","minimum":1,"maximum":100000,"default":1});
        props["status"] = json!({"type":"string","enum":["any","publish","draft","future"],
        "default":if name=="search-posts"{"any"}else{"publish"}});
        if name == "list-posts" {
            props["category"] = number.clone();
            props["orderby"] = json!({"type":"string","enum":["date","modified","title","id","ID"],"default":"date"});
            props["order"] = json!({"type":"string","enum":["ASC","DESC"],"default":"DESC"});
            props["search"] = json!({"type":"string","maxLength":300});
        } else {
            props["query"] = json!({"type":"string","minLength":1,"maxLength":300});
            required.push("query")
        }
    }
    if mutation(name) {
        if mcp {
            props["request_id"] = json!({"type":"string","format":"uuid","description":"재시도에는 같은 UUID를 사용합니다."});
            required.push("request_id");
            if name == "update-post" {
                props["version"] = number.clone();
                required.push("version")
            }
        }
        props["title"] = json!({"type":"string","maxLength":300});
        props["content"] = json!({"type":"string","description":"텍스트와 지원하는 문단 HTML"});
        props["excerpt"] = json!({"type":"string","maxLength":2000});
        props["categories"] = json!({"type":"array","items":number,"minItems":1,"maxItems":100});
        props["tags"] =
            json!({"type":"array","items":{"type":"string","maxLength":80},"maxItems":100});
        props["status"] = json!({"type":"string","enum":if a.publish{vec!["draft","publish"]}else{vec!["draft"]},"default":"draft"});
        props["meta"] = json!({"type":"object","properties":{
       "rank_math_description":{"type":"string","maxLength":1000},
       "rank_math_title":{"type":"string","maxLength":300},
       "rank_math_focus_keyword":{"type":"string","maxLength":400}
    },"additionalProperties":false});
        if a.stocks {
            super::stocks::schema(&mut props["meta"]["properties"])
        }
        if name == "create-post" {
            required.extend(["title", "content"])
        }
    }
    let schema = json!({"type":"object","properties":props,"required":required,"additionalProperties":false});
    if mcp {
        json!({"name":format!("mcp-{name}"),"description":description,"inputSchema":schema,
        "annotations":{"readOnlyHint":!mutation(name),"openWorldHint":false}})
    } else {
        json!({"name":format!("mcp/{name}"),"label":description,"description":description,
       "category":if mutation(name){"content-management"}else{"data-retrieval"},
       "input_schema":schema,"output_schema":{"type":"object"},
       "meta":{"annotations":{"readonly":!mutation(name)},"show_in_rest":true},
       "method":if mutation(name){"POST"}else{"GET"}})
    }
}
