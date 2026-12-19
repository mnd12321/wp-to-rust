//! The filename encodes the input identity. The manifest describes the bytes
//! actually delivered, including the orientation-corrected version and WebP.
use crate::{Fault, Result, domain::Document};
use axum::http::StatusCode;
use deadpool_postgres::{Pool, Transaction};
use sha2::{Digest, Sha256};
use std::io::ErrorKind;
use tokio::fs;
use uuid::Uuid;

const MAX_BYTES: u64 = 24 * 1024 * 1024;

pub fn unavailable() -> Fault {
    Fault(
        StatusCode::SERVICE_UNAVAILABLE,
        "이미지 원본을 확인할 수 없습니다. 파일 복구 후 다시 시도해 주세요.",
    )
}
pub fn digest(data: &[u8]) -> String {
    format!("{:x}", Sha256::digest(data))
}
fn path(key: &str) -> Result<String> {
    crate::transfer::filename(key)
        .and_then(|p| p.to_str().map(str::to_owned))
        .ok_or_else(unavailable)
}

async fn size_checked(key: &str) -> Result<(String, u64)> {
    let path = path(key)?;
    let meta = fs::symlink_metadata(&path)
        .await
        .map_err(|_| unavailable())?;
    if !meta.is_file() || !(1..=MAX_BYTES).contains(&meta.len()) {
        return Err(unavailable());
    }
    Ok((path, meta.len()))
}
pub async fn verified(key: &str, size: i64, hash: &str) -> Result<Vec<u8>> {
    read_verified(key, size, hash, false).await
}

/// Cold reads require a verified, owner-only database receipt. Never request an old origin on a miss.
pub async fn read_verified(key: &str, size: i64, hash: &str, external: bool) -> Result<Vec<u8>> {
    use crate::transfer;
    use tokio::io::AsyncReadExt;
    if size < 1 || size as u64 > transfer::MAX || !transfer::valid_sha(hash) {
        return Err(unavailable());
    }
    let target = if external {
        if key != format!("{hash}-wp") {
            return Err(unavailable());
        }
        transfer::archive_file(hash)
    } else {
        transfer::filename(key)
    }
    .ok_or_else(unavailable)?;
    let read = async {
        if fs::canonicalize(&target).await.map_err(|_| unavailable())? != target {
            return Err(unavailable());
        }
        let file = fs::File::open(&target).await.map_err(|_| unavailable())?;
        let info = file.metadata().await.map_err(|_| unavailable())?;
        if !info.is_file() || info.len() != size as u64 {
            return Err(unavailable());
        }
        let mut data = Vec::with_capacity(size as usize + 1);
        file.take(size as u64 + 1)
            .read_to_end(&mut data)
            .await
            .map_err(|_| unavailable())?;
        if data.len() != size as usize || digest(&data) != hash {
            return Err(unavailable());
        }
        Ok(data)
    };
    tokio::time::timeout(
        std::time::Duration::from_secs(if external { 12 } else { 6 }),
        read,
    )
    .await
    .map_err(|_| unavailable())?
}
async fn register(tx: &Transaction<'_>, key: &str, data: &[u8]) -> Result<()> {
    let hash = digest(data);
    let size = data.len() as i64;
    if tx.execute("INSERT INTO media_objects(object_key,sha256,byte_count) VALUES($1,$2,$3) ON CONFLICT DO NOTHING",
     &[&key,&hash,&size]).await?==0 &&
    tx.query_opt("SELECT 1 FROM media_objects WHERE object_key=$1 AND sha256=$2 AND byte_count=$3",&[&key,&hash,&size]).await?.is_none(){
  return Err(unavailable())
 }
    Ok(())
}
pub async fn install(tx: &Transaction<'_>, key: &str, data: &[u8]) -> Result<()> {
    let target = path(key)?;
    if !(1..=MAX_BYTES).contains(&(data.len() as u64)) {
        return Err(unavailable());
    }
    let temp = format!("/media/.{}.part", Uuid::new_v4());
    let result = async {
        fs::write(&temp, data).await?;
        fs::File::open(&temp).await?.sync_all().await?;
        match fs::hard_link(&temp, &target).await {
            Ok(()) => {}
            Err(e) if e.kind() == ErrorKind::AlreadyExists => {
                verified(key, data.len() as i64, &digest(data)).await?;
            }
            Err(e) => return Err(e.into()),
        }
        fs::File::open("/media").await?.sync_all().await?;
        register(tx, key, data).await
    }
    .await;
    let _ = fs::remove_file(&temp).await;
    result
}
// One-time enrollment of files created by the developer build before migration
// 005. New imports register the source checksum in their own transaction.
pub async fn enroll_legacy(pool: &Pool) -> Result<()> {
    let mut db = pool.get().await?;
    let tx = db.transaction().await?;
    let rows=tx.query("SELECT DISTINCT f.object_key FROM media_files f LEFT JOIN media_objects o USING(object_key) WHERE o.object_key IS NULL LIMIT 1000",&[]).await?;
    for row in rows {
        let key: &str = row.get(0);
        let (location, _) = size_checked(key).await?;
        let data = fs::read(location).await?;
        register(&tx, key, &data).await?;
    }
    tx.commit().await?;
    Ok(())
}
pub async fn ready(tx: &Transaction<'_>, doc: &Document) -> Result<()> {
    let ids = doc.media_ids();
    if ids.is_empty() {
        return Ok(());
    }
    let sizes: Vec<_> = doc
        .blocks
        .iter()
        .filter_map(|b| b.variant.as_ref())
        .collect();
    let rows=tx.query("SELECT DISTINCT f.object_key,o.sha256,o.byte_count,w.object_key IS NOT NULL FROM media_files f
       LEFT JOIN media_objects o USING(object_key) LEFT JOIN wp_offloaded w USING(object_key) WHERE f.media_id=ANY($1) AND (NOT f.variant OR f.path=ANY($2))",
       &[&ids,&sizes]).await?;
    if rows.is_empty() {
        return Err(unavailable());
    }
    for row in rows {
        let hash = row.get::<_, Option<&str>>(1).ok_or_else(unavailable)?;
        read_verified(row.get(0), row.get(2), hash, row.get(3)).await?;
    }
    Ok(())
}
