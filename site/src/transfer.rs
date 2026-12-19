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

// This is an offline optimization hint only. A valid historic file may be a
// format that we deliberately do not offer as part of a responsive family.
struct Sample {
    mime: &'static str,
    width: u32,
    height: u32,
    pixels: image::RgbaImage,
}
fn shape(data: &[u8]) -> Option<Sample> {
    use image::{
        DynamicImage, ImageDecoder, ImageFormat, ImageReader, Limits, metadata::Orientation,
    };
    use std::io::Cursor;
    let fmt = image::guess_format(data).ok()?;
    let mime = match fmt {
        ImageFormat::Jpeg => "image/jpeg",
        ImageFormat::Png => "image/png",
        ImageFormat::WebP => "image/webp",
        _ => return None,
    };
    let mut limits = Limits::default();
    limits.max_image_width = Some(12000);
    limits.max_image_height = Some(12000);
    limits.max_alloc = Some(160 * 1024 * 1024);
    let mut reader = ImageReader::with_format(Cursor::new(data), fmt);
    reader.limits(limits);
    let mut decoder = reader.into_decoder().ok()?;
    let (w, h) = decoder.dimensions();
    if w == 0
        || h == 0
        || u64::from(w) * u64::from(h) > 24_000_000
        || decoder.orientation().ok()? != Orientation::NoTransforms
    {
        return None;
    }
    match fmt {
        ImageFormat::WebP => {
            if image::codecs::webp::WebPDecoder::new(Cursor::new(data))
                .ok()?
                .has_animation()
            {
                return None;
            }
        }
        ImageFormat::Png
            if image::codecs::png::PngDecoder::new(Cursor::new(data))
                .ok()?
                .is_apng()
                .ok()? =>
        {
            return None;
        }
        _ => {}
    }
    // Fully decode both files. Only a small comparison grid lives across reads.
    let photo = DynamicImage::from_decoder(decoder).ok()?;
    Some(Sample {
        mime,
        width: w,
        height: h,
        pixels: photo.thumbnail_exact(w.min(16), h.min(16)).to_rgba8(),
    })
}

// Fail closed on differences in rotation, framing, transparency or colour.
// This screens out stale siblings, it does not establish pixel identity.
fn similar(original: &Sample, webp: &Sample) -> bool {
    if original.mime == "image/webp"
        || webp.mime != "image/webp"
        || (original.width, original.height) != (webp.width, webp.height)
    {
        return false;
    }
    let mut diff = 0_u32;
    for (a, b) in original.pixels.pixels().zip(webp.pixels.pixels()) {
        if a[3].abs_diff(b[3]) > 4 {
            return false;
        }
        for i in 0..3 {
            let delta = u32::from(a[i].abs_diff(b[i]));
            if delta > 32 {
                return false;
            }
            diff += delta;
        }
    }
    diff <= 18 * original.pixels.width() * original.pixels.height()
}

async fn sample(key: &str, hash: &str, size: u64) -> Result<Option<Sample>, ()> {
    let data = store::verified(key, size as i64, hash)
        .await
        .map_err(|_| ())?;
    Ok(shape(&data))
}

pub async fn stage() -> bool {
    let mut reader = std::io::BufReader::new(std::io::stdin());
    loop {
        let mut line = String::new();
        if reader.by_ref().take(320).read_line(&mut line).is_err() || !line.ends_with('\n') {
            return false;
        }
        if line == "end\n" {
            return reader.fill_buf().is_ok_and(|r| r.is_empty());
        }
        let mut fields = line.trim_end().split(' ');
        let (Some(op), Some(key), Some(hash), Some(raw)) =
            (fields.next(), fields.next(), fields.next(), fields.next())
        else {
            return false;
        };
        let Ok(size) = raw.parse::<u64>() else {
            return false;
        };
        if size == 0 || size > MAX || !valid_sha(hash) || filename(key).is_none() {
            return false;
        }
        if op != "pair" && fields.next().is_some() {
            return false;
        }
        match op {
            "write" if key == format!("{hash}-wp") => {
                let mut data = vec![0; size as usize];
                if reader.read_exact(&mut data).is_err() || install(hash, &data).await.is_err() {
                    return false;
                }
            }
            "pair" => {
                let (Some(other), Some(sha), Some(n), None) =
                    (fields.next(), fields.next(), fields.next(), fields.next())
                else {
                    return false;
                };
                let Ok(n) = n.parse::<u64>() else {
                    return false;
                };
                if n == 0 || n > MAX || !valid_sha(sha) || filename(other).is_none() {
                    return false;
                }
                let Ok(first) = sample(key, hash, size).await else {
                    return false;
                };
                let Ok(second) = sample(other, sha, n).await else {
                    return false;
                };
                match (first, second) {
                    (Some(base), Some(choice)) if n < size && similar(&base, &choice) => {
                        println!("{} {} {}", base.mime, base.width, base.height)
                    }
                    _ => println!("- 0 0"),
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
