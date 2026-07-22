import glob
import os
import subprocess
import sys
from pathlib import Path

from PySide6.QtCore import QProcess, Qt
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QGroupBox, QHBoxLayout, QLabel,
    QMainWindow, QPushButton, QTextEdit, QVBoxLayout, QWidget,
)

sys.path.insert(0, str(Path(__file__).resolve().parent))
import config as botconfig
from presets import AGGRESSION_PRESETS, PRESET_LABELS

ROOT = Path(__file__).resolve().parent
MAPS_DIR = ROOT / "movement" / "maps"
GAME_MODES = [
    ("DM", "patrol"),
    ("5v5 (в розробці)", "rush_a"),
    ("2v2 (в розробці)", "rush_a"),
]

STYLE = """
QWidget { background: #1e1f26; color: #e6e6e6; font-size: 13px; }
QMainWindow { background: #1e1f26; }
QGroupBox { border: 1px solid #33354a; border-radius: 6px; margin-top: 10px; padding: 10px; font-weight: bold; }
QGroupBox::title { subcontrol-origin: margin; left: 8px; padding: 0 4px; color: #8fb3ff; }
QComboBox, QTextEdit { background: #14151a; border: 1px solid #33354a; border-radius: 4px; padding: 4px; }
QCheckBox { padding: 2px; }
QPushButton { border: none; border-radius: 5px; padding: 8px 18px; font-weight: bold; }
QPushButton#play { background: #3ecf6e; color: #0a1f10; }
QPushButton#play:disabled { background: #2a3a30; color: #6a7a70; }
QPushButton#stop { background: #e05656; color: #2a0a0a; }
QPushButton#stop:disabled { background: #3a2a2a; color: #7a6a6a; }
QPushButton#stopall { background: #8a1414; color: #ffd8d8; border: 2px solid #ff4444; }
QPushButton#stopall:disabled { background: #2a1414; color: #6a4a4a; border: 2px solid #4a2a2a; }
QLabel#status { color: #8fb3ff; font-weight: bold; }
"""


def _model_choices():
    """(label, value) for the model box - "auto" first, then every usable
    model best-first. Values are what gets written to gui_config.json."""
    from vision.models import discover, pick_best
    models_dir = ROOT / "vision" / "yolov8"
    try:
        found = discover(models_dir, botconfig.DetectorConfig().class_names, root=ROOT)
        best = pick_best(models_dir, botconfig.DetectorConfig().class_names, root=ROOT)
    except Exception as e:
        return [(f"(не вдалось прочитати моделі: {e})", "auto")]
    auto_label = ("Авто — найкраща" + (f" (зараз {Path(best).name})" if best else " (моделей не знайдено)"))
    # TensorRT first: it is several times faster than the same model as .pt,
    # and .onnx needs a CUDA runtime that is not always installed. Ordering
    # the list this way keeps the sensible picks at the top instead of
    # leading with a big ONNX file that may not even load.
    found.sort(key=lambda m: (m.fmt != ".engine", -m.fitness))
    return [(auto_label, "auto")] + [(m.label, m.path) for m in found]


CLICKS_FILE = MAPS_DIR / "launch_clicks.txt"


def _saved_weights_choice() -> str:
    """What the user last picked, NOT the path config resolved it to -
    otherwise "auto" would show as whichever model it happened to select."""
    try:
        import json
        data = json.loads(botconfig.GUI_CONFIG_PATH.read_text(encoding="utf-8"))
        return data.get("weights_path", "auto")
    except Exception:
        return "auto"


def _current_aggression() -> str:
    """Preset name isn't a field on AppConfig - read gui_config.json directly."""
    try:
        import json
        data = json.loads(botconfig.GUI_CONFIG_PATH.read_text(encoding="utf-8"))
        name = data.get("aggression", "medium")
        return name if name in AGGRESSION_PRESETS else "medium"
    except Exception:
        return "medium"


def _click_points_count():
    if not CLICKS_FILE.exists():
        return 0
    return sum(1 for line in CLICKS_FILE.open(encoding="utf-8") if line.strip())


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("cs2bot")
        self.resize(560, 480)

        self.proc = QProcess(self)
        self.proc.setProcessChannelMode(QProcess.MergedChannels)
        self.proc.readyReadStandardOutput.connect(self._on_output)
        self.proc.finished.connect(self._on_finished)

        cur = botconfig.create_default_config()  # picks up gui_config.json too

        root = QWidget()
        self.setCentralWidget(root)
        layout = QVBoxLayout(root)

        opts = QGroupBox("Налаштування")
        form = QVBoxLayout(opts)

        self.model_box = QComboBox()
        for label, value in _model_choices():
            self.model_box.addItem(label, userData=value)
        # cur.detector.weights_path is already resolved to a real file, so
        # match on what was SAVED to keep "auto" showing as auto.
        self._select_data(self.model_box, _saved_weights_choice())
        form.addWidget(QLabel("Модель"))
        form.addWidget(self.model_box)

        self.mode_box = QComboBox()
        for label, mission in GAME_MODES:
            self.mode_box.addItem(label, userData=mission)
        for i in range(1, self.mode_box.count()):  # 5v5/2v2 - not wired up yet
            self.mode_box.model().item(i).setEnabled(False)
        self.mode_box.setCurrentIndex(0)
        form.addWidget(QLabel("Режим"))
        form.addWidget(self.mode_box)

        self.team_box = QComboBox()
        self.team_box.addItems(["CT", "T", "Авто"])
        self.team_box.setEnabled(False)
        self.team_box.setToolTip("В розробці - вибір команди для гри поки не реалізований")
        form.addWidget(QLabel("Команда (в розробці)"))
        form.addWidget(self.team_box)

        self.aggression_box = QComboBox()
        for key in ("calm", "medium", "aggressive"):
            self.aggression_box.addItem(PRESET_LABELS[key], userData=key)
        i = self.aggression_box.findData(_current_aggression())
        if i >= 0:
            self.aggression_box.setCurrentIndex(i)
        form.addWidget(QLabel("Агресивність прицілювання"))
        form.addWidget(self.aggression_box)

        self.preview_box = QCheckBox("Показувати прев'ю")
        self.preview_box.setChecked(cur.preview.enabled)
        form.addWidget(self.preview_box)

        self.auto_activate_box = QCheckBox("Авто-увімкнути все (без CAPS LOCK / \\)")
        self.auto_activate_box.setChecked(cur.auto_activate_all)
        form.addWidget(self.auto_activate_box)

        self.auto_buy_box = QCheckBox("Авто-купівля зброї")
        self.auto_buy_box.setChecked(cur.aim.auto_buy.enabled)
        form.addWidget(self.auto_buy_box)

        self.debug_box = QCheckBox("Показувати всі логи (debug)")
        self.debug_box.setChecked(cur.debug_logging)
        self.debug_box.setToolTip(
            "Вимкнено - тільки базові логи (активація, постріли, купівля,\n"
            "зміна карти). Увімкнено - геть усе: навігація щокадру, чому\n"
            "обрано ту чи іншу ціль, детекція карти і т.д. - для дебагу.")
        form.addWidget(self.debug_box)

        self.click_hint = QLabel()
        self.click_hint.setWordWrap(True)
        form.addWidget(self.click_hint)
        reset_btn = QPushButton("Скинути клік-точки")
        reset_btn.clicked.connect(self._reset_clicks)
        form.addWidget(reset_btn)
        self._update_click_hint()

        layout.addWidget(opts)

        btn_row = QHBoxLayout()
        self.play_btn = QPushButton("▶ Play")
        self.play_btn.setObjectName("play")
        self.play_btn.clicked.connect(self._play)
        self.stop_btn = QPushButton("■ Stop")
        self.stop_btn.setObjectName("stop")
        self.stop_btn.setEnabled(False)
        self.stop_btn.clicked.connect(self._stop)
        self.stop_all_btn = QPushButton("⏹ Stop усе\n(+ вбити CS2)")
        self.stop_all_btn.setObjectName("stopall")
        self.stop_all_btn.setFixedWidth(110)
        self.stop_all_btn.setEnabled(False)
        self.stop_all_btn.clicked.connect(self._stop_all)
        btn_row.addWidget(self.play_btn)
        btn_row.addWidget(self.stop_btn)
        btn_row.addWidget(self.stop_all_btn)
        layout.addLayout(btn_row)

        self.status = QLabel("Зупинено")
        self.status.setObjectName("status")
        layout.addWidget(self.status)

        self.log = QTextEdit()
        self.log.setReadOnly(True)
        layout.addWidget(self.log, stretch=1)

    def _select(self, box: QComboBox, value: str) -> None:
        i = box.findText(value)
        if i >= 0:
            box.setCurrentIndex(i)

    def _select_data(self, box: QComboBox, value: str) -> None:
        i = box.findData(value)
        box.setCurrentIndex(i if i >= 0 else 0)   # unknown/missing -> "auto"

    def _update_click_hint(self) -> None:
        n = _click_points_count()
        if n:
            self.click_hint.setText(
                f"Клік-точки автозапуску: записано {n}. "
                f"ctrl+shift+k в грі - скинути й записати наново."
            )
        else:
            self.click_hint.setText(
                "Клік-точки автозапуску не записано (буде запасний варіант, ймовірно неточний). "
                "В грі навести на кожну кнопку по черзі (Play, Practice, режим, GO...) і тиснути ctrl+k."
            )

    def _reset_clicks(self) -> None:
        CLICKS_FILE.unlink(missing_ok=True)
        self._update_click_hint()

    def _save_config(self) -> None:
        import json
        data = {
            "weights_path": self.model_box.currentData(),
            "mission": self.mode_box.currentData(),
            "preview_enabled": self.preview_box.isChecked(),
            "auto_activate_all": self.auto_activate_box.isChecked(),
            "auto_buy_enabled": self.auto_buy_box.isChecked(),
            "debug_logging": self.debug_box.isChecked(),
            "aggression": self.aggression_box.currentData(),
        }
        botconfig.GUI_CONFIG_PATH.write_text(json.dumps(data, indent=2), encoding="utf-8")

    def _toggle_inputs(self, enabled: bool) -> None:
        for w in (self.model_box, self.mode_box, self.preview_box,
                  self.auto_activate_box, self.auto_buy_box, self.debug_box,
                  self.aggression_box):
            w.setEnabled(enabled)

    def _play(self) -> None:
        if self.proc.state() != QProcess.NotRunning:
            return
        self._save_config()
        self.log.clear()
        self.proc.setWorkingDirectory(str(ROOT))
        self.proc.start(sys.executable, ["main.py"])
        self.play_btn.setEnabled(False)
        self.stop_btn.setEnabled(True)
        self.stop_all_btn.setEnabled(True)
        self._toggle_inputs(False)
        self.status.setText("Працює...")

    def _stop(self) -> None:
        if self.proc.state() == QProcess.NotRunning:
            return
        self.proc.terminate()
        if not self.proc.waitForFinished(3000):
            self.proc.kill()

    def _stop_all(self) -> None:
        """Stop the bot AND kill CS2 itself (not just the bot)."""
        self._stop()
        try:
            subprocess.run(["pkill", "-f", "linuxsteamrt64/cs2"], check=False)
        except Exception as e:
            self.log.insertPlainText(f"\n[gui] could not kill CS2: {e}\n")

    def _on_output(self) -> None:
        text = bytes(self.proc.readAllStandardOutput()).decode("utf-8", "replace")
        self.log.insertPlainText(text)
        self.log.ensureCursorVisible()

    def _on_finished(self) -> None:
        self.play_btn.setEnabled(True)
        self.stop_btn.setEnabled(False)
        self.stop_all_btn.setEnabled(False)
        self._toggle_inputs(True)
        self.status.setText("Зупинено")
        self._update_click_hint()  # refresh in case ctrl+k added points this run

    def closeEvent(self, event) -> None:
        if self.proc.state() != QProcess.NotRunning:
            self.proc.terminate()
            self.proc.waitForFinished(3000)
        event.accept()


def main() -> int:
    app = QApplication(sys.argv)
    app.setStyleSheet(STYLE)
    win = MainWindow()
    win.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
