from __future__ import annotations

import base64
import csv
import io
import json
import zipfile
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from paintora.models import GenerationResult


def export_png_bundle(result: GenerationResult, directory: str | Path) -> list[Path]:
    target = Path(directory)
    target.mkdir(parents=True, exist_ok=True)
    files = [
        target / "paintora_contours.png",
        target / "paintora_preview.png",
        target / "paintora_palette.png",
        target / "paintora_palette.csv",
    ]
    result.outline_image.save(files[0])
    result.preview_image.save(files[1])
    create_palette_image(result).save(files[2])
    export_palette_csv(result, files[3])
    return files


def export_pdf(result: GenerationResult, path: str | Path) -> Path:
    target = Path(path)
    page_size = page_size_for_result(result)
    pages = [
        make_image_page(result.outline_image, page_size, "Контурная картина"),
        make_image_page(result.preview_image, page_size, "Готовая картина"),
        make_image_page(create_palette_image(result, width=1800), page_size, "Палитра"),
    ]
    pages[0].save(target, "PDF", save_all=True, append_images=pages[1:], resolution=300.0)
    return target


def export_preview_jpg(result: GenerationResult, path: str | Path) -> Path:
    target = Path(path)
    result.preview_image.convert("RGB").save(target, quality=94, subsampling=1)
    return target


def export_svg_outline(result: GenerationResult, path: str | Path) -> Path:
    target = Path(path)
    buffer = io.BytesIO()
    result.outline_image.save(buffer, format="PNG")
    encoded = base64.b64encode(buffer.getvalue()).decode("ascii")
    width, height = result.outline_image.size
    svg = (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" '
        f'viewBox="0 0 {width} {height}">\n'
        f'  <image width="{width}" height="{height}" href="data:image/png;base64,{encoded}" />\n'
        "</svg>\n"
    )
    target.write_text(svg, encoding="utf-8")
    return target


def export_palette_csv(result: GenerationResult, path: str | Path) -> Path:
    target = Path(path)
    with target.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.writer(handle, delimiter=";")
        writer.writerow(["Номер", "HEX", "R", "G", "B", "Название", "% использования", "Областей"])
        for entry in result.palette:
            writer.writerow(
                [
                    entry.number,
                    entry.hex_value,
                    entry.rgb[0],
                    entry.rgb[1],
                    entry.rgb[2],
                    entry.name,
                    f"{entry.percent:.2f}",
                    entry.region_count,
                ]
            )
    return target


def save_project(result: GenerationResult, path: str | Path) -> Path:
    target = Path(path)
    with zipfile.ZipFile(target, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("settings.json", json.dumps(result.settings.to_dict(), ensure_ascii=False, indent=2))
        archive.writestr(
            "palette.json",
            json.dumps([entry.to_dict() for entry in result.palette], ensure_ascii=False, indent=2),
        )
        add_image_to_archive(archive, "contours.png", result.outline_image)
        add_image_to_archive(archive, "preview.png", result.preview_image)
        if result.source_path.exists():
            archive.write(result.source_path, f"source/{result.source_path.name}")
    return target


def add_image_to_archive(archive: zipfile.ZipFile, name: str, image: Image.Image) -> None:
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    archive.writestr(name, buffer.getvalue())


def create_palette_image(result: GenerationResult, width: int = 1400) -> Image.Image:
    row_height = 52
    header_height = 66
    margin = 36
    height = header_height + margin * 2 + row_height * max(1, len(result.palette))
    image = Image.new("RGB", (width, height), "white")
    draw = ImageDraw.Draw(image)
    font = load_font(26)
    small_font = load_font(22)
    header_font = load_font(30)

    draw.text((margin, 20), "Таблица цветов", fill=(20, 24, 28), font=header_font)
    y = header_height
    columns = [margin, 130, 270, 430, width - 260, width - 120]
    headers = ["N", "Цвет", "HEX", "Название", "%", "Обл."]
    for x, title in zip(columns, headers, strict=False):
        draw.text((x, y), title, fill=(64, 70, 78), font=small_font)
    y += 34
    draw.line((margin, y, width - margin, y), fill=(210, 214, 220), width=2)
    y += 10

    for entry in result.palette:
        draw.text((columns[0], y + 10), str(entry.number), fill=(20, 24, 28), font=font)
        swatch = (columns[1], y + 9, columns[1] + 74, y + 43)
        draw.rounded_rectangle(swatch, radius=4, fill=entry.rgb, outline=(30, 34, 40), width=1)
        draw.text((columns[2], y + 10), entry.hex_value, fill=(20, 24, 28), font=small_font)
        draw.text((columns[3], y + 10), truncate(entry.name, 30), fill=(20, 24, 28), font=small_font)
        draw.text((columns[4], y + 10), f"{entry.percent:.1f}", fill=(20, 24, 28), font=small_font)
        draw.text((columns[5], y + 10), str(entry.region_count), fill=(20, 24, 28), font=small_font)
        y += row_height
        draw.line((margin, y, width - margin, y), fill=(232, 235, 239), width=1)
    return image


def make_image_page(image: Image.Image, page_size: tuple[int, int], title: str) -> Image.Image:
    page = Image.new("RGB", page_size, "white")
    draw = ImageDraw.Draw(page)
    title_font = load_font(42)
    margin = 120
    draw.text((margin, 64), title, fill=(20, 24, 28), font=title_font)
    max_width = page_size[0] - margin * 2
    max_height = page_size[1] - margin * 2 - 80
    fitted = fit_image(image.convert("RGB"), max_width, max_height)
    x = (page_size[0] - fitted.width) // 2
    y = 145 + (max_height - fitted.height) // 2
    page.paste(fitted, (x, y))
    return page


def page_size_for_result(result: GenerationResult) -> tuple[int, int]:
    presets = {
        "A4": (2480, 3508),
        "A3": (3508, 4961),
        "A2": (4961, 7016),
    }
    if result.settings.canvas_size in presets:
        width, height = presets[result.settings.canvas_size]
    else:
        width = max(600, int(result.settings.custom_width_mm / 25.4 * 300))
        height = max(600, int(result.settings.custom_height_mm / 25.4 * 300))
    if result.outline_image.width > result.outline_image.height and height > width:
        width, height = height, width
    return width, height


def fit_image(image: Image.Image, max_width: int, max_height: int) -> Image.Image:
    ratio = min(max_width / image.width, max_height / image.height, 1.0)
    size = (max(1, int(image.width * ratio)), max(1, int(image.height * ratio)))
    return image.resize(size, Image.Resampling.LANCZOS)


def truncate(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[: limit - 1] + "…"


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

