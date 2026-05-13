from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageFont, ImageOps

from paintora.models import GenerationResult, GenerationSettings, PaletteEntry
from paintora.palettes import POPULAR_64_PALETTE_NAME, get_palette, nearest_color_name, rgb_to_hex

ProgressCallback = Callable[[int, str], None] | None


def generate_paint_by_numbers(
    source_path: str | Path,
    settings: GenerationSettings,
    progress: ProgressCallback = None,
) -> GenerationResult:
    source = Path(source_path)
    report(progress, 5, "Загрузка изображения")
    image = Image.open(source)
    image = ImageOps.exif_transpose(image).convert("RGB")

    report(progress, 12, "Подготовка изображения")
    image = resize_for_processing(image, settings.detail)
    image = preprocess_image(image, settings)
    pixels = np.asarray(image, dtype=np.uint8)

    report(progress, 28, "Сокращение палитры")
    labels, palette = quantize_image(pixels, settings)

    report(progress, 52, "Очистка мелких областей")
    labels = smooth_labels(labels, settings.smoothing)
    labels, palette = compact_labels(labels, palette)
    labels, palette = merge_small_regions(labels, palette, settings.detail)
    labels, palette = compact_labels(labels, palette)
    labels, palette = order_palette_by_usage(labels, palette)

    report(progress, 72, "Построение контуров")
    preview_image = labels_to_preview(labels, palette)
    outline_image, region_counts = labels_to_outline(labels, settings.outline_width)

    report(progress, 88, "Расстановка номеров")
    draw_numbers(outline_image, labels, settings.detail)
    palette_entries = build_palette_entries(labels, palette, region_counts, settings.palette_name)

    report(progress, 100, "Готово")
    return GenerationResult(
        source_path=source,
        settings=settings,
        outline_image=outline_image,
        preview_image=preview_image,
        palette=palette_entries,
    )


def report(progress: ProgressCallback, value: int, message: str) -> None:
    if progress:
        progress(value, message)


def resize_for_processing(image: Image.Image, detail: int) -> Image.Image:
    max_side = int(np.interp(detail, [1, 10], [900, 2300]))
    width, height = image.size
    current_max = max(width, height)
    if current_max <= max_side:
        return image.copy()
    ratio = max_side / current_max
    new_size = (max(1, int(width * ratio)), max(1, int(height * ratio)))
    return image.resize(new_size, Image.Resampling.LANCZOS)


def preprocess_image(image: Image.Image, settings: GenerationSettings) -> Image.Image:
    prepared = image
    if settings.enhance_image:
        prepared = ImageOps.autocontrast(prepared)
        prepared = ImageEnhance.Contrast(prepared).enhance(1.08)
        prepared = prepared.filter(ImageFilter.UnsharpMask(radius=1.2, percent=120, threshold=3))

    if settings.focus_subject:
        prepared = soften_outer_area(prepared)

    style = settings.style
    if style in {"Комикс", "Мультяшный", "Аниме"}:
        arr = cv2.cvtColor(np.asarray(prepared), cv2.COLOR_RGB2BGR)
        arr = cv2.bilateralFilter(arr, d=7, sigmaColor=55, sigmaSpace=55)
        prepared = Image.fromarray(cv2.cvtColor(arr, cv2.COLOR_BGR2RGB))
    elif style == "Акварель":
        prepared = prepared.filter(ImageFilter.GaussianBlur(radius=0.7))
        prepared = ImageEnhance.Color(prepared).enhance(0.94)
    elif style == "Масло":
        prepared = prepared.filter(ImageFilter.MedianFilter(size=3))
        prepared = ImageEnhance.Contrast(prepared).enhance(1.04)
    elif style == "Пиксель-арт":
        width, height = prepared.size
        scale = max(1, min(width, height) // 180)
        small = prepared.resize((max(1, width // scale), max(1, height // scale)), Image.Resampling.BOX)
        prepared = small.resize((width, height), Image.Resampling.NEAREST)

    return prepared


def soften_outer_area(image: Image.Image) -> Image.Image:
    width, height = image.size
    blurred = image.filter(ImageFilter.GaussianBlur(radius=max(2, int(max(width, height) * 0.006))))
    yy, xx = np.mgrid[0:height, 0:width]
    cx, cy = width / 2, height / 2
    rx, ry = width * 0.33, height * 0.39
    distance = ((xx - cx) / rx) ** 2 + ((yy - cy) / ry) ** 2
    mask = np.clip((1.35 - distance) / 0.6, 0, 1)[..., None]
    sharp = np.asarray(image, dtype=np.float32)
    soft = np.asarray(blurred, dtype=np.float32)
    blended = sharp * mask + soft * (1 - mask)
    return Image.fromarray(np.clip(blended, 0, 255).astype(np.uint8), mode="RGB")


def quantize_image(
    pixels: np.ndarray,
    settings: GenerationSettings,
) -> tuple[np.ndarray, list[tuple[str, tuple[int, int, int]]]]:
    color_count = max(2, min(96, int(settings.color_count)))
    labels, centers = kmeans_quantize(pixels, color_count)
    counts = np.bincount(labels.reshape(-1), minlength=len(centers))

    if not settings.use_popular_colors:
        palette = [
            (nearest_color_name(rgb_tuple(center), settings.palette_name), rgb_tuple(center))
            for center in centers
        ]
        return labels, palette

    selected = choose_popular_colors(centers, counts, POPULAR_64_PALETTE_NAME, color_count)
    selected_colors = np.asarray([rgb for _, rgb in selected], dtype=np.uint8)
    popular_labels = assign_nearest(pixels.reshape(-1, 3), selected_colors).reshape(pixels.shape[:2])
    return popular_labels, selected


def kmeans_quantize(pixels: np.ndarray, color_count: int) -> tuple[np.ndarray, np.ndarray]:
    flat = pixels.reshape(-1, 3).astype(np.float32)
    sample_size = min(240_000, len(flat))
    rng = np.random.default_rng(42)
    if len(flat) > sample_size:
        indices = rng.choice(len(flat), sample_size, replace=False)
        sample = flat[indices]
    else:
        sample = flat

    unique_estimate = min(color_count, max(1, len(sample)))
    criteria = (cv2.TERM_CRITERIA_EPS + cv2.TERM_CRITERIA_MAX_ITER, 45, 0.45)
    _compactness, _sample_labels, centers = cv2.kmeans(
        sample,
        unique_estimate,
        None,
        criteria,
        2,
        cv2.KMEANS_PP_CENTERS,
    )
    centers = np.clip(centers, 0, 255).astype(np.uint8)
    labels = assign_nearest(flat, centers).reshape(pixels.shape[:2])
    return labels, centers


def assign_nearest(flat_pixels: np.ndarray, centers: np.ndarray) -> np.ndarray:
    flat = flat_pixels.astype(np.int32, copy=False)
    palette = centers.astype(np.int32, copy=False)
    labels = np.empty(len(flat), dtype=np.uint16)
    chunk_size = 100_000
    for start in range(0, len(flat), chunk_size):
        chunk = flat[start : start + chunk_size]
        delta = chunk[:, None, :] - palette[None, :, :]
        distances = np.sum(delta * delta, axis=2)
        labels[start : start + len(chunk)] = np.argmin(distances, axis=1)
    return labels


def choose_popular_colors(
    centers: np.ndarray,
    counts: np.ndarray,
    palette_name: str,
    color_count: int,
) -> list[tuple[str, tuple[int, int, int]]]:
    available = get_palette(palette_name)
    available_colors = np.asarray([rgb for _, rgb in available], dtype=np.int32)
    chosen: list[int] = []
    chosen_set: set[int] = set()
    center_order = np.argsort(-counts)

    for center_index in center_order:
        center = centers[center_index].astype(np.int32)
        delta = available_colors - center
        distances = np.sum(delta * delta, axis=1)
        for palette_index in np.argsort(distances):
            if int(palette_index) not in chosen_set:
                chosen.append(int(palette_index))
                chosen_set.add(int(palette_index))
                break
        if len(chosen) >= color_count:
            break

    if len(chosen) < color_count:
        for palette_index in range(len(available)):
            if palette_index not in chosen_set:
                chosen.append(palette_index)
                chosen_set.add(palette_index)
            if len(chosen) >= color_count:
                break

    return [available[index] for index in chosen]


def smooth_labels(labels: np.ndarray, smoothing: int) -> np.ndarray:
    if smoothing <= 0:
        return labels.astype(np.uint16, copy=False)
    result = labels.astype(np.uint8, copy=False)
    passes = min(3, max(1, smoothing))
    kernel_size = 3 if smoothing <= 2 else 5
    for _ in range(passes):
        result = cv2.medianBlur(result, kernel_size)
    return result.astype(np.uint16)


def merge_small_regions(
    labels: np.ndarray,
    palette: list[tuple[str, tuple[int, int, int]]],
    detail: int,
) -> tuple[np.ndarray, list[tuple[str, tuple[int, int, int]]]]:
    min_area = int(np.interp(detail, [1, 10], [950, 35]))
    min_area = max(20, min_area)
    result = labels.astype(np.uint16, copy=True)
    kernel = np.ones((3, 3), np.uint8)

    for _ in range(3):
        changed = False
        for color_index in range(len(palette)):
            mask = (result == color_index).astype(np.uint8)
            if mask.sum() == 0:
                continue
            component_count, component_map, stats, _centroids = cv2.connectedComponentsWithStats(mask, 8)
            for component_id in range(1, component_count):
                area = int(stats[component_id, cv2.CC_STAT_AREA])
                if area >= min_area:
                    continue
                component_mask = component_map == component_id
                dilated = cv2.dilate(component_mask.astype(np.uint8), kernel, iterations=1).astype(bool)
                ring = dilated & ~component_mask
                neighbors = result[ring]
                neighbors = neighbors[neighbors != color_index]
                if neighbors.size == 0:
                    continue
                replacement = int(np.bincount(neighbors.astype(np.int32)).argmax())
                result[component_mask] = replacement
                changed = True
        if not changed:
            break
    return result, palette


def compact_labels(
    labels: np.ndarray,
    palette: list[tuple[str, tuple[int, int, int]]],
) -> tuple[np.ndarray, list[tuple[str, tuple[int, int, int]]]]:
    used = np.unique(labels)
    mapping = np.zeros(int(labels.max()) + 1, dtype=np.uint16)
    for new_index, old_index in enumerate(used):
        mapping[int(old_index)] = new_index
    compacted = mapping[labels]
    compacted_palette = [palette[int(index)] for index in used if int(index) < len(palette)]
    return compacted, compacted_palette


def order_palette_by_usage(
    labels: np.ndarray,
    palette: list[tuple[str, tuple[int, int, int]]],
) -> tuple[np.ndarray, list[tuple[str, tuple[int, int, int]]]]:
    counts = np.bincount(labels.reshape(-1), minlength=len(palette))
    order = np.argsort(-counts)
    mapping = np.zeros(len(order), dtype=np.uint16)
    for new_index, old_index in enumerate(order):
        mapping[int(old_index)] = new_index
    return mapping[labels], [palette[int(index)] for index in order]


def labels_to_preview(
    labels: np.ndarray,
    palette: list[tuple[str, tuple[int, int, int]]],
) -> Image.Image:
    palette_array = np.asarray([rgb for _, rgb in palette], dtype=np.uint8)
    preview = palette_array[labels]
    return Image.fromarray(preview, mode="RGB")


def labels_to_outline(labels: np.ndarray, outline_width: int) -> tuple[Image.Image, list[int]]:
    edge_mask = build_edge_mask(labels)
    width = max(1, int(outline_width))
    if width > 1:
        kernel = np.ones((width + 1, width + 1), np.uint8)
        edge_mask = cv2.dilate(edge_mask.astype(np.uint8), kernel, iterations=1).astype(bool)
    outline = np.full((*labels.shape, 3), 255, dtype=np.uint8)
    outline[edge_mask] = 0

    region_counts: list[int] = []
    for color_index in range(int(labels.max()) + 1):
        mask = (labels == color_index).astype(np.uint8)
        component_count, _component_map, _stats, _centroids = cv2.connectedComponentsWithStats(mask, 8)
        region_counts.append(max(0, component_count - 1))

    return Image.fromarray(outline, mode="RGB"), region_counts


def build_edge_mask(labels: np.ndarray) -> np.ndarray:
    edges = np.zeros(labels.shape, dtype=bool)
    edges[:, 1:] |= labels[:, 1:] != labels[:, :-1]
    edges[:, :-1] |= labels[:, 1:] != labels[:, :-1]
    edges[1:, :] |= labels[1:, :] != labels[:-1, :]
    edges[:-1, :] |= labels[1:, :] != labels[:-1, :]
    edges[[0, -1], :] = True
    edges[:, [0, -1]] = True
    return edges


def draw_numbers(outline_image: Image.Image, labels: np.ndarray, detail: int) -> None:
    draw = ImageDraw.Draw(outline_image)
    min_number_area = int(np.interp(detail, [1, 10], [500, 90]))
    occupied: list[tuple[int, int, int, int]] = []

    for color_index in range(int(labels.max()) + 1):
        mask = (labels == color_index).astype(np.uint8)
        component_count, component_map, stats, _centroids = cv2.connectedComponentsWithStats(mask, 8)
        for component_id in range(1, component_count):
            area = int(stats[component_id, cv2.CC_STAT_AREA])
            if area < min_number_area:
                continue
            x = int(stats[component_id, cv2.CC_STAT_LEFT])
            y = int(stats[component_id, cv2.CC_STAT_TOP])
            width = int(stats[component_id, cv2.CC_STAT_WIDTH])
            height = int(stats[component_id, cv2.CC_STAT_HEIGHT])
            if width < 10 or height < 10:
                continue

            crop = (component_map[y : y + height, x : x + width] == component_id).astype(np.uint8)
            distance = cv2.distanceTransform(crop, cv2.DIST_L2, 5)
            _min_value, max_value, _min_loc, max_loc = cv2.minMaxLoc(distance)
            if max_value < 3 and area < min_number_area * 2:
                continue

            center_x = x + int(max_loc[0])
            center_y = y + int(max_loc[1])
            text = str(color_index + 1)
            font = best_font_for_component(text, width, height, area)
            text_box = draw.textbbox((0, 0), text, font=font)
            text_width = text_box[2] - text_box[0]
            text_height = text_box[3] - text_box[1]
            bounds = (
                center_x - text_width // 2 - 2,
                center_y - text_height // 2 - 2,
                center_x + text_width // 2 + 2,
                center_y + text_height // 2 + 2,
            )
            if overlaps(bounds, occupied) and area < min_number_area * 4:
                continue
            occupied.append(bounds)
            draw.text(
                (center_x - text_width / 2, center_y - text_height / 2 - text_box[1] / 2),
                text,
                fill=(0, 0, 0),
                font=font,
            )


def best_font_for_component(text: str, width: int, height: int, area: int) -> ImageFont.ImageFont:
    size = int(np.clip(np.sqrt(area) * 0.28, 8, 34))
    while size >= 7:
        font = load_font(size)
        box = ImageDraw.Draw(Image.new("RGB", (1, 1))).textbbox((0, 0), text, font=font)
        text_width = box[2] - box[0]
        text_height = box[3] - box[1]
        if text_width <= width * 0.78 and text_height <= height * 0.78:
            return font
        size -= 1
    return load_font(7)


def load_font(size: int) -> ImageFont.ImageFont:
    for font_path in (
        "C:/Windows/Fonts/arial.ttf",
        "C:/Windows/Fonts/segoeui.ttf",
        "C:/Windows/Fonts/calibri.ttf",
    ):
        try:
            return ImageFont.truetype(font_path, size=size)
        except OSError:
            continue
    return ImageFont.load_default()


def overlaps(bounds: tuple[int, int, int, int], existing: list[tuple[int, int, int, int]]) -> bool:
    left, top, right, bottom = bounds
    for old_left, old_top, old_right, old_bottom in existing[-350:]:
        if left < old_right and right > old_left and top < old_bottom and bottom > old_top:
            return True
    return False


def build_palette_entries(
    labels: np.ndarray,
    palette: list[tuple[str, tuple[int, int, int]]],
    region_counts: list[int],
    palette_name: str,
) -> list[PaletteEntry]:
    counts = np.bincount(labels.reshape(-1), minlength=len(palette))
    total = max(1, int(counts.sum()))
    entries: list[PaletteEntry] = []
    for index, (name, rgb) in enumerate(palette):
        clean_name = name or nearest_color_name(rgb, palette_name)
        entries.append(
            PaletteEntry(
                number=index + 1,
                rgb=rgb,
                hex_value=rgb_to_hex(rgb),
                name=clean_name,
                percent=(float(counts[index]) / total) * 100,
                region_count=region_counts[index] if index < len(region_counts) else 0,
            )
        )
    return entries


def rgb_tuple(value: np.ndarray) -> tuple[int, int, int]:
    return int(value[0]), int(value[1]), int(value[2])
