import subprocess
import sys
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import (
    QAbstractTableModel, QModelIndex, QProcess, Qt, QThread, QTimer, Signal,
)
from PySide6.QtGui import QColor, QFont
from PySide6.QtWidgets import (
    QAbstractItemView, QApplication, QCheckBox, QComboBox, QDialog,
    QDialogButtonBox, QFormLayout, QFrame, QGraphicsDropShadowEffect,
    QHBoxLayout, QHeaderView, QLabel, QLineEdit, QMainWindow, QMessageBox,
    QPushButton, QTableView, QTextEdit, QVBoxLayout, QWidget,
)

sys.path.insert(0, str(Path(__file__).resolve().parent))
import config as botconfig
import platform_profiles
from accounts import AccountStore, next_reset_dt
from accounts.steam import switch_account
from presets import AGGRESSION_PRESETS, PRESET_LABELS

ROOT = Path(__file__).resolve().parent
MAPS_DIR = ROOT / "movement" / "maps"
CLICKS_FILE = MAPS_DIR / "launch_clicks.txt"
GAME_MODES = [
    ("DM", "patrol"),
    ("5v5 (в розробці)", "rush_a"),
    ("2v2 (в розробці)", "rush_a"),
]

# --- palette --------------------------------------------------------------
BG = "#0f1115"; SURFACE = "#171a21"; CARD = "#1c2029"; RAISED = "#232838"
BORDER = "#2b3040"; TEXT = "#e6e8ee"; MUTED = "#8b93a7"
ACCENT = "#6ea8ff"; GREEN = "#3ddc84"; RED = "#ff5c5c"; AMBER = "#f5b445"

STYLE = f"""
* {{ font-size: 13px; color: {TEXT}; }}
QMainWindow, QWidget#root {{ background: {BG}; }}
QLabel {{ background: transparent; }}

/* sidebar */
QWidget#sidebar {{ background: {SURFACE}; border-right: 1px solid {BORDER}; }}
QLabel#brand {{ font-size: 17px; font-weight: 800; color: {TEXT}; padding: 4px 6px; }}
QLabel#brandDot {{ color: {GREEN}; font-size: 17px; font-weight: 800; }}
QPushButton#nav {{ text-align: left; padding: 11px 14px; border-radius: 9px;
    border: none; background: transparent; color: {MUTED}; font-weight: 600; }}
QPushButton#nav:hover {{ background: {CARD}; color: {TEXT}; }}
QPushButton#nav:checked {{ background: {RAISED}; color: {TEXT}; }}

/* cards */
QFrame#card {{ background: {CARD}; border: 1px solid {BORDER}; border-radius: 14px; }}
QLabel#cardTitle {{ color: {MUTED}; font-size: 11px; font-weight: 700;
    text-transform: uppercase; letter-spacing: 1px; }}
QLabel#h1 {{ font-size: 21px; font-weight: 800; }}
QLabel#sub {{ color: {MUTED}; }}

/* inputs */
QComboBox, QLineEdit, QTextEdit {{ background: {SURFACE}; border: 1px solid {BORDER};
    border-radius: 8px; padding: 7px 10px; selection-background-color: {ACCENT}; }}
QComboBox:hover, QLineEdit:hover {{ border-color: #3a4256; }}
QComboBox:focus, QLineEdit:focus, QTextEdit:focus {{ border-color: {ACCENT}; }}
QComboBox::drop-down {{ border: none; width: 22px; }}
QComboBox QAbstractItemView {{ background: {RAISED}; border: 1px solid {BORDER};
    selection-background-color: {ACCENT}; outline: none; }}
QCheckBox {{ spacing: 8px; padding: 3px 0; }}
QCheckBox::indicator {{ width: 18px; height: 18px; border-radius: 5px;
    border: 1px solid {BORDER}; background: {SURFACE}; }}
QCheckBox::indicator:checked {{ background: {ACCENT}; border-color: {ACCENT}; }}

/* buttons */
QPushButton {{ border: none; border-radius: 9px; padding: 9px 16px; font-weight: 700;
    background: {RAISED}; color: {TEXT}; }}
QPushButton:hover {{ background: #2b3145; }}
QPushButton:disabled {{ color: #5a6070; background: #1a1e28; }}
QPushButton#play {{ background: {GREEN}; color: #08110a; }}
QPushButton#play:hover {{ background: #57e89a; }}
QPushButton#play:disabled {{ background: #23372a; color: #5c7060; }}
QPushButton#stop {{ background: #33261f; color: #ffb48a; }}
QPushButton#stopall {{ background: #3a1414; color: #ff9d9d; border: 1px solid #7a2a2a; }}
QPushButton#primary {{ background: {ACCENT}; color: #06101f; }}
QPushButton#primary:hover {{ background: #86b8ff; }}
QPushButton#danger {{ background: #33201f; color: {RED}; }}

/* table */
QTableView {{ background: {CARD}; border: 1px solid {BORDER}; border-radius: 12px;
    gridline-color: transparent; selection-background-color: {RAISED};
    selection-color: {TEXT}; alternate-background-color: #1a1e27; }}
QTableView::item {{ padding: 6px 8px; border: none; }}
QHeaderView::section {{ background: {SURFACE}; color: {MUTED}; border: none;
    border-bottom: 1px solid {BORDER}; padding: 8px; font-weight: 700; }}
QTableView QTableCornerButton::section {{ background: {SURFACE}; border: none; }}

/* log console */
QTextEdit#log {{ background: #0b0d11; border: 1px solid {BORDER}; border-radius: 12px;
    font-family: "JetBrains Mono","DejaVu Sans Mono",monospace; font-size: 12px;
    color: #c8ccd6; }}

/* status pill */
QLabel#pill {{ padding: 5px 12px; border-radius: 11px; font-weight: 700;
    background: #23372a; color: {GREEN}; }}
"""


def _shadow(w, blur=26, dy=6, alpha=120):
    eff = QGraphicsDropShadowEffect(w)
    eff.setBlurRadius(blur)
    eff.setOffset(0, dy)
    eff.setColor(QColor(0, 0, 0, alpha))
    w.setGraphicsEffect(eff)
    return w


def _card(title=None):
    frame = QFrame(); frame.setObjectName("card")
    lay = QVBoxLayout(frame); lay.setContentsMargins(16, 14, 16, 16); lay.setSpacing(10)
    if title:
        t = QLabel(title); t.setObjectName("cardTitle")
        lay.addWidget(t)
    _shadow(frame)
    return frame, lay


# --- model discovery (unchanged behaviour) --------------------------------
def _model_choices():
    from vision.models import discover, pick_best
    models_dir = ROOT / "vision" / "yolov8"
    try:
        found = discover(models_dir, botconfig.DetectorConfig().class_names, root=ROOT)
        best = pick_best(models_dir, botconfig.DetectorConfig().class_names, root=ROOT)
    except Exception as e:
        return [(f"(не вдалось прочитати моделі: {e})", "auto")]
    auto_label = ("Авто — найкраща" + (f" (зараз {Path(best).name})" if best else " (моделей не знайдено)"))
    found.sort(key=lambda m: (m.fmt != ".engine", -m.fitness))
    return [(auto_label, "auto")] + [(m.label, m.path) for m in found]


def _saved_weights_choice() -> str:
    try:
        import json
        data = json.loads(botconfig.GUI_CONFIG_PATH.read_text(encoding="utf-8"))
        return data.get("weights_path", "auto")
    except Exception:
        return "auto"


def _platform_choices():
    """(label, value) for the system box - "auto" plus every profile. The
    detected one is named so it's obvious what auto resolves to."""
    det = platform_profiles.PROFILES[platform_profiles.detect()]
    out = [(f"Авто ({det.label})", platform_profiles.AUTO)]
    for key in platform_profiles.ORDER:
        p = platform_profiles.PROFILES[key]
        out.append((p.label, key))
    return out


def _saved_platform() -> str:
    try:
        import json
        data = json.loads(botconfig.GUI_CONFIG_PATH.read_text(encoding="utf-8"))
        return data.get("platform_mode", "auto")
    except Exception:
        return "auto"


def _current_aggression() -> str:
    try:
        import json
        data = json.loads(botconfig.GUI_CONFIG_PATH.read_text(encoding="utf-8"))
        name = data.get("aggression", "medium")
        return name if name in AGGRESSION_PRESETS else "medium"
    except Exception:
        return "medium"


def _click_points_count() -> int:
    if not CLICKS_FILE.exists():
        return 0
    return sum(1 for line in CLICKS_FILE.open(encoding="utf-8") if line.strip())


def _fmt_dt(iso: str | None) -> str:
    if not iso:
        return "—"
    try:
        return datetime.fromisoformat(iso).strftime("%d.%m %H:%M")
    except Exception:
        return "—"


def _fmt_left(target: datetime) -> str:
    secs = int((target - datetime.now()).total_seconds())
    if secs <= 0:
        return "скоро"
    d, rem = divmod(secs, 86400); h, rem = divmod(rem, 3600); m = rem // 60
    if d: return f"через {d}д {h}г"
    if h: return f"через {h}г {m}хв"
    return f"через {m}хв"


# --- accounts table model -------------------------------------------------
class AccountsModel(QAbstractTableModel):
    HEADERS = ["", "Мітка", "Логін", "Пароль", "Статус", "Нотатка", "Ост. вхід", "Додано"]

    def __init__(self, store: AccountStore):
        super().__init__()
        self.store = store
        self.rows = []
        self.refresh()

    def refresh(self):
        self.beginResetModel()
        self.store.apply_weekly_reset()
        self.rows = self.store.all()
        self.endResetModel()

    def account_at(self, row: int):
        return self.rows[row] if 0 <= row < len(self.rows) else None

    def rowCount(self, parent=QModelIndex()):
        return len(self.rows)

    def columnCount(self, parent=QModelIndex()):
        return len(self.HEADERS)

    def headerData(self, section, orientation, role=Qt.DisplayRole):
        if orientation == Qt.Horizontal and role == Qt.DisplayRole:
            return self.HEADERS[section]
        return None

    def _is_active(self, row) -> bool:
        return row == 0 and not self.rows[row].locked

    def data(self, index, role=Qt.DisplayRole):
        a = self.rows[index.row()]; col = index.column()
        if role == Qt.DisplayRole:
            if col == 0: return "▲" if self._is_active(index.row()) else ""
            if col == 1: return a.label or "—"
            if col == 2: return a.login or "—"
            if col == 3: return "••••••" if a.password else "—"
            if col == 4: return "🔒 налочка" if a.locked else ("● активний" if self._is_active(index.row()) else "у черзі")
            if col == 5: return a.note or ""
            if col == 6: return _fmt_dt(a.last_login_at)
            if col == 7: return _fmt_dt(a.added_at)
        elif role == Qt.ForegroundRole:
            if a.locked: return QColor(MUTED)
            if col == 4 and self._is_active(index.row()): return QColor(GREEN)
        elif role == Qt.BackgroundRole:
            if self._is_active(index.row()): return QColor("#16241b")
        elif role == Qt.TextAlignmentRole:
            if col in (0, 4): return Qt.AlignCenter
        elif role == Qt.FontRole and self._is_active(index.row()):
            f = QFont(); f.setBold(True); return f
        elif role == Qt.ToolTipRole and col == 3 and a.password:
            return "Пароль прихований. Кнопка «Копі пароль» скопіює в буфер."
        return None


# --- add / edit dialog ----------------------------------------------------
class AccountDialog(QDialog):
    def __init__(self, parent=None, account=None):
        super().__init__(parent)
        self.setWindowTitle("Акаунт")
        self.setMinimumWidth(380)
        lay = QVBoxLayout(self); lay.setContentsMargins(18, 18, 18, 18); lay.setSpacing(12)
        form = QFormLayout(); form.setSpacing(10)
        self.label = QLineEdit(account.label if account else "")
        self.login = QLineEdit(account.login if account else "")
        self.password = QLineEdit(account.password if account else "")
        self.password.setEchoMode(QLineEdit.Password)
        show = QCheckBox("показати пароль")
        show.toggled.connect(lambda on: self.password.setEchoMode(
            QLineEdit.Normal if on else QLineEdit.Password))
        self.note = QLineEdit(account.note if account else "")
        form.addRow("Мітка / нік", self.label)
        form.addRow("Steam логін", self.login)
        form.addRow("Пароль", self.password)
        form.addRow("", show)
        form.addRow("Нотатка", self.note)
        lay.addLayout(form)
        box = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        box.accepted.connect(self.accept); box.rejected.connect(self.reject)
        lay.addWidget(box)

    def values(self):
        return dict(label=self.label.text().strip(), login=self.login.text().strip(),
                    password=self.password.text(), note=self.note.text().strip())


# --- steam autologin worker (keeps UI responsive) -------------------------
class SteamWorker(QThread):
    log = Signal(str)

    def __init__(self, login, password, launch=True):
        super().__init__()
        self._login = login; self._password = password; self._launch = launch

    def run(self):
        switch_account(self._login, self._password, self._launch, on_log=self.log.emit)


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("cs2bot")
        self.resize(920, 660)

        self.store = AccountStore()
        self._worker = None

        self.proc = QProcess(self)
        self.proc.setProcessChannelMode(QProcess.MergedChannels)
        self.proc.readyReadStandardOutput.connect(self._on_output)
        self.proc.finished.connect(self._on_finished)

        self.cur = botconfig.create_default_config()  # reads gui_config.json

        root = QWidget(); root.setObjectName("root")
        self.setCentralWidget(root)
        outer = QHBoxLayout(root); outer.setContentsMargins(0, 0, 0, 0); outer.setSpacing(0)
        outer.addWidget(self._build_sidebar())

        self.pages = QWidget()
        self.pages_lay = QVBoxLayout(self.pages)
        self.pages_lay.setContentsMargins(22, 20, 22, 20); self.pages_lay.setSpacing(0)
        outer.addWidget(self.pages, stretch=1)

        self.bot_page = self._build_bot_page()
        self.acc_page = self._build_accounts_page()
        self.pages_lay.addWidget(self.bot_page)
        self.pages_lay.addWidget(self.acc_page)
        self._show_page(0)

        # Refresh countdown + auto-apply the weekly reset once a minute.
        self._tick = QTimer(self); self._tick.timeout.connect(self._refresh_accounts)
        self._tick.start(60_000)
        self._refresh_accounts()

    # --- layout builders --------------------------------------------------
    def _build_sidebar(self) -> QWidget:
        bar = QWidget(); bar.setObjectName("sidebar"); bar.setFixedWidth(184)
        lay = QVBoxLayout(bar); lay.setContentsMargins(14, 18, 14, 18); lay.setSpacing(6)
        brand = QHBoxLayout(); brand.setSpacing(4)
        dot = QLabel("●"); dot.setObjectName("brandDot")
        name = QLabel("cs2bot"); name.setObjectName("brand")
        brand.addWidget(dot); brand.addWidget(name); brand.addStretch(1)
        lay.addLayout(brand); lay.addSpacing(14)

        self.nav_bot = QPushButton("▶  Бот"); self.nav_bot.setObjectName("nav")
        self.nav_acc = QPushButton("👥  Акаунти"); self.nav_acc.setObjectName("nav")
        for b in (self.nav_bot, self.nav_acc):
            b.setCheckable(True)
        self.nav_bot.clicked.connect(lambda: self._show_page(0))
        self.nav_acc.clicked.connect(lambda: self._show_page(1))
        lay.addWidget(self.nav_bot); lay.addWidget(self.nav_acc)
        lay.addStretch(1)
        self.side_status = QLabel("Зупинено"); self.side_status.setObjectName("sub")
        lay.addWidget(self.side_status)
        return bar

    def _build_bot_page(self) -> QWidget:
        page = QWidget(); lay = QVBoxLayout(page); lay.setContentsMargins(0, 0, 0, 0); lay.setSpacing(14)

        head = QHBoxLayout()
        h = QLabel("Керування ботом"); h.setObjectName("h1")
        head.addWidget(h); head.addStretch(1)
        self.status_pill = QLabel("Зупинено"); self.status_pill.setObjectName("pill")
        head.addWidget(self.status_pill)
        lay.addLayout(head)

        # active-account strip
        strip, s_lay = _card("Активний акаунт")
        row = QHBoxLayout()
        self.active_lbl = QLabel("—")
        f = QFont(); f.setPointSize(14); f.setBold(True); self.active_lbl.setFont(f)
        self.relogin_btn = QPushButton("↻  Перелогінити + запустити CS2")
        self.relogin_btn.setObjectName("primary")
        self.relogin_btn.clicked.connect(self._relogin_active)
        row.addWidget(self.active_lbl); row.addStretch(1); row.addWidget(self.relogin_btn)
        s_lay.addLayout(row)
        lay.addWidget(strip)

        # settings card
        card, c_lay = _card("Налаштування")
        self.model_box = QComboBox()
        for label, value in _model_choices():
            self.model_box.addItem(label, userData=value)
        self._select_data(self.model_box, _saved_weights_choice())
        self.mode_box = QComboBox()
        for label, mission in GAME_MODES:
            self.mode_box.addItem(label, userData=mission)
        for i in range(1, self.mode_box.count()):
            self.mode_box.model().item(i).setEnabled(False)
        self.mode_box.setCurrentIndex(0)
        self.aggression_box = QComboBox()
        for key in ("calm", "medium", "aggressive"):
            self.aggression_box.addItem(PRESET_LABELS[key], userData=key)
        i = self.aggression_box.findData(_current_aggression())
        if i >= 0: self.aggression_box.setCurrentIndex(i)

        self.platform_box = QComboBox()
        for label, value in _platform_choices():
            self.platform_box.addItem(label, userData=value)
        self._select_data(self.platform_box, _saved_platform())
        self.platform_box.currentIndexChanged.connect(self._on_platform_changed)

        grid = QFormLayout(); grid.setSpacing(10)
        grid.addRow("Система", self.platform_box)
        grid.addRow("Модель", self.model_box)
        grid.addRow("Режим", self.mode_box)
        grid.addRow("Агресивність", self.aggression_box)
        c_lay.addLayout(grid)

        # Says which capture/mouse/keyboard backends the choice above implies,
        # and refuses silently-broken combinations (X11 profile on a Wayland
        # session captures a black screen).
        self.platform_hint = QLabel(); self.platform_hint.setWordWrap(True)
        self.platform_hint.setObjectName("sub")
        c_lay.addWidget(self.platform_hint)
        self._on_platform_changed()

        self.preview_box = QCheckBox("Показувати прев'ю")
        self.preview_box.setChecked(self.cur.preview.enabled)
        self.auto_activate_box = QCheckBox("Авто-увімкнути все (без CAPS LOCK / \\)")
        self.auto_activate_box.setChecked(self.cur.auto_activate_all)
        self.auto_buy_box = QCheckBox("Авто-купівля зброї")
        self.auto_buy_box.setChecked(self.cur.aim.auto_buy.enabled)
        self.debug_box = QCheckBox("Показувати всі логи (debug)")
        self.debug_box.setChecked(self.cur.debug_logging)
        self.sandbox_box = QCheckBox("Запускати CS2 в пісочниці (firejail, лише X11)")
        self.sandbox_box.setChecked(self.cur.sandbox_enabled)
        for b in (self.preview_box, self.auto_activate_box, self.auto_buy_box,
                  self.debug_box, self.sandbox_box):
            c_lay.addWidget(b)

        self.click_hint = QLabel(); self.click_hint.setWordWrap(True); self.click_hint.setObjectName("sub")
        c_lay.addWidget(self.click_hint)
        reset_btn = QPushButton("Скинути клік-точки")
        reset_btn.clicked.connect(self._reset_clicks)
        c_lay.addWidget(reset_btn, alignment=Qt.AlignLeft)
        self._update_click_hint()
        lay.addWidget(card)

        # controls
        btn_row = QHBoxLayout()
        self.play_btn = QPushButton("▶  Play"); self.play_btn.setObjectName("play")
        self.play_btn.clicked.connect(self._play)
        self.stop_btn = QPushButton("■  Stop"); self.stop_btn.setObjectName("stop")
        self.stop_btn.setEnabled(False); self.stop_btn.clicked.connect(self._stop)
        self.stop_all_btn = QPushButton("⏹  Stop усе (+ вбити CS2)")
        self.stop_all_btn.setObjectName("stopall")
        self.stop_all_btn.setEnabled(False); self.stop_all_btn.clicked.connect(self._stop_all)
        btn_row.addWidget(self.play_btn, stretch=2)
        btn_row.addWidget(self.stop_btn, stretch=1)
        btn_row.addWidget(self.stop_all_btn, stretch=1)
        lay.addLayout(btn_row)

        self.log = QTextEdit(); self.log.setObjectName("log"); self.log.setReadOnly(True)
        lay.addWidget(self.log, stretch=1)
        return page

    def _build_accounts_page(self) -> QWidget:
        page = QWidget(); lay = QVBoxLayout(page); lay.setContentsMargins(0, 0, 0, 0); lay.setSpacing(14)

        head = QHBoxLayout()
        h = QLabel("Акаунти"); h.setObjectName("h1")
        head.addWidget(h); head.addStretch(1)
        self.reset_lbl = QLabel("—"); self.reset_lbl.setObjectName("sub")
        head.addWidget(self.reset_lbl)
        lay.addLayout(head)

        self.acc_auto_relogin = QCheckBox(
            "Автоперелогін: при налочці активного одразу логінити наступний зверху")
        lay.addWidget(self.acc_auto_relogin)

        # toolbar
        tb = QHBoxLayout(); tb.setSpacing(8)
        def mk(text, slot, obj=None):
            b = QPushButton(text)
            if obj: b.setObjectName(obj)
            b.clicked.connect(slot); return b
        tb.addWidget(mk("➕ Додати", self._acc_add, "primary"))
        tb.addWidget(mk("✏ Редагувати", self._acc_edit))
        tb.addWidget(mk("🔒 Налочка", self._acc_lock))
        tb.addWidget(mk("🔓 Зняти", self._acc_unlock))
        tb.addWidget(mk("⬆", lambda: self._acc_move(-1)))
        tb.addWidget(mk("⬇", lambda: self._acc_move(1)))
        tb.addStretch(1)
        tb.addWidget(mk("📋 Логін", lambda: self._acc_copy("login")))
        tb.addWidget(mk("📋 Пароль", lambda: self._acc_copy("password")))
        tb.addWidget(mk("▶ Залогінити", self._acc_login, "primary"))
        tb.addWidget(mk("🗑", self._acc_delete, "danger"))
        lay.addLayout(tb)

        self.acc_model = AccountsModel(self.store)
        self.table = QTableView()
        self.table.setModel(self.acc_model)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setAlternatingRowColors(True)
        self.table.verticalHeader().setVisible(False)
        self.table.setShowGrid(False)
        self.table.doubleClicked.connect(lambda _i: self._acc_edit())
        hh = self.table.horizontalHeader()
        hh.setSectionResizeMode(QHeaderView.ResizeToContents)
        hh.setSectionResizeMode(5, QHeaderView.Stretch)  # note column takes slack
        hh.setSectionResizeMode(0, QHeaderView.Fixed); self.table.setColumnWidth(0, 34)
        _shadow(self.table)
        lay.addWidget(self.table, stretch=1)
        return page

    # --- navigation -------------------------------------------------------
    def _show_page(self, i: int):
        self.bot_page.setVisible(i == 0)
        self.acc_page.setVisible(i == 1)
        self.nav_bot.setChecked(i == 0)
        self.nav_acc.setChecked(i == 1)
        if i == 1:
            self._refresh_accounts()

    # --- accounts actions -------------------------------------------------
    def _selected_account(self):
        idx = self.table.selectionModel().currentIndex() if hasattr(self, "table") else None
        if idx is None or not idx.isValid():
            return None
        return self.acc_model.account_at(idx.row())

    def _refresh_accounts(self):
        if not hasattr(self, "acc_model"):
            return
        self.acc_model.refresh()
        total, locked = self.store.counts()
        nr = next_reset_dt()
        self.reset_lbl.setText(
            f"Скид налочок: середа 03:00 ({_fmt_left(nr)})   ·   "
            f"активних {total - locked}/{total}")
        self._refresh_active_strip()

    def _refresh_active_strip(self):
        a = self.store.active()
        if a is None:
            total, _ = self.store.counts()
            self.active_lbl.setText("немає вільних (усі в налочці)" if total else "акаунтів нема")
            self.relogin_btn.setEnabled(False)
        else:
            self.active_lbl.setText(f"{a.label or a.login or '—'}")
            self.relogin_btn.setEnabled(True)

    def _acc_add(self):
        dlg = AccountDialog(self)
        if dlg.exec() == QDialog.Accepted:
            v = dlg.values()
            if not v["login"] and not v["label"]:
                return
            self.store.add(**v)
            self._refresh_accounts()

    def _acc_edit(self):
        a = self._selected_account()
        if not a: return
        dlg = AccountDialog(self, account=a)
        if dlg.exec() == QDialog.Accepted:
            self.store.update(a.id, **dlg.values())
            self._refresh_accounts()

    def _acc_delete(self):
        a = self._selected_account()
        if not a: return
        if QMessageBox.question(self, "Видалити", f"Видалити акаунт «{a.label or a.login}»?") \
                == QMessageBox.Yes:
            self.store.delete(a.id)
            self._refresh_accounts()

    def _acc_lock(self):
        a = self._selected_account()
        if not a: return
        was_active = self.store.active()
        self.store.set_locked(a.id, True)
        self._refresh_accounts()
        # "до пустім акаунт юзається той шо з самого верху": if the account we
        # just locked WAS the active one, log the new top account in.
        if self.acc_auto_relogin.isChecked() and was_active and was_active.id == a.id:
            self._relogin_active()

    def _acc_unlock(self):
        a = self._selected_account()
        if not a: return
        self.store.set_locked(a.id, False)
        self._refresh_accounts()

    def _acc_move(self, delta: int):
        a = self._selected_account()
        if not a: return
        self.store.move(a.id, delta)
        self._refresh_accounts()

    def _acc_copy(self, field: str):
        a = self._selected_account()
        if not a: return
        QApplication.clipboard().setText(getattr(a, field) or "")
        self.statusBar().showMessage(f"Скопійовано {field}", 2000)

    def _acc_login(self):
        a = self._selected_account()
        if not a:
            return
        self._start_login(a)

    def _relogin_active(self):
        a = self.store.active()
        if a is None:
            self._append_log("[gui] нема активного акаунта для логіну\n")
            return
        self._start_login(a)

    def _start_login(self, a):
        if self._worker and self._worker.isRunning():
            self._append_log("[gui] логін уже виконується\n")
            return
        self._show_page(0)  # show the log
        self._append_log(f"\n[gui] логін як «{a.label or a.login}»...\n")
        self.store.mark_login(a.id)
        self._worker = SteamWorker(a.login, a.password, launch=True)
        self._worker.log.connect(lambda m: self._append_log(m + "\n"))
        self._worker.finished.connect(self._refresh_accounts)
        self._worker.start()

    # --- helpers ----------------------------------------------------------
    def _select_data(self, box: QComboBox, value: str) -> None:
        i = box.findData(value)
        box.setCurrentIndex(i if i >= 0 else 0)

    def _on_platform_changed(self) -> None:
        profile = platform_profiles.resolve(self.platform_box.currentData())
        problems = platform_profiles.check(profile)
        try:
            from grabbers import list_grabbers
            have = list_grabbers()
            grabber = next((g for g in profile.grabbers if g in have), "—")
        except Exception:
            grabber = "—"
        info = (f"Захоплення: {grabber} · миша: {profile.mice[0] if profile.mice else '—'}"
                f" · клавіатура: {profile.keyboards[0] if profile.keyboards else '—'}")
        if problems:
            self.platform_hint.setText(
                f"{info}<br><span style='color:{AMBER}'>⚠ " + "; ".join(problems) + "</span>")
        else:
            self.platform_hint.setText(info)
        # Windows isn't wired up - don't let Play run with it selected.
        if hasattr(self, "play_btn"):   # not built yet on the first call
            self.play_btn.setEnabled(profile.supported and
                                     self.proc.state() == QProcess.NotRunning)

    def _update_click_hint(self) -> None:
        n = _click_points_count()
        if n:
            self.click_hint.setText(
                f"Клік-точки автозапуску: записано {n}. "
                f"ctrl+shift+k в грі — скинути й записати наново.")
        else:
            self.click_hint.setText(
                "Клік-точки автозапуску не записано (буде запасний варіант, ймовірно неточний). "
                "В грі навести на кожну кнопку по черзі (Play, Practice, режим, GO...) і тиснути ctrl+k.")

    def _reset_clicks(self) -> None:
        CLICKS_FILE.unlink(missing_ok=True)
        self._update_click_hint()

    def _append_log(self, text: str) -> None:
        self.log.insertPlainText(text)
        self.log.ensureCursorVisible()

    def _save_config(self) -> None:
        import json
        data = {
            "weights_path": self.model_box.currentData(),
            "platform_mode": self.platform_box.currentData(),
            "mission": self.mode_box.currentData(),
            "preview_enabled": self.preview_box.isChecked(),
            "auto_activate_all": self.auto_activate_box.isChecked(),
            "auto_buy_enabled": self.auto_buy_box.isChecked(),
            "debug_logging": self.debug_box.isChecked(),
            "sandbox_enabled": self.sandbox_box.isChecked(),
            "aggression": self.aggression_box.currentData(),
        }
        botconfig.GUI_CONFIG_PATH.write_text(json.dumps(data, indent=2), encoding="utf-8")

    def _toggle_inputs(self, enabled: bool) -> None:
        for w in (self.model_box, self.mode_box, self.preview_box,
                  self.auto_activate_box, self.auto_buy_box, self.debug_box,
                  self.sandbox_box, self.aggression_box, self.platform_box):
            w.setEnabled(enabled)

    def _set_status(self, text: str) -> None:
        self.status_pill.setText(text)
        self.side_status.setText(text)

    # --- process control (unchanged behaviour) ----------------------------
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
        self._set_status("Працює...")

    def _stop(self) -> None:
        if self.proc.state() == QProcess.NotRunning:
            return
        self.proc.terminate()
        if not self.proc.waitForFinished(3000):
            self.proc.kill()

    def _stop_all(self) -> None:
        self._stop()
        try:
            subprocess.run(["pkill", "-f", "linuxsteamrt64/cs2"], check=False)
        except Exception as e:
            self._append_log(f"\n[gui] could not kill CS2: {e}\n")

    def _on_output(self) -> None:
        text = bytes(self.proc.readAllStandardOutput()).decode("utf-8", "replace")
        self._append_log(text)

    def _on_finished(self) -> None:
        self.play_btn.setEnabled(True)
        self.stop_btn.setEnabled(False)
        self.stop_all_btn.setEnabled(False)
        self._toggle_inputs(True)
        self._set_status("Зупинено")
        self._update_click_hint()
        self._on_platform_changed()   # keeps Play disabled for unsupported profiles

    def closeEvent(self, event) -> None:
        if self.proc.state() != QProcess.NotRunning:
            self.proc.terminate()
            self.proc.waitForFinished(3000)
        if self._worker and self._worker.isRunning():
            self._worker.wait(2000)
        self.store.close()
        event.accept()


def main() -> int:
    app = QApplication(sys.argv)
    app.setStyleSheet(STYLE)
    win = MainWindow()
    win.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
