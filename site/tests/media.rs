use econmingle::media::transcode;
use image::{GenericImageView, ImageBuffer, ImageFormat, Rgb};
use std::io::Cursor;
#[test]
fn uploads_are_decoded_and_have_a_deterministic_fingerprint() {
    let mut file = Cursor::new(vec![]);
    ImageBuffer::from_pixel(880, 440, Rgb([56u8, 87, 29]))
        .write_to(&mut file, ImageFormat::Png)
        .unwrap();
    let decoded = transcode(file.get_ref(), "image/png").unwrap();
    assert_eq!((decoded.width, decoded.height), (880, 440));
    assert_eq!(decoded.hash.len(), 64);
    assert_eq!(
        decoded.hash,
        transcode(file.get_ref(), "image/png").unwrap().hash
    );
    assert_eq!(
        image::load_from_memory(&decoded.thumbnail)
            .unwrap()
            .dimensions(),
        (480, 240)
    );
    assert!(transcode(file.get_ref(), "image/jpeg").is_err());
}
#[test]
fn file_extension_or_declared_type_cannot_bypass_validation() {
    for f in [
        b"<svg><script/></svg>".as_slice(),
        b"not a photo",
        b"",
        b"GIF89a",
    ] {
        assert!(transcode(f, "image/png").is_err());
    }
}
