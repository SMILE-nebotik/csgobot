"""Minimal i18n for gui.py - a flat key -> {lang: text} dict.

No framework needed at this size. Selected language is persisted in
gui_config.json; MainWindow._retranslate_ui() re-applies text to every widget
live, no restart needed.
"""
from typing import Dict, Tuple

LANGS: Tuple[Tuple[str, str], ...] = (
    ("uk", "Українська"), ("en", "English"), ("ru", "Русский"),
)
_LANG_CODES = {code for code, _ in LANGS}
_DEFAULT = "uk"
_current = _DEFAULT

STRINGS: Dict[str, Dict[str, str]] = {
    # --- game modes ---
    "mode_dm":       {"uk": "DM", "en": "DM", "ru": "DM"},
    "mode_5v5":      {"uk": "5v5 (в розробці)", "en": "5v5 (in development)", "ru": "5v5 (в разработке)"},
    "mode_2v2":      {"uk": "2v2 (в розробці)", "en": "2v2 (in development)", "ru": "2v2 (в разработке)"},

    # --- aggression presets ---
    "aggr_calm":       {"uk": "Спокійний", "en": "Calm", "ru": "Спокойный"},
    "aggr_medium":     {"uk": "Середній", "en": "Medium", "ru": "Средний"},
    "aggr_aggressive": {"uk": "Агресивний", "en": "Aggressive", "ru": "Агрессивный"},

    # --- accounts table ---
    "col_label":     {"uk": "Мітка", "en": "Label", "ru": "Метка"},
    "col_login":     {"uk": "Логін", "en": "Login", "ru": "Логин"},
    "col_password":  {"uk": "Пароль", "en": "Password", "ru": "Пароль"},
    "col_status":    {"uk": "Статус", "en": "Status", "ru": "Статус"},
    "col_note":      {"uk": "Нотатка", "en": "Note", "ru": "Заметка"},
    "col_last_login": {"uk": "Ост. вхід", "en": "Last login", "ru": "Посл. вход"},
    "col_added":     {"uk": "Додано", "en": "Added", "ru": "Добавлено"},
    "status_locked":  {"uk": "🔒 налочка", "en": "🔒 on cooldown", "ru": "🔒 налочка"},
    "status_active":  {"uk": "● активний", "en": "● active", "ru": "● активен"},
    "status_queued":  {"uk": "у черзі", "en": "queued", "ru": "в очереди"},
    "password_tooltip": {
        "uk": "Пароль прихований. Кнопка «Копі пароль» скопіює в буфер.",
        "en": "Password is hidden. The \"Copy password\" button copies it to the clipboard.",
        "ru": "Пароль скрыт. Кнопка «Копи пароль» скопирует его в буфер.",
    },

    # --- account dialog ---
    "dlg_account_title": {"uk": "Акаунт", "en": "Account", "ru": "Аккаунт"},
    "dlg_label":       {"uk": "Мітка / нік", "en": "Label / nickname", "ru": "Метка / ник"},
    "dlg_login":       {"uk": "Steam логін", "en": "Steam login", "ru": "Steam логин"},
    "dlg_password":    {"uk": "Пароль", "en": "Password", "ru": "Пароль"},
    "dlg_show_password": {"uk": "показати пароль", "en": "show password", "ru": "показать пароль"},
    "dlg_note":        {"uk": "Нотатка", "en": "Note", "ru": "Заметка"},
    "dlg_shared_secret": {"uk": "Shared secret (Steam Guard)", "en": "Shared secret (Steam Guard)", "ru": "Shared secret (Steam Guard)"},
    "dlg_load_mafile": {"uk": "Завантажити .maFile…", "en": "Load .maFile…", "ru": "Загрузить .maFile…"},
    "dlg_mafile_loaded": {"uk": "Секрет завантажено з {name}", "en": "Secret loaded from {name}", "ru": "Секрет загружен из {name}"},
    "dlg_mafile_error": {"uk": "Не вдалося прочитати .maFile: {e}", "en": "Failed to read .maFile: {e}", "ru": "Не удалось прочитать .maFile: {e}"},

    # --- relative time ---
    "time_soon":   {"uk": "скоро", "en": "soon", "ru": "скоро"},
    "time_days":   {"uk": "через {d}д {h}г", "en": "in {d}d {h}h", "ru": "через {d}д {h}ч"},
    "time_hours":  {"uk": "через {h}г {m}хв", "en": "in {h}h {m}m", "ru": "через {h}ч {m}мин"},
    "time_mins":   {"uk": "через {m}хв", "en": "in {m}m", "ru": "через {m}мин"},

    # --- sidebar ---
    "nav_bot":       {"uk": "▶  Бот", "en": "▶  Bot", "ru": "▶  Бот"},
    "nav_accounts":  {"uk": "👥  Акаунти", "en": "👥  Accounts", "ru": "👥  Аккаунты"},
    "nav_about":     {"uk": "ℹ  Про програму", "en": "ℹ  About", "ru": "ℹ  О программе"},
    "status_stopped": {"uk": "Зупинено", "en": "Stopped", "ru": "Остановлено"},
    "status_running": {"uk": "Працює...", "en": "Running...", "ru": "Работает..."},

    # --- bot page ---
    "h1_bot":          {"uk": "Керування ботом", "en": "Bot control", "ru": "Управление ботом"},
    "card_active_account": {"uk": "Активний акаунт", "en": "Active account", "ru": "Активный аккаунт"},
    "btn_relogin":     {"uk": "↻  Перелогінити + запустити CS2", "en": "↻  Relogin + launch CS2", "ru": "↻  Перелогиниться + запустить CS2"},
    "card_settings":   {"uk": "Налаштування", "en": "Settings", "ru": "Настройки"},
    "field_system":    {"uk": "Система", "en": "System", "ru": "Система"},
    "field_model":     {"uk": "Модель", "en": "Model", "ru": "Модель"},
    "field_mode":      {"uk": "Режим", "en": "Mode", "ru": "Режим"},
    "field_aggression": {"uk": "Агресивність", "en": "Aggression", "ru": "Агрессивность"},
    "chk_preview":     {"uk": "Показувати прев'ю", "en": "Show preview", "ru": "Показывать превью"},
    "chk_auto_activate": {"uk": "Авто-увімкнути все (без CAPS LOCK / \\)", "en": "Auto-activate everything (skip CAPS LOCK / \\)", "ru": "Авто-включить всё (без CAPS LOCK / \\)"},
    "chk_auto_buy":    {"uk": "Авто-купівля зброї", "en": "Auto-buy weapons", "ru": "Авто-покупка оружия"},
    "chk_debug":       {"uk": "Показувати всі логи (debug)", "en": "Show all logs (debug)", "ru": "Показывать все логи (debug)"},
    "chk_sandbox":     {"uk": "Запускати CS2 в пісочниці (firejail, лише X11)", "en": "Run CS2 sandboxed (firejail, X11 only)", "ru": "Запускать CS2 в песочнице (firejail, только X11)"},
    "btn_reset_clicks": {"uk": "Скинути клік-точки", "en": "Reset click points", "ru": "Сбросить клик-точки"},
    "clicks_recorded": {
        "uk": "Клік-точки автозапуску: записано {n}. ctrl+shift+k в грі — скинути й записати наново.",
        "en": "Auto-launch click points: {n} recorded. ctrl+shift+k in-game to reset and record again.",
        "ru": "Клик-точки автозапуска: записано {n}. ctrl+shift+k в игре — сбросить и записать заново.",
    },
    "clicks_missing": {
        "uk": "Клік-точки автозапуску не записано (буде запасний варіант, ймовірно неточний). В грі навести на кожну кнопку по черзі (Play, Practice, режим, GO...) і тиснути ctrl+k.",
        "en": "No auto-launch click points recorded (a fallback will be used, likely inaccurate). In-game, point at each button in order (Play, Practice, mode, GO...) and press ctrl+k.",
        "ru": "Клик-точки автозапуска не записаны (будет запасной вариант, вероятно неточный). В игре навести на каждую кнопку по очереди (Play, Practice, режим, GO...) и нажать ctrl+k.",
    },
    "btn_play":    {"uk": "▶  Play", "en": "▶  Play", "ru": "▶  Play"},
    "btn_stop":    {"uk": "■  Stop", "en": "■  Stop", "ru": "■  Stop"},
    "btn_stop_all": {"uk": "⏹  Stop усе (+ вбити CS2)", "en": "⏹  Stop all (+ kill CS2)", "ru": "⏹  Stop всё (+ убить CS2)"},

    # --- accounts page ---
    "h1_accounts": {"uk": "Акаунти", "en": "Accounts", "ru": "Аккаунты"},
    "chk_auto_relogin": {
        "uk": "Автоперелогін: при налочці активного одразу логінити наступний зверху",
        "en": "Auto-relogin: log in the next account immediately when the active one goes on cooldown",
        "ru": "Автоперелогин: при налочке активного сразу логинить следующий сверху",
    },
    "btn_add":    {"uk": "➕ Додати", "en": "➕ Add", "ru": "➕ Добавить"},
    "btn_edit":   {"uk": "✏ Редагувати", "en": "✏ Edit", "ru": "✏ Редактировать"},
    "btn_lock":   {"uk": "🔒 Налочка", "en": "🔒 Cooldown", "ru": "🔒 Налочка"},
    "btn_unlock": {"uk": "🔓 Зняти", "en": "🔓 Unlock", "ru": "🔓 Снять"},
    "btn_copy_login": {"uk": "📋 Логін", "en": "📋 Login", "ru": "📋 Логин"},
    "btn_copy_password": {"uk": "📋 Пароль", "en": "📋 Password", "ru": "📋 Пароль"},
    "btn_login":  {"uk": "▶ Залогінити", "en": "▶ Log in", "ru": "▶ Залогинить"},
    "reset_countdown": {
        "uk": "Скид налочок: середа 03:00 ({left})   ·   активних {a}/{b}",
        "en": "Cooldown reset: Wednesday 03:00 ({left})   ·   active {a}/{b}",
        "ru": "Сброс налочек: среда 03:00 ({left})   ·   активных {a}/{b}",
    },
    "no_free_accounts": {"uk": "немає вільних (усі в налочці)", "en": "none free (all on cooldown)", "ru": "нет свободных (все в налочке)"},
    "no_accounts": {"uk": "акаунтів нема", "en": "no accounts", "ru": "аккаунтов нет"},
    "confirm_delete_title": {"uk": "Видалити", "en": "Delete", "ru": "Удалить"},
    "confirm_delete_msg": {
        "uk": "Видалити акаунт «{name}»?", "en": "Delete account \"{name}\"?", "ru": "Удалить аккаунт «{name}»?",
    },
    "copied": {"uk": "Скопійовано {field}", "en": "Copied {field}", "ru": "Скопировано {field}"},
    "field_login_name": {"uk": "логін", "en": "login", "ru": "логин"},
    "field_password_name": {"uk": "пароль", "en": "password", "ru": "пароль"},

    # --- log messages ---
    "log_no_active_account": {"uk": "[gui] нема активного акаунта для логіну\n", "en": "[gui] no active account to log in with\n", "ru": "[gui] нет активного аккаунта для логина\n"},
    "log_login_in_progress": {"uk": "[gui] логін уже виконується\n", "en": "[gui] a login is already in progress\n", "ru": "[gui] логин уже выполняется\n"},
    "log_logging_in_as": {"uk": "\n[gui] логін як «{name}»...\n", "en": "\n[gui] logging in as \"{name}\"...\n", "ru": "\n[gui] логин как «{name}»...\n"},
    "log_could_not_kill_cs2": {"uk": "\n[gui] не вдалось вбити CS2: {e}\n", "en": "\n[gui] could not kill CS2: {e}\n", "ru": "\n[gui] не удалось убить CS2: {e}\n"},

    # --- language selector ---
    "field_language": {"uk": "Мова", "en": "Language", "ru": "Язык"},

    # --- about page ---
    "nav_about_title": {"uk": "Про програму", "en": "About", "ru": "О программе"},
    "about_tagline": {
        "uk": "Офлайн-бот для CS2: комп'ютерний зір + автонавігація по навмешу",
        "en": "Offline CS2 bot: computer-vision aim + navmesh autopilot",
        "ru": "Оффлайн-бот для CS2: компьютерное зрение + автонавигация по навмешу",
    },
    "about_developer": {"uk": "Розробник", "en": "Developer", "ru": "Разработчик"},
    "stat_runtime": {"uk": "Час роботи", "en": "Total runtime", "ru": "Время работы"},
    "stat_accounts": {"uk": "Акаунтів", "en": "Accounts", "ru": "Аккаунтов"},
    "stat_sessions": {"uk": "Запусків", "en": "Sessions", "ru": "Запусков"},
    "stat_first_used": {"uk": "Перший запуск", "en": "First used", "ru": "Первый запуск"},
    "never": {"uk": "ще не запускався", "en": "never run yet", "ru": "ещё не запускался"},
    "duration_hm": {"uk": "{h}г {m}хв", "en": "{h}h {m}m", "ru": "{h}ч {m}мин"},
    "duration_m":  {"uk": "{m}хв", "en": "{m}m", "ru": "{m}мин"},

    # --- system/model combo boxes ---
    "auto_prefix": {"uk": "Авто ({label})", "en": "Auto ({label})", "ru": "Авто ({label})"},
    "model_auto_best": {"uk": "Авто — найкраща", "en": "Auto — best", "ru": "Авто — лучшая"},
    "model_now": {"uk": " (зараз {name})", "en": " (currently {name})", "ru": " (сейчас {name})"},
    "model_none_found": {"uk": " (моделей не знайдено)", "en": " (no models found)", "ru": " (модели не найдены)"},
    "model_read_error": {
        "uk": "(не вдалось прочитати моделі: {e})", "en": "(could not read models: {e})", "ru": "(не удалось прочитать модели: {e})",
    },
    "hint_capture": {
        "uk": "Захоплення: {a} · миша: {b} · клавіатура: {c}",
        "en": "Capture: {a} · mouse: {b} · keyboard: {c}",
        "ru": "Захват: {a} · мышь: {b} · клавиатура: {c}",
    },
}


def set_language(code: str) -> None:
    global _current
    _current = code if code in _LANG_CODES else _DEFAULT


def get_language() -> str:
    return _current


def tr(key: str, **kwargs) -> str:
    entry = STRINGS.get(key)
    if entry is None:
        return key
    text = entry.get(_current) or entry.get(_DEFAULT) or key
    return text.format(**kwargs) if kwargs else text
