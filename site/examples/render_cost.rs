//! Offline CPU comparison for the same number of stories as a full feed.
//! No database, network or imported documents.
use econmingle::{
    domain::{Block, Document},
    render::{self, Photos},
};
use std::{hint::black_box, time::Instant};
fn main() {
    for formatted in [false, true] {
        let word = if formatted {
            "새 <b>발표</b>와 관련해 세부 사항을 조사하고 있습니다. "
        } else {
            "새 발표와 관련해 세부 사항을 조사하고 있습니다. "
        };
        let d = Document {
            title: "가상 기사".into(),
            category: "economy".into(),
            author: "편집자".into(),
            blocks: (0..19)
                .map(|n| Block {
                    kind: "paragraph".into(),
                    html: format!("{}{n}", word.repeat(4)),
                    ..Block::default()
                })
                .collect(),
            ..Document::default()
        };
        let raw = serde_json::to_vec(&d).unwrap();
        let photos = Photos::default();
        for i in 0..3 {
            let start = Instant::now();
            let docs = (0..50)
                .map(|_| serde_json::from_slice::<Document>(black_box(&raw)).unwrap())
                .collect::<Vec<_>>();
            let decoded = start.elapsed();
            let start = Instant::now();
            let mut ready = docs;
            for doc in &mut ready {
                doc.prepare(false).unwrap()
            }
            let checked = start.elapsed();
            let start = Instant::now();
            let bytes = ready
                .iter()
                .map(|doc| black_box(render::body(doc, &photos, false, true)).len())
                .sum::<usize>();
            println!(
                "markup={formatted} #{i} decode={decoded:.1?} prepare={checked:.1?} body={:.1?} bytes={bytes}",
                start.elapsed()
            );
        }
    }
}
