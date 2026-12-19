//! Offline media installation. There is no HTTP endpoint for writes or remote fetches.
//! The caller must verify the complete stream before committing any URL mappings.
use crate::store;
use std::io::{BufRead, Read};
use std::path::PathBuf;
use tokio::fs;
use uuid::Uuid;

pub(crate) const MAX: u64 = 64 * 1024 * 1024;
pub(crate) fn valid_sha(s: &str) -> bool {
    s.len() == 64
        && s.bytes()
            .all(|b| b.is_ascii_digit() || (b'a'..=b'f').contains(&b))
}

pub(crate) fn filename(key: &str) -> Option<PathBuf> {
    let (hash, role) = key.rsplit_once('-')?;
    if !valid_sha(hash) {
        return None;
    }
    match role {
        "wp" => Some(PathBuf::from("/media/wp").join(&hash[..2]).join(key)),
        "thumb" | "full" => Some(PathBuf::from("/media").join(key)),
        _ => None,
    }
}

pub(crate) fn archive_file(hash: &str) -> Option<PathBuf> {
    if !valid_sha(hash) {
        return None;
    }
    Some(PathBuf::from("/vault/sha256").join(&hash[..2]).join(hash))
}

async fn install(hash: &str, data: &[u8]) -> Result<(), ()> {
    if store::digest(data) != hash {
        return Err(());
    }
    let key = format!("{hash}-wp");
    let final_path = filename(&key).ok_or(())?;
    let dir = final_path.parent().ok_or(())?;
    fs::create_dir_all(dir).await.map_err(|_| ())?;
    if fs::canonicalize(dir).await.map_err(|_| ())? != dir {
        return Err(());
    }
    let tmp = dir.join(format!(".{}.part", Uuid::new_v4()));
    let result = async {
        let mut file = fs::OpenOptions::new()
            .create_new(true)
            .write(true)
            .open(&tmp)
            .await?;
        use tokio::io::AsyncWriteExt;
        file.write_all(data).await?;
        file.sync_all().await?;
        drop(file);
        match fs::hard_link(&tmp, &final_path).await {
            Ok(()) => {}
            Err(e) if e.kind() == std::io::ErrorKind::AlreadyExists => {}
            Err(e) => return Err(e),
        }
        fs::File::open(dir).await?.sync_all().await
    }
    .await;
    let _ = fs::remove_file(&tmp).await;
    result.map_err(|_| ())?;
    store::verified(&key, data.len() as i64, hash)
        .await
        .map_err(|_| ())?;
    Ok(())
}

pub async fn stage() -> bool {
    let mut reader = std::io::BufReader::new(std::io::stdin());
    loop {
        let mut line = String::new();
        if reader.by_ref().take(200).read_line(&mut line).is_err() || !line.ends_with('\n') {
            return false;
        }
        if line == "end\n" {
            return reader.fill_buf().is_ok_and(|r| r.is_empty());
        }
        let mut fields = line.trim_end().split(' ');
        let (Some(op), Some(key), Some(hash), Some(raw), None) = (
            fields.next(),
            fields.next(),
            fields.next(),
            fields.next(),
            fields.next(),
        ) else {
            return false;
        };
        let Ok(size) = raw.parse::<u64>() else {
            return false;
        };
        if size == 0 || size > MAX || !valid_sha(hash) || filename(key).is_none() {
            return false;
        }
        match op {
            "write" if key == format!("{hash}-wp") => {
                let mut data = vec![0; size as usize];
                if reader.read_exact(&mut data).is_err() || install(hash, &data).await.is_err() {
                    return false;
                }
            }
            "verify" => {
                if store::verified(key, size as i64, hash).await.is_err() {
                    return false;
                }
            }
            "vault" if key == format!("{hash}-wp") => {
                if store::read_verified(key, size as i64, hash, true)
                    .await
                    .is_err()
                {
                    return false;
                }
            }
            _ => return false,
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn keys_cannot_control_the_volume_or_directory() {
        let hash = "3f".repeat(32);
        let key = format!("{hash}-wp");
        assert_eq!(
            filename(&key).unwrap().to_str().unwrap(),
            format!("/media/wp/3f/{key}")
        );
        assert_eq!(
            archive_file(&hash).unwrap().to_str().unwrap(),
            format!("/vault/sha256/3f/{hash}")
        );
        for name in [
            "../secrets",
            "-wp",
            "aa-full",
            &key.to_uppercase(),
            &format!("{hash}-other"),
        ] {
            assert!(filename(name).is_none());
        }
        assert!(archive_file("not a hash").is_none());
    }
}
