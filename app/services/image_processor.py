from dataclasses import dataclass, field
from io import BytesIO
from pathlib import Path

VARIANT_TARGETS: list[tuple[str, int]] = [
    ("thumb", 320),
    ("medium", 800),
    ("large", 1600),
]

FORMAT_MAP: dict[str, tuple[str, str, str]] = {
    "webp": (".webp", "image/webp", "WEBP"),
    "avif": (".avif", "image/avif", "AVIF"),
    "jpeg": (".jpg", "image/jpeg", "JPEG"),
    "jpg": (".jpg", "image/jpeg", "JPEG"),
    "png": (".png", "image/png", "PNG"),
    "gif": (".gif", "image/gif", "GIF"),
}


@dataclass(frozen=True)
class OptimizationOptions:
    auto_convert_format: str = "webp"
    compression_quality: int = 82
    lossless: bool = False
    max_width: int = 4000
    max_height: int = 4000
    strip_exif: bool = True
    generate_variants: bool = True


@dataclass
class ProcessedVariant:
    name: str
    width: int
    height: int
    size_bytes: int
    content_type: str
    ext: str
    data: bytes


@dataclass
class ProcessedImage:
    filename: str
    content_type: str
    data: bytes
    width: int
    height: int
    original_size_bytes: int
    optimized_size_bytes: int
    exif_stripped: bool
    variants: list[ProcessedVariant] = field(default_factory=list)


def _normalize_mode_for_format(img, pil_fmt: str):
    if pil_fmt == "JPEG":
        return img.convert("RGB") if img.mode != "RGB" else img
    if pil_fmt == "WEBP":
        has_alpha = img.mode in ("RGBA", "LA", "PA") or (
            img.mode == "P" and "transparency" in getattr(img, "info", {})
        )
        target_mode = "RGBA" if has_alpha else "RGB"
        return img.convert(target_mode) if img.mode != target_mode else img
    if pil_fmt == "AVIF" and img.mode not in ("RGB", "RGBA"):
        return img.convert("RGBA" if "A" in img.mode else "RGB")
    return img


def _encode_pil_image(
    img,
    pil_fmt: str,
    quality: int,
    lossless: bool,
    exif_bytes: bytes | None,
) -> bytes:
    save_img = _normalize_mode_for_format(img, pil_fmt)
    save_kwargs: dict[str, object] = {}
    if pil_fmt in ("WEBP", "JPEG", "AVIF"):
        save_kwargs["quality"] = max(1, min(100, quality))
    if pil_fmt == "WEBP":
        save_kwargs["lossless"] = lossless
        save_kwargs["method"] = 4
    if exif_bytes and pil_fmt in ("JPEG", "WEBP", "PNG"):
        save_kwargs["exif"] = exif_bytes
    out = BytesIO()
    try:
        save_img.save(out, format=pil_fmt, **save_kwargs)
    except Exception:
        save_kwargs.pop("exif", None)
        out = BytesIO()
        save_img.save(out, format=pil_fmt, **save_kwargs)
    return out.getvalue()


def process_image_bytes(
    raw_bytes: bytes,
    original_filename: str,
    original_content_type: str,
    options: OptimizationOptions,
) -> ProcessedImage:
    """Process image bytes with default .webp conversion, EXIF/GPS stripping, resizing, and responsive variants."""
    original_size = len(raw_bytes)
    try:
        from PIL import Image as PilImage, ImageOps
    except ImportError:
        return ProcessedImage(
            filename=original_filename,
            content_type=original_content_type or "application/octet-stream",
            data=raw_bytes,
            width=0,
            height=0,
            original_size_bytes=original_size,
            optimized_size_bytes=original_size,
            exif_stripped=False,
            variants=[],
        )

    try:
        with PilImage.open(BytesIO(raw_bytes)) as src:
            raw_exif: bytes | None = None
            if not options.strip_exif:
                exif_from_info = src.info.get("exif")
                if isinstance(exif_from_info, bytes) and exif_from_info:
                    raw_exif = exif_from_info

            detected_fmt = (src.format or "").lower()
            requested = (options.auto_convert_format or "webp").lower()
            target_key = detected_fmt if requested == "original" else requested
            if target_key not in FORMAT_MAP:
                target_key = "webp"
            ext, content_type, pil_fmt = FORMAT_MAP[target_key]

            # Auto-orient and drop EXIF/GPS/PII when strip_exif is enabled
            if options.strip_exif:
                working = ImageOps.exif_transpose(src)
                working = _normalize_mode_for_format(working, pil_fmt)
                # Copy pixel data into a clean image without metadata info dictionary
                clean_img = PilImage.new(working.mode, working.size)
                clean_img.paste(working)
                working = clean_img
            else:
                working = src.copy()

            max_w = max(64, int(options.max_width))
            max_h = max(64, int(options.max_height))
            if working.width > max_w or working.height > max_h:
                working.thumbnail((max_w, max_h), PilImage.Resampling.LANCZOS)

            primary_bytes = _encode_pil_image(
                working,
                pil_fmt=pil_fmt,
                quality=options.compression_quality,
                lossless=options.lossless,
                exif_bytes=None if options.strip_exif else raw_exif,
            )
            primary_w, primary_h = working.size

            variants: list[ProcessedVariant] = []
            if options.generate_variants and pil_fmt != "GIF":
                for variant_name, max_variant_w in VARIANT_TARGETS:
                    if primary_w <= max_variant_w and variant_name != "thumb":
                        continue
                    try:
                        var_img = working.copy()
                        if var_img.width > max_variant_w:
                            ratio = max_variant_w / float(var_img.width)
                            var_h = max(1, int(round(var_img.height * ratio)))
                            var_img = var_img.resize((max_variant_w, var_h), PilImage.Resampling.LANCZOS)
                        var_bytes = _encode_pil_image(
                            var_img,
                            pil_fmt=pil_fmt,
                            quality=options.compression_quality,
                            lossless=options.lossless,
                            exif_bytes=None if options.strip_exif else raw_exif,
                        )
                        variants.append(
                            ProcessedVariant(
                                name=variant_name,
                                width=var_img.width,
                                height=var_img.height,
                                size_bytes=len(var_bytes),
                                content_type=content_type,
                                ext=ext,
                                data=var_bytes,
                            )
                        )
                    except Exception:
                        continue

            stem = Path(original_filename).stem or "upload"
            return ProcessedImage(
                filename=f"{stem}{ext}",
                content_type=content_type,
                data=primary_bytes,
                width=primary_w,
                height=primary_h,
                original_size_bytes=original_size,
                optimized_size_bytes=len(primary_bytes),
                exif_stripped=bool(options.strip_exif),
                variants=variants,
            )
    except Exception:
        return ProcessedImage(
            filename=original_filename,
            content_type=original_content_type or "application/octet-stream",
            data=raw_bytes,
            width=0,
            height=0,
            original_size_bytes=original_size,
            optimized_size_bytes=original_size,
            exif_stripped=False,
            variants=[],
        )
