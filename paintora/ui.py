from __future__ import annotations

import sys
import traceback
from pathlib import Path

from PIL import Image
from PySide6.QtCore import QObject, QSize, Qt, QThread, Signal, Slot
from PySide6.QtGui import QAction, QColor, QImage, QPixmap
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMainWindow,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSlider,
    QSpinBox,
    QSplitter,
    QStatusBar,
    QTabWidget,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from paintora import __app_name__, __version__
from paintora.engine import generate_paint_by_numbers
from paintora.exporters import (
    export_pdf,
    export_png_bundle,
    export_preview_jpg,
    export_svg_outline,
    save_project,
)
from paintora.models import GenerationResult, GenerationSettings
from paintora.palettes import POPULAR_64_PALETTE_NAME

SUPPORTED_EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp", ".bmp"}


class DropImageLabel(QLabel):
    file_dropped = Signal(str)

    def __init__(self) -> None:
        super().__init__("Перетащите изображение\nили выберите файл")
        self.setAcceptDrops(True)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setMinimumHeight(210)
        self.setWordWrap(True)
        self.setObjectName("dropArea")
        self._pixmap: QPixmap | None = None

    def set_preview(self, path: str | Path) -> None:
        pixmap = QPixmap(str(path))
        if pixmap.isNull():
            self._pixmap = None
            self.setText("Файл выбран")
            return
        self._pixmap = pixmap
        self.update_scaled_pixmap()

    def resizeEvent(self, event) -> None:  # type: ignore[override]
        super().resizeEvent(event)
        self.update_scaled_pixmap()

    def update_scaled_pixmap(self) -> None:
        if not self._pixmap:
            return
        available = self.size() - QSize(22, 22)
        scaled = self._pixmap.scaled(
            available,
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
        self.setPixmap(scaled)

    def dragEnterEvent(self, event) -> None:  # type: ignore[override]
        if self._first_supported_path(event.mimeData().urls()):
            event.acceptProposedAction()

    def dropEvent(self, event) -> None:  # type: ignore[override]
        path = self._first_supported_path(event.mimeData().urls())
        if path:
            self.file_dropped.emit(path)
            event.acceptProposedAction()

    def _first_supported_path(self, urls) -> str | None:
        for url in urls:
            path = Path(url.toLocalFile())
            if path.suffix.lower() in SUPPORTED_EXTENSIONS and path.exists():
                return str(path)
        return None


class ImagePane(QScrollArea):
    def __init__(self, empty_text: str) -> None:
        super().__init__()
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self._label = QLabel(empty_text)
        self._label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._label.setObjectName("imagePaneLabel")
        self._label.setMinimumSize(320, 260)
        self.setWidget(self._label)
        self._pixmap: QPixmap | None = None

    def set_image(self, image: Image.Image) -> None:
        self._pixmap = pil_to_pixmap(image)
        self._label.setText("")
        self.update_scaled_pixmap()

    def resizeEvent(self, event) -> None:  # type: ignore[override]
        super().resizeEvent(event)
        self.update_scaled_pixmap()

    def update_scaled_pixmap(self) -> None:
        if not self._pixmap:
            return
        available = self.viewport().size() - QSize(28, 28)
        scaled = self._pixmap.scaled(
            available,
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
        self._label.setPixmap(scaled)


class GeneratorWorker(QObject):
    progress = Signal(int, str)
    finished = Signal(object)
    failed = Signal(str)

    def __init__(self, image_path: Path, settings: GenerationSettings) -> None:
        super().__init__()
        self.image_path = image_path
        self.settings = settings

    @Slot()
    def run(self) -> None:
        try:
            result = generate_paint_by_numbers(
                self.image_path,
                self.settings,
                progress=lambda value, message: self.progress.emit(value, message),
            )
            self.finished.emit(result)
        except Exception:
            self.failed.emit(traceback.format_exc())


class MainWindow(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle(f"{__app_name__} {__version__}")
        self.resize(1280, 820)
        self.image_path: Path | None = None
        self.result: GenerationResult | None = None
        self.worker_thread: QThread | None = None
        self.worker: GeneratorWorker | None = None
        self.export_buttons: list[QPushButton] = []

        self._build_actions()
        self._build_ui()
        self._apply_style()

    def _build_actions(self) -> None:
        open_action = QAction("Открыть изображение", self)
        open_action.triggered.connect(self.open_image_dialog)
        export_action = QAction("Экспорт PNG", self)
        export_action.triggered.connect(self.export_png)
        file_menu = self.menuBar().addMenu("Файл")
        file_menu.addAction(open_action)
        file_menu.addAction(export_action)

    def _build_ui(self) -> None:
        root = QWidget()
        self.setCentralWidget(root)
        root_layout = QVBoxLayout(root)
        root_layout.setContentsMargins(14, 14, 14, 8)
        root_layout.setSpacing(10)

        splitter = QSplitter(Qt.Orientation.Horizontal)
        splitter.addWidget(self._build_settings_panel())
        splitter.addWidget(self._build_result_panel())
        splitter.setSizes([370, 900])
        splitter.setChildrenCollapsible(False)
        root_layout.addWidget(splitter, 1)

        self.progress = QProgressBar()
        self.progress.setRange(0, 100)
        self.progress.setTextVisible(True)
        self.progress.setValue(0)
        root_layout.addWidget(self.progress)

        status = QStatusBar()
        self.setStatusBar(status)
        status.showMessage("Готов к работе")

    def _build_settings_panel(self) -> QWidget:
        panel = QWidget()
        panel.setMinimumWidth(330)
        panel.setMaximumWidth(430)
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(0, 0, 8, 0)
        layout.setSpacing(10)

        image_group = QGroupBox("Изображение")
        image_layout = QVBoxLayout(image_group)
        self.drop_area = DropImageLabel()
        self.drop_area.file_dropped.connect(self.set_image_path)
        image_layout.addWidget(self.drop_area)
        self.open_button = QPushButton("Открыть файл")
        self.open_button.clicked.connect(self.open_image_dialog)
        image_layout.addWidget(self.open_button)
        self.path_label = QLabel("Файл не выбран")
        self.path_label.setObjectName("mutedLabel")
        self.path_label.setWordWrap(True)
        image_layout.addWidget(self.path_label)
        layout.addWidget(image_group)

        generation_group = QGroupBox("Генерация")
        form = QFormLayout(generation_group)
        form.setLabelAlignment(Qt.AlignmentFlag.AlignLeft)

        self.preset_combo = QComboBox()
        self.preset_combo.addItems(["Детский", "Любитель", "Профессиональный"])
        self.preset_combo.setCurrentText("Любитель")
        self.preset_combo.currentTextChanged.connect(self.apply_preset)
        form.addRow("Режим", self.preset_combo)

        self.color_combo = QComboBox()
        for value in [8, 12, 16, 24, 32, 48, 64]:
            self.color_combo.addItem(str(value), value)
        self.color_combo.addItem("Свое", "custom")
        self.color_combo.setCurrentText("16")
        self.color_combo.currentIndexChanged.connect(self.toggle_custom_colors)
        self.custom_color_spin = QSpinBox()
        self.custom_color_spin.setRange(2, 96)
        self.custom_color_spin.setValue(20)
        self.custom_color_spin.setVisible(False)
        colors_row = QWidget()
        colors_layout = QHBoxLayout(colors_row)
        colors_layout.setContentsMargins(0, 0, 0, 0)
        colors_layout.addWidget(self.color_combo, 2)
        colors_layout.addWidget(self.custom_color_spin, 1)
        form.addRow("Цветов", colors_row)

        self.detail_slider = QSlider(Qt.Orientation.Horizontal)
        self.detail_slider.setRange(1, 10)
        self.detail_slider.setValue(5)
        self.detail_value = QLabel("5")
        self.detail_slider.valueChanged.connect(lambda value: self.detail_value.setText(str(value)))
        detail_row = QWidget()
        detail_layout = QHBoxLayout(detail_row)
        detail_layout.setContentsMargins(0, 0, 0, 0)
        detail_layout.addWidget(self.detail_slider, 1)
        detail_layout.addWidget(self.detail_value)
        form.addRow("Детализация", detail_row)

        self.smoothing_slider = QSlider(Qt.Orientation.Horizontal)
        self.smoothing_slider.setRange(0, 5)
        self.smoothing_slider.setValue(2)
        self.smoothing_value = QLabel("2")
        self.smoothing_slider.valueChanged.connect(lambda value: self.smoothing_value.setText(str(value)))
        smoothing_row = QWidget()
        smoothing_layout = QHBoxLayout(smoothing_row)
        smoothing_layout.setContentsMargins(0, 0, 0, 0)
        smoothing_layout.addWidget(self.smoothing_slider, 1)
        smoothing_layout.addWidget(self.smoothing_value)
        form.addRow("Сглаживание", smoothing_row)

        self.outline_combo = QComboBox()
        self.outline_combo.addItem("Тонкие", 1)
        self.outline_combo.addItem("Средние", 2)
        self.outline_combo.addItem("Толстые", 3)
        self.outline_combo.setCurrentText("Средние")
        form.addRow("Контуры", self.outline_combo)

        self.style_combo = QComboBox()
        self.style_combo.addItems(["Реализм", "Акварель", "Масло", "Комикс", "Пиксель-арт", "Мультяшный", "Аниме"])
        form.addRow("Стиль", self.style_combo)

        self.enhance_check = QCheckBox("AI-улучшение / резкость")
        self.focus_check = QCheckBox("Авто-фокус на объекте")
        form.addRow("", self.enhance_check)
        form.addRow("", self.focus_check)
        layout.addWidget(generation_group)

        palette_group = QGroupBox("Палитра")
        palette_form = QFormLayout(palette_group)
        self.popular_check = QCheckBox("Использовать популярные цвета")
        self.palette_label = QLabel("База: 64 популярных цвета")
        self.palette_label.setObjectName("mutedLabel")
        palette_form.addRow("", self.popular_check)
        palette_form.addRow("Набор", self.palette_label)
        layout.addWidget(palette_group)

        canvas_group = QGroupBox("Холст")
        canvas_form = QFormLayout(canvas_group)
        self.canvas_combo = QComboBox()
        self.canvas_combo.addItems(["A4", "A3", "A2", "Кастомный"])
        self.canvas_combo.currentTextChanged.connect(self.toggle_custom_canvas)
        self.width_spin = QSpinBox()
        self.width_spin.setRange(50, 2000)
        self.width_spin.setValue(210)
        self.height_spin = QSpinBox()
        self.height_spin.setRange(50, 2000)
        self.height_spin.setValue(297)
        size_row = QWidget()
        size_layout = QHBoxLayout(size_row)
        size_layout.setContentsMargins(0, 0, 0, 0)
        size_layout.addWidget(self.width_spin)
        size_layout.addWidget(QLabel("x"))
        size_layout.addWidget(self.height_spin)
        self.custom_canvas_row = size_row
        canvas_form.addRow("Формат", self.canvas_combo)
        canvas_form.addRow("мм", size_row)
        self.toggle_custom_canvas("A4")
        layout.addWidget(canvas_group)

        self.generate_button = QPushButton("Сгенерировать")
        self.generate_button.setObjectName("primaryButton")
        self.generate_button.setMinimumHeight(44)
        self.generate_button.clicked.connect(self.generate)
        layout.addWidget(self.generate_button)
        layout.addStretch(1)
        return panel

    def _build_result_panel(self) -> QWidget:
        panel = QWidget()
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(0, 0, 0, 0)

        self.tabs = QTabWidget()
        self.outline_pane = ImagePane("Контуры появятся после генерации")
        self.preview_pane = ImagePane("Превью появится после генерации")
        self.palette_table = QTableWidget(0, 6)
        self.palette_table.setHorizontalHeaderLabels(["N", "Цвет", "HEX", "Название", "%", "Областей"])
        self.palette_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.palette_table.verticalHeader().setVisible(False)
        self.palette_table.setAlternatingRowColors(True)
        self.export_page = self._build_export_page()

        self.tabs.addTab(self.outline_pane, "Контуры")
        self.tabs.addTab(self.preview_pane, "Готовая картина")
        self.tabs.addTab(self.palette_table, "Палитра")
        self.tabs.addTab(self.export_page, "Экспорт")
        layout.addWidget(self.tabs)
        return panel

    def _build_export_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setAlignment(Qt.AlignmentFlag.AlignTop)
        title = QLabel("Экспорт")
        title.setObjectName("pageTitle")
        layout.addWidget(title)

        grid = QGridLayout()
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(12)
        actions = [
            ("PNG комплект", self.export_png),
            ("PDF для печати", self.export_pdf),
            ("JPG превью", self.export_jpg),
            ("SVG контуры", self.export_svg),
            ("Сохранить .pbnproject", self.save_project_file),
        ]
        for index, (text, slot) in enumerate(actions):
            button = QPushButton(text)
            button.setMinimumHeight(42)
            button.setEnabled(False)
            button.clicked.connect(slot)
            self.export_buttons.append(button)
            grid.addWidget(button, index // 2, index % 2)
        layout.addLayout(grid)

        self.export_status = QLabel("После генерации здесь будут доступны файлы для печати и передачи в работу.")
        self.export_status.setObjectName("mutedLabel")
        self.export_status.setWordWrap(True)
        layout.addWidget(self.export_status)
        return page

    def _apply_style(self) -> None:
        self.setStyleSheet(
            """
            QMainWindow, QWidget {
                background: #f4f6f8;
                color: #1f252d;
                font-family: "Segoe UI", Arial;
                font-size: 10.5pt;
            }
            QGroupBox {
                background: #ffffff;
                border: 1px solid #d8dde5;
                border-radius: 8px;
                margin-top: 14px;
                padding: 14px 10px 10px 10px;
                font-weight: 600;
            }
            QGroupBox::title {
                subcontrol-origin: margin;
                left: 12px;
                padding: 0 4px;
            }
            QLabel#dropArea {
                background: #fbfcfd;
                border: 2px dashed #9aa9ba;
                border-radius: 8px;
                color: #53606d;
                font-size: 12pt;
            }
            QLabel#imagePaneLabel {
                background: #ffffff;
                border: 1px solid #d8dde5;
                border-radius: 8px;
                color: #71808f;
            }
            QLabel#mutedLabel {
                color: #667483;
            }
            QLabel#pageTitle {
                font-size: 18pt;
                font-weight: 650;
                margin: 8px 0;
            }
            QPushButton {
                background: #ffffff;
                border: 1px solid #c8d0da;
                border-radius: 7px;
                padding: 8px 12px;
            }
            QPushButton:hover {
                background: #eef4f7;
                border-color: #90a4b8;
            }
            QPushButton:disabled {
                color: #a0a9b2;
                background: #eef1f4;
            }
            QPushButton#primaryButton {
                background: #206a73;
                border-color: #206a73;
                color: white;
                font-size: 12pt;
                font-weight: 650;
            }
            QPushButton#primaryButton:hover {
                background: #185962;
            }
            QComboBox, QSpinBox {
                background: #ffffff;
                border: 1px solid #c8d0da;
                border-radius: 6px;
                min-height: 30px;
                padding: 3px 8px;
            }
            QSlider::groove:horizontal {
                height: 6px;
                background: #d8dde5;
                border-radius: 3px;
            }
            QSlider::handle:horizontal {
                width: 16px;
                height: 16px;
                margin: -6px 0;
                border-radius: 8px;
                background: #d05d36;
            }
            QProgressBar {
                background: #ffffff;
                border: 1px solid #d8dde5;
                border-radius: 6px;
                min-height: 18px;
                text-align: center;
            }
            QProgressBar::chunk {
                background: #206a73;
                border-radius: 5px;
            }
            QTabWidget::pane {
                border: 1px solid #d8dde5;
                background: #ffffff;
                border-radius: 8px;
            }
            QTabBar::tab {
                background: #e9edf2;
                border: 1px solid #d8dde5;
                padding: 9px 16px;
                margin-right: 3px;
                border-top-left-radius: 7px;
                border-top-right-radius: 7px;
            }
            QTabBar::tab:selected {
                background: #ffffff;
                border-bottom-color: #ffffff;
            }
            QTableWidget {
                background: #ffffff;
                border: 0;
                gridline-color: #e4e8ee;
                alternate-background-color: #f7f9fb;
            }
            QHeaderView::section {
                background: #eef1f4;
                border: 0;
                border-right: 1px solid #d8dde5;
                padding: 8px;
                font-weight: 650;
            }
            """
        )

    @Slot()
    def open_image_dialog(self) -> None:
        path, _filter = QFileDialog.getOpenFileName(
            self,
            "Выберите изображение",
            str(Path.home()),
            "Images (*.png *.jpg *.jpeg *.webp *.bmp)",
        )
        if path:
            self.set_image_path(path)

    @Slot(str)
    def set_image_path(self, path: str) -> None:
        file_path = Path(path)
        if file_path.suffix.lower() not in SUPPORTED_EXTENSIONS:
            QMessageBox.warning(self, "Формат", "Поддерживаются PNG, JPG, JPEG, WEBP и BMP.")
            return
        self.image_path = file_path
        self.drop_area.set_preview(file_path)
        self.path_label.setText(str(file_path))
        self.statusBar().showMessage("Изображение загружено")

    @Slot()
    def toggle_custom_colors(self) -> None:
        self.custom_color_spin.setVisible(self.color_combo.currentData() == "custom")

    @Slot(str)
    def toggle_custom_canvas(self, text: str) -> None:
        self.custom_canvas_row.setVisible(text == "Кастомный")

    @Slot(str)
    def apply_preset(self, preset: str) -> None:
        if preset == "Детский":
            self.color_combo.setCurrentText("8")
            self.detail_slider.setValue(2)
            self.smoothing_slider.setValue(4)
            self.outline_combo.setCurrentText("Толстые")
        elif preset == "Профессиональный":
            self.color_combo.setCurrentText("32")
            self.detail_slider.setValue(8)
            self.smoothing_slider.setValue(1)
            self.outline_combo.setCurrentText("Тонкие")
        else:
            self.color_combo.setCurrentText("16")
            self.detail_slider.setValue(5)
            self.smoothing_slider.setValue(2)
            self.outline_combo.setCurrentText("Средние")

    def collect_settings(self) -> GenerationSettings:
        color_data = self.color_combo.currentData()
        color_count = self.custom_color_spin.value() if color_data == "custom" else int(color_data)
        return GenerationSettings(
            color_count=color_count,
            detail=self.detail_slider.value(),
            use_popular_colors=self.popular_check.isChecked(),
            palette_name=POPULAR_64_PALETTE_NAME,
            canvas_size=self.canvas_combo.currentText(),
            custom_width_mm=self.width_spin.value(),
            custom_height_mm=self.height_spin.value(),
            outline_width=int(self.outline_combo.currentData()),
            smoothing=self.smoothing_slider.value(),
            preset=self.preset_combo.currentText(),
            enhance_image=self.enhance_check.isChecked(),
            focus_subject=self.focus_check.isChecked(),
            style=self.style_combo.currentText(),
        )

    @Slot()
    def generate(self) -> None:
        if not self.image_path:
            QMessageBox.information(self, "Изображение", "Сначала выберите изображение.")
            return
        if self.worker_thread and self.worker_thread.isRunning():
            return

        self.generate_button.setEnabled(False)
        self.progress.setValue(0)
        self.progress.setFormat("Запуск")
        self.statusBar().showMessage("Генерация")

        self.worker_thread = QThread(self)
        self.worker = GeneratorWorker(self.image_path, self.collect_settings())
        self.worker.moveToThread(self.worker_thread)
        self.worker_thread.started.connect(self.worker.run)
        self.worker.progress.connect(self.on_progress)
        self.worker.finished.connect(self.on_generated)
        self.worker.failed.connect(self.on_generation_failed)
        self.worker.finished.connect(self.worker_thread.quit)
        self.worker.failed.connect(self.worker_thread.quit)
        self.worker_thread.finished.connect(self.worker.deleteLater)
        self.worker_thread.finished.connect(self.worker_thread.deleteLater)
        self.worker_thread.finished.connect(self.clear_worker_refs)
        self.worker_thread.start()

    @Slot(int, str)
    def on_progress(self, value: int, message: str) -> None:
        self.progress.setValue(value)
        self.progress.setFormat(f"{message} - {value}%")
        self.statusBar().showMessage(message)

    @Slot(object)
    def on_generated(self, result: GenerationResult) -> None:
        self.result = result
        self.outline_pane.set_image(result.outline_image)
        self.preview_pane.set_image(result.preview_image)
        self.fill_palette_table(result)
        for button in self.export_buttons:
            button.setEnabled(True)
        self.generate_button.setEnabled(True)
        self.progress.setValue(100)
        self.progress.setFormat("Готово")
        self.export_status.setText("Результат готов. Можно экспортировать контуры, превью, палитру и проект.")
        self.statusBar().showMessage("Генерация завершена")

    @Slot(str)
    def on_generation_failed(self, details: str) -> None:
        self.generate_button.setEnabled(True)
        self.progress.setFormat("Ошибка")
        self.statusBar().showMessage("Ошибка генерации")
        QMessageBox.critical(self, "Ошибка генерации", details)

    def fill_palette_table(self, result: GenerationResult) -> None:
        self.palette_table.setRowCount(len(result.palette))
        for row, entry in enumerate(result.palette):
            values = [
                str(entry.number),
                "",
                entry.hex_value,
                entry.name,
                f"{entry.percent:.1f}",
                str(entry.region_count),
            ]
            for column, value in enumerate(values):
                item = QTableWidgetItem(value)
                item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEditable)
                if column == 1:
                    item.setBackground(QColor(*entry.rgb))
                self.palette_table.setItem(row, column, item)
        self.palette_table.resizeRowsToContents()

    @Slot()
    def export_png(self) -> None:
        if not self.ensure_result():
            return
        directory = QFileDialog.getExistingDirectory(self, "Папка для PNG")
        if not directory:
            return
        try:
            files = export_png_bundle(self.result, directory)  # type: ignore[arg-type]
            self.export_status.setText("Сохранено: " + ", ".join(path.name for path in files))
        except Exception as exc:
            QMessageBox.critical(self, "Экспорт PNG", str(exc))

    @Slot()
    def export_pdf(self) -> None:
        if not self.ensure_result():
            return
        path, _filter = QFileDialog.getSaveFileName(self, "Сохранить PDF", "paintora.pdf", "PDF (*.pdf)")
        if not path:
            return
        try:
            export_pdf(self.result, path)  # type: ignore[arg-type]
            self.export_status.setText(f"PDF сохранен: {path}")
        except Exception as exc:
            QMessageBox.critical(self, "Экспорт PDF", str(exc))

    @Slot()
    def export_jpg(self) -> None:
        if not self.ensure_result():
            return
        path, _filter = QFileDialog.getSaveFileName(self, "Сохранить JPG", "paintora_preview.jpg", "JPG (*.jpg)")
        if not path:
            return
        try:
            export_preview_jpg(self.result, path)  # type: ignore[arg-type]
            self.export_status.setText(f"JPG сохранен: {path}")
        except Exception as exc:
            QMessageBox.critical(self, "Экспорт JPG", str(exc))

    @Slot()
    def export_svg(self) -> None:
        if not self.ensure_result():
            return
        path, _filter = QFileDialog.getSaveFileName(self, "Сохранить SVG", "paintora_contours.svg", "SVG (*.svg)")
        if not path:
            return
        try:
            export_svg_outline(self.result, path)  # type: ignore[arg-type]
            self.export_status.setText(f"SVG сохранен: {path}")
        except Exception as exc:
            QMessageBox.critical(self, "Экспорт SVG", str(exc))

    @Slot()
    def save_project_file(self) -> None:
        if not self.ensure_result():
            return
        path, _filter = QFileDialog.getSaveFileName(
            self,
            "Сохранить проект",
            "paintora.pbnproject",
            "Paintora project (*.pbnproject)",
        )
        if not path:
            return
        try:
            save_project(self.result, path)  # type: ignore[arg-type]
            self.export_status.setText(f"Проект сохранен: {path}")
        except Exception as exc:
            QMessageBox.critical(self, "Проект", str(exc))

    def ensure_result(self) -> bool:
        if self.result is None:
            QMessageBox.information(self, "Результат", "Сначала сгенерируйте картину.")
            return False
        return True

    @Slot()
    def clear_worker_refs(self) -> None:
        self.worker = None
        self.worker_thread = None


def pil_to_pixmap(image: Image.Image) -> QPixmap:
    rgba = image.convert("RGBA")
    data = rgba.tobytes("raw", "RGBA")
    qimage = QImage(data, rgba.width, rgba.height, QImage.Format.Format_RGBA8888).copy()
    return QPixmap.fromImage(qimage)


def run_app() -> None:
    app = QApplication(sys.argv)
    window = MainWindow()
    window.show()
    sys.exit(app.exec())
