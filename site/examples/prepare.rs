// Offline only. No network, DB, SSH keys or application credentials are mounted.
use econmingle::{
    domain::{Document, retired},
    media::transcode,
};
use serde_json::Value;
use sha2::{Digest, Sha256};
use std::{fs, path::Path};
fn main() -> Result<(), Box<dyn std::error::Error>> {
    let root = Path::new("/fixture");
    let out = root.join("payload");
    fs::create_dir_all(&out)?;
    let mut source: Value = serde_json::from_slice(&fs::read(root.join("input.json"))?)?;
    for record in source["articles"].as_array_mut().unwrap() {
        let id = record["id"].as_i64().unwrap();
        let mut doc: Document = serde_json::from_value(record["doc"].clone())?;
        let originals = record["source"].as_array().unwrap();
        assert_eq!(doc.blocks.len(), originals.len());
        let mut hash = Sha256::new();
        for (index, (b, raw)) in doc.blocks.iter_mut().zip(originals).enumerate() {
            let text = raw.as_str().unwrap();
            if retired(text) {
                return Err("retired block".into());
            }
            hash.update(text.as_bytes());
            let token = Sha256::digest(format!("{id}/{index}/{text}").as_bytes());
            b.source_key = Some(format!("{token:x}"));
        }
        assert_eq!(
            format!("{:x}", hash.finalize()),
            record["hash"].as_str().unwrap()
        );
        doc.prepare(true)?;
        assert_eq!(doc.path(), record["path"].as_str().unwrap());
        record["doc"] = serde_json::to_value(doc)?;
    }
    for r in source["media"].as_array_mut().unwrap() {
        let hash = r["digest"].as_str().unwrap().to_string();
        if hash.len() != 64 || !hash.as_bytes().iter().all(u8::is_ascii_hexdigit) {
            return Err("bad digest".into());
        }
        let bytes = fs::read(root.join("photos").join(&hash))?;
        let upload = transcode(&bytes, r["mime"].as_str().unwrap())?;
        let (w, h) = image::ImageReader::new(std::io::Cursor::new(&bytes))
            .with_guessed_format()?
            .into_dimensions()?;
        if upload.hash != hash {
            return Err("changed image".into());
        }
        r["width"] = w.into();
        r["height"] = h.into();
        // Historical URLs keep the exact previously public file. New uploads use transcode().full.
        fs::write(out.join(format!("{hash}-full")), bytes)?;
        if r["variant"] != true {
            fs::write(out.join(format!("{hash}-thumb")), upload.thumbnail)?;
            r["thumb"] = format!("/wp-content/uploads/preview/{hash}-480.webp").into();
        }
    }
    fs::write(root.join("normalized.json"), serde_json::to_vec(&source)?)?;
    println!("Validated archive projections and decoded all referenced media.");
    Ok(())
}
