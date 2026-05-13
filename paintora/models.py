from __future__ import annotations

from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from PIL import Image


@dataclass
class GenerationSettings:
    color_count: int = 16
    detail: int = 5
    use_popular_colors: bool = False
    palette_name: str = "Базовый набор 64 цвета"
    canvas_size: str = "A4"
    custom_width_mm: int = 210
    custom_height_mm: int = 297
    outline_width: int = 2
    smoothing: int = 2
    preset: str = "Любитель"
    enhance_image: bool = False
    focus_subject: bool = False
    style: str = "Реализм"

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "GenerationSettings":
        known = {field.name for field in cls.__dataclass_fields__.values()}
        return cls(**{key: value for key, value in data.items() if key in known})


@dataclass
class PaletteEntry:
    number: int
    rgb: tuple[int, int, int]
    hex_value: str
    name: str
    percent: float
    region_count: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "number": self.number,
            "rgb": list(self.rgb),
            "hex": self.hex_value,
            "name": self.name,
            "percent": round(self.percent, 3),
            "region_count": self.region_count,
        }


@dataclass
class GenerationResult:
    source_path: Path
    settings: GenerationSettings
    outline_image: Image.Image
    preview_image: Image.Image
    palette: list[PaletteEntry]
