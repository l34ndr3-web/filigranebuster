#!/usr/bin/env python
"""Detect and remove watermarks from every image in a directory.

Three detection strategies, selectable with --mode:

  multi   Compare all images of the same pixel size to find a region that is
          nearly identical across the whole batch (typical of a logo/text
          watermark stamped at a fixed position by the same tool). Works
          best when you have many images sharing one watermark.

  color   Per-image detection based on color/brightness (works for pale,
          semi-transparent watermarks such as light-gray or white text/logo
          overlays). Tunable with --color-min/--color-max and --edge.

  rect    You already know where the watermark is; give its bounding box
          with --rect x,y,w,h (applied to every image, or --region to just
          restrict search area for the other modes).

  auto (default) tries "multi" first (if enough same-size images share a
          stable region), and falls back to "color" per image otherwise.

Removal is done with OpenCV inpainting (Telea or Navier-Stokes), which fills
the masked area using surrounding pixels. Results depend heavily on the
watermark type; use --mask-only first to inspect/tune detection before
committing to a full run.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import cv2
import numpy as np

IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".bmp", ".tif", ".tiff", ".webp"}


def parse_rect(value: str) -> tuple[int, int, int, int]:
    try:
        x, y, w, h = (int(v) for v in value.split(","))
    except ValueError as exc:
        raise argparse.ArgumentTypeError(
            "expected format x,y,w,h (e.g. 10,10,200,60)"
        ) from exc
    return x, y, w, h


def find_images(input_dir: Path) -> list[Path]:
    return sorted(
        p
        for p in input_dir.iterdir()
        if p.is_file() and p.suffix.lower() in IMAGE_EXTENSIONS
    )


def rect_mask(shape: tuple[int, int], rect: tuple[int, int, int, int]) -> np.ndarray:
    h, w = shape
    x, y, rw, rh = rect
    mask = np.zeros((h, w), dtype=np.uint8)
    x0, y0 = max(0, x), max(0, y)
    x1, y1 = min(w, x + rw), min(h, y + rh)
    mask[y0:y1, x0:x1] = 255
    return mask


def apply_region(mask: np.ndarray, region: tuple[int, int, int, int] | None) -> np.ndarray:
    if region is None:
        return mask
    restricted = np.zeros_like(mask)
    rx, ry, rw, rh = region
    h, w = mask.shape
    x0, y0 = max(0, rx), max(0, ry)
    x1, y1 = min(w, rx + rw), min(h, ry + rh)
    restricted[y0:y1, x0:x1] = mask[y0:y1, x0:x1]
    return restricted


def detect_mask_color(
    img: np.ndarray,
    color_min: int,
    color_max: int,
    edge_dilate: int,
    region: tuple[int, int, int, int] | None,
) -> np.ndarray:
    """Detect pale/semi-transparent overlays (light text/logo, with or without
    a solid background box).

    A component of matching brightness is kept whole when either:
      - it is mostly solid (high fill-ratio inside its bounding box), which
        catches a uniform watermark box's interior even though that interior
        has no edges of its own, or
      - it overlaps real edges, which catches bare text/logo strokes that
        don't fill a box.
    A brightness match with neither trait (e.g. a patch of sky) is dropped.
    """
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    h_img, w_img = gray.shape

    brightness_mask = cv2.inRange(gray, color_min, color_max)
    # Close small holes (e.g. darker text sitting inside a bright box) so the
    # box forms one solid component instead of a hollow ring.
    brightness_closed = cv2.morphologyEx(
        brightness_mask, cv2.MORPH_CLOSE, np.ones((9, 9), np.uint8), iterations=2
    )

    edges = cv2.Canny(gray, 40, 120)
    edges = cv2.dilate(edges, np.ones((edge_dilate, edge_dilate), np.uint8))

    n, labels, stats, _ = cv2.connectedComponentsWithStats(brightness_closed, connectivity=8)
    mask = np.zeros_like(brightness_mask)
    max_area = 0.12 * h_img * w_img
    for i in range(1, n):
        area = stats[i, cv2.CC_STAT_AREA]
        if area < 30 or area > max_area:
            continue
        w, h = stats[i, cv2.CC_STAT_WIDTH], stats[i, cv2.CC_STAT_HEIGHT]
        fill_ratio = area / (w * h) if w * h else 0
        comp = labels == i
        edge_density = np.count_nonzero(edges[comp]) / area
        if fill_ratio >= 0.85 or edge_density >= 0.12:
            mask[comp] = 255

    mask = cv2.dilate(mask, np.ones((3, 3), np.uint8), iterations=1)
    return apply_region(mask, region)


def detect_mask_multi(
    images: list[np.ndarray],
    region: tuple[int, int, int, int] | None,
    std_percentile: float,
    edge_consistency_thresh: float,
    min_pixels: int,
) -> np.ndarray | None:
    """Find a region that stays visually constant across many different photos.

    Uses a percentile-based std threshold (rather than a fixed value) so it
    self-calibrates to how noisy/varied the batch is, combined with a vote
    on edges appearing at the same location in most images (a real photo's
    edges move from image to image; a stamped watermark's do not).

    Returns one shared mask (same shape as the images) or None if no stable
    region beyond `min_pixels` was found.
    """
    if len(images) < 3:
        return None

    grays = [cv2.cvtColor(im, cv2.COLOR_BGR2GRAY).astype(np.float32) for im in images]
    stack = np.stack(grays, axis=0)
    std = stack.std(axis=0)

    std_cutoff = np.percentile(std, std_percentile)
    low_std = (std <= std_cutoff).astype(np.uint8) * 255

    # Vote on edges with only light dilation, so we require an edge at
    # (nearly) the *same* pixel in most images. Natural photo texture moves
    # around from image to image, so it rarely survives this; a stamped
    # watermark's edges sit at the exact same coordinates every time.
    edge_votes = np.zeros(stack.shape[1:], dtype=np.float32)
    for g in grays:
        e = cv2.Canny(g.astype(np.uint8), 30, 100)
        e = cv2.dilate(e, np.ones((2, 2), np.uint8))
        edge_votes += (e > 0)
    edge_consistency = edge_votes / len(grays)
    consistent_edges = (edge_consistency > edge_consistency_thresh).astype(np.uint8) * 255

    mask = cv2.bitwise_and(low_std, consistent_edges)
    mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, np.ones((7, 7), np.uint8), iterations=2)
    mask = cv2.dilate(mask, np.ones((3, 3), np.uint8))
    mask = apply_region(mask, region)

    # A stamped watermark forms one (or a few) sizeable contiguous blob(s);
    # drop small speckles left over from incidental cross-image agreement.
    n, labels, stats, _ = cv2.connectedComponentsWithStats(mask, connectivity=8)
    if n > 1:
        largest = stats[1:, cv2.CC_STAT_AREA].max()
        keep_thresh = max(40, 0.25 * largest)
        cleaned = np.zeros_like(mask)
        for i in range(1, n):
            if stats[i, cv2.CC_STAT_AREA] >= keep_thresh:
                cleaned[labels == i] = 255
        mask = cleaned

    if cv2.countNonZero(mask) < min_pixels:
        return None
    return mask


def fill_bounding_boxes(
    mask: np.ndarray, close_kernel: int, min_area: int, max_area_frac: float
) -> np.ndarray:
    """Replace each blob in the mask with its solid bounding rectangle.

    Text drawn on a solid-colored watermark box is only detected at its
    edges/strokes, leaving the box's uniform interior (and often a margin
    around the text) untouched -> inpainting just repaints it from itself
    and the box survives. Closing gaps and filling the bounding rect of
    each resulting blob captures the whole box, not just the letters.

    Blobs whose bounding box would exceed `max_area_frac` of the image are
    left untouched instead of filled: closing can accidentally bridge
    several unrelated bright regions in a busy photo into one giant contour,
    and blindly filling its bounding box would wipe out real content.
    """
    if cv2.countNonZero(mask) == 0:
        return mask

    h_img, w_img = mask.shape
    max_area = max_area_frac * h_img * w_img

    closed = cv2.morphologyEx(
        mask, cv2.MORPH_CLOSE, np.ones((close_kernel, close_kernel), np.uint8), iterations=2
    )
    contours, _ = cv2.findContours(closed, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)

    result = mask.copy()
    for c in contours:
        if cv2.contourArea(c) < min_area:
            continue
        x, y, w, h = cv2.boundingRect(c)
        if w * h > max_area:
            continue  # implausibly large for a watermark; keep original detection as-is
        result[y : y + h, x : x + w] = 255
    return result


def inpaint(img: np.ndarray, mask: np.ndarray, radius: int, method: str) -> np.ndarray:
    flag = cv2.INPAINT_TELEA if method == "telea" else cv2.INPAINT_NS
    return cv2.inpaint(img, mask, radius, flag)


def load_bgr(path: Path) -> np.ndarray | None:
    data = np.fromfile(str(path), dtype=np.uint8)  # handles non-ASCII paths on Windows
    img = cv2.imdecode(data, cv2.IMREAD_COLOR)
    return img


def save_bgr(path: Path, img: np.ndarray) -> None:
    ext = path.suffix
    ok, buf = cv2.imencode(ext, img)
    if not ok:
        raise RuntimeError(f"failed to encode {path}")
    buf.tofile(str(path))


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Detect and remove watermarks from all images in a directory.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    parser.add_argument("input_dir", type=Path, help="directory of images to process")
    parser.add_argument("output_dir", type=Path, help="directory to write cleaned images to")
    parser.add_argument(
        "--mode",
        choices=["auto", "multi", "color", "rect"],
        default="auto",
        help="detection strategy (default: auto)",
    )
    parser.add_argument(
        "--rect",
        type=parse_rect,
        help="fixed watermark box x,y,w,h in pixels, used with --mode rect",
    )
    parser.add_argument(
        "--region",
        type=parse_rect,
        help="restrict detection search to x,y,w,h (speeds up / focuses multi & color modes)",
    )
    parser.add_argument(
        "--color-min", type=int, default=180,
        help="min grayscale value considered part of a pale watermark (default: 180)",
    )
    parser.add_argument(
        "--color-max", type=int, default=250,
        help="max grayscale value considered part of a pale watermark (default: 250)",
    )
    parser.add_argument(
        "--edge-dilate", type=int, default=5,
        help="edge dilation kernel size for color mode (default: 5)",
    )
    parser.add_argument(
        "--std-percentile", type=float, default=15.0,
        help="pixels within this bottom percentile of cross-image std-dev are "
             "considered 'constant' in multi mode (default: 15.0)",
    )
    parser.add_argument(
        "--edge-consistency", type=float, default=0.8,
        help="fraction of images that must show an edge at a pixel for it to "
             "count as part of a stamped watermark in multi mode (default: 0.8)",
    )
    parser.add_argument(
        "--inpaint-radius", type=int, default=4,
        help="inpainting search radius in pixels (default: 4)",
    )
    parser.add_argument(
        "--inpaint-method", choices=["telea", "ns"], default="telea",
        help="inpainting algorithm (default: telea)",
    )
    parser.add_argument(
        "--mask-only", action="store_true",
        help="don't inpaint; instead write the detected mask (white = removed) for tuning",
    )
    parser.add_argument(
        "--dilate", type=int, default=0,
        help="extra dilation (pixels) applied to the final mask before inpainting",
    )
    parser.add_argument(
        "--no-box-fill", action="store_true",
        help="disable filling the full bounding rectangle of each detected blob "
             "(disable if your watermark is scattered/non-rectangular, e.g. a "
             "tiled diagonal pattern)",
    )
    parser.add_argument(
        "--box-close", type=int, default=15,
        help="kernel size used to bridge gaps (e.g. between text and its "
             "background box) before computing bounding rectangles (default: 15)",
    )
    parser.add_argument(
        "--box-max-area-frac", type=float, default=0.08,
        help="skip box-filling a blob whose bounding rectangle would exceed this "
             "fraction of the image area, to avoid runaway merges in busy photos "
             "(default: 0.08)",
    )
    args = parser.parse_args()

    input_dir: Path = args.input_dir
    output_dir: Path = args.output_dir

    if not input_dir.is_dir():
        parser.error(f"input directory not found: {input_dir}")
    if args.mode == "rect" and args.rect is None:
        parser.error("--mode rect requires --rect x,y,w,h")

    output_dir.mkdir(parents=True, exist_ok=True)

    paths = find_images(input_dir)
    if not paths:
        print(f"No images found in {input_dir} (looked for {sorted(IMAGE_EXTENSIONS)})")
        return 1

    print(f"Found {len(paths)} image(s) in {input_dir}")

    loaded: dict[Path, np.ndarray] = {}
    for p in paths:
        img = load_bgr(p)
        if img is None:
            print(f"  ! skipping unreadable file: {p.name}")
            continue
        loaded[p] = img

    shared_mask = None
    shared_shape = None
    if args.mode in ("auto", "multi"):
        by_shape: dict[tuple[int, int], list[Path]] = {}
        for p, img in loaded.items():
            by_shape.setdefault(img.shape[:2], []).append(p)
        if by_shape:
            largest_shape, group = max(by_shape.items(), key=lambda kv: len(kv[1]))
            if len(group) >= 3:
                imgs = [loaded[p] for p in group]
                mask = detect_mask_multi(
                    imgs, args.region, args.std_percentile, args.edge_consistency, min_pixels=200
                )
                if mask is not None:
                    shared_mask = mask
                    shared_shape = largest_shape
                    print(
                        f"  multi-image detection: stable watermark region found "
                        f"across {len(group)} images of size {largest_shape[1]}x{largest_shape[0]}"
                    )
        if shared_mask is None and args.mode == "multi":
            print("  ! multi mode found no stable region; try --mode color or --mode rect")
            return 1

    processed = 0
    for p, img in loaded.items():
        h, w = img.shape[:2]

        if args.mode == "rect":
            mask = rect_mask((h, w), args.rect)
        elif args.mode == "multi":
            mask = shared_mask if img.shape[:2] == shared_shape else detect_mask_color(
                img, args.color_min, args.color_max, args.edge_dilate, args.region
            )
        elif args.mode == "color":
            mask = detect_mask_color(img, args.color_min, args.color_max, args.edge_dilate, args.region)
        else:  # auto
            if shared_mask is not None and img.shape[:2] == shared_shape:
                mask = shared_mask
            else:
                mask = detect_mask_color(img, args.color_min, args.color_max, args.edge_dilate, args.region)

        if not args.no_box_fill:
            mask = fill_bounding_boxes(mask, args.box_close, min_area=40, max_area_frac=args.box_max_area_frac)

        if args.dilate > 0:
            mask = cv2.dilate(mask, np.ones((args.dilate, args.dilate), np.uint8))

        out_path = output_dir / p.name

        if args.mask_only:
            save_bgr(out_path.with_suffix(".mask.png"), cv2.cvtColor(mask, cv2.COLOR_GRAY2BGR))
            processed += 1
            continue

        if cv2.countNonZero(mask) == 0:
            print(f"  ! no watermark detected in {p.name}, copying as-is")
            save_bgr(out_path, img)
            continue

        cleaned = inpaint(img, mask, args.inpaint_radius, args.inpaint_method)
        save_bgr(out_path, cleaned)
        processed += 1
        print(f"  ok {p.name} ({cv2.countNonZero(mask)} px removed)")

    print(f"Done: {processed}/{len(loaded)} image(s) written to {output_dir}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
