use crate::domain::Check;
use image::{DynamicImage, ImageDecoder, ImageFormat, ImageReader, Limits, imageops::FilterType};
use sha2::{Digest, Sha256};
use std::io::Cursor;
pub const MAX_FILE: usize = 12 * 1024 * 1024;
pub struct Upload {
    pub width: u32,
    pub height: u32,
    pub hash: String,
    pub full: Vec<u8>,
    pub thumbnail: Vec<u8>,
    pub extension: &'static str,
    pub mime: &'static str,
}
fn encode(img: &DynamicImage, kind: ImageFormat) -> Check<Vec<u8>> {
    let mut out = Cursor::new(Vec::new());
    if kind == ImageFormat::Jpeg {
        let rgb = img.to_rgb8();
        image::codecs::jpeg::JpegEncoder::new_with_quality(&mut out, 89)
            .encode_image(&rgb)
            .map_err(|_| "JPEG 변환 실패")?;
    } else {
        img.write_to(&mut out, kind)
            .map_err(|_| "이미지 변환 실패")?;
    }
    Ok(out.into_inner())
}
pub fn transcode(bytes: &[u8], mime: &str) -> Check<Upload> {
    if bytes.is_empty() || bytes.len() > MAX_FILE {
        return Err("12MB 이하의 사진을 선택해 주세요.");
    }
    let err = "정상적인 JPG, PNG, WebP 사진을 선택해 주세요.";
    let fmt = image::guess_format(bytes).map_err(|_| err)?;
    let (extension, actual) = match fmt {
        ImageFormat::Jpeg => ("jpg", "image/jpeg"),
        ImageFormat::Png => ("png", "image/png"),
        ImageFormat::WebP => ("webp", "image/webp"),
        _ => return Err(err),
    };
    if !mime.eq_ignore_ascii_case(actual) {
        return Err("파일 형식이 실제 이미지와 다릅니다.");
    }
    let mut reader = ImageReader::with_format(Cursor::new(bytes), fmt);
    let mut limits = Limits::default();
    limits.max_image_width = Some(12000);
    limits.max_image_height = Some(12000);
    limits.max_alloc = Some(160 * 1024 * 1024);
    reader.limits(limits);
    let mut decoder = reader.into_decoder().map_err(|_| err)?;
    let (w, h) = decoder.dimensions();
    if w == 0 || h == 0 || u64::from(w) * u64::from(h) > 24_000_000 {
        return Err("2,400만 화소 이하의 이미지를 선택해 주세요.");
    }
    let orient = decoder.orientation().map_err(|_| err)?;
    let mut decoded = DynamicImage::from_decoder(decoder).map_err(|_| err)?;
    decoded.apply_orientation(orient);
    if decoded.width() > 2048 || decoded.height() > 4096 {
        decoded = decoded.resize(2048, 4096, FilterType::Triangle)
    }
    let width = decoded.width();
    let height = decoded.height();
    let thumb = if width > 480 || height > 480 {
        decoded.thumbnail(480, 480)
    } else {
        decoded.clone()
    };
    let full = encode(&decoded, fmt)?;
    if full.len() > 24 * 1024 * 1024 {
        return Err("변환한 파일이 너무 큽니다.");
    }
    Ok(Upload {
        width,
        height,
        hash: format!("{:x}", Sha256::digest(bytes)),
        thumbnail: encode(&thumb, ImageFormat::WebP)?,
        full,
        extension,
        mime: actual,
    })
}
