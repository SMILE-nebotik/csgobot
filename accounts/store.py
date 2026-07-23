"""Steam account pool with weekly-reset rotation, backed by SQLite.

The bot plays under whatever Steam account is logged in. Accounts pick up a
competitive cooldown ("налочка"); a locked account sinks to the bottom and the
top unlocked one becomes active. Every Wednesday 03:00 (local) all locks clear
at once - that is the whole reset rule, not a per-account timer.

Ordering is `locked ASC, position ASC`: unlocked rows stay in their manual
order, locked rows fall below them without being physically moved, so a reset
just flips the flag and they return to where they were.

Passwords are stored in plaintext - that is the price of `steam -login`
autologin (accounts/steam.py). The db lives in .gitignore.
"""
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import List, Optional

DB_PATH = Path(__file__).resolve().parent.parent / "accounts.db"
_WED = 2  # datetime.weekday(): Mon=0 ... Wed=2
_RESET_HOUR = 3


@dataclass
class Account:
    id: int
    label: str
    login: str
    password: str
    note: str
    position: int
    locked: bool
    locked_at: Optional[str]
    added_at: Optional[str]
    last_login_at: Optional[str]


def _prev_wed_03(now: datetime) -> datetime:
    """Most recent Wednesday 03:00 at or before `now`."""
    anchor = now.replace(hour=_RESET_HOUR, minute=0, second=0, microsecond=0)
    # Days since the last Wednesday (0 if today is Wed).
    back = (now.weekday() - _WED) % 7
    cand = anchor - timedelta(days=back)
    if cand > now:               # today is Wed but before 03:00 -> last week's
        cand -= timedelta(days=7)
    return cand


def next_reset_dt(now: Optional[datetime] = None) -> datetime:
    """Next Wednesday 03:00 - what the header counts down to."""
    now = now or datetime.now()
    return _prev_wed_03(now) + timedelta(days=7)


class AccountStore:
    def __init__(self, db_path=DB_PATH, now: Optional[datetime] = None):
        # check_same_thread=False: the GUI touches this from a worker thread too.
        self.db = sqlite3.connect(str(db_path), check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self._init_schema()
        self.apply_weekly_reset(now or datetime.now())

    def _init_schema(self) -> None:
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS accounts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                label TEXT NOT NULL DEFAULT '',
                login TEXT NOT NULL DEFAULT '',
                password TEXT NOT NULL DEFAULT '',
                note TEXT NOT NULL DEFAULT '',
                position INTEGER NOT NULL DEFAULT 0,
                locked INTEGER NOT NULL DEFAULT 0,
                locked_at TEXT,
                added_at TEXT,
                last_login_at TEXT
            );
            CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);
        """)
        self.db.commit()

    # --- weekly reset ---------------------------------------------------
    def _meta_get(self, key: str) -> Optional[str]:
        row = self.db.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
        return row["value"] if row else None

    def _meta_set(self, key: str, value: str) -> None:
        self.db.execute(
            "INSERT INTO meta(key,value) VALUES(?,?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, value))

    def apply_weekly_reset(self, now: Optional[datetime] = None) -> bool:
        """Clear every lock if a Wednesday-03:00 boundary passed since the last
        reset. Returns True when it actually reset something."""
        now = now or datetime.now()
        boundary = _prev_wed_03(now)
        last = self._meta_get("last_reset")
        if last is not None and datetime.fromisoformat(last) >= boundary:
            return False
        self.db.execute("UPDATE accounts SET locked=0, locked_at=NULL")
        self._meta_set("last_reset", now.isoformat())
        self.db.commit()
        return True

    # --- reads ----------------------------------------------------------
    def all(self) -> List[Account]:
        """Rotation order: unlocked (by position) first, locked sink below."""
        rows = self.db.execute(
            "SELECT * FROM accounts ORDER BY locked ASC, position ASC, id ASC")
        return [self._row(r) for r in rows]

    def active(self) -> Optional[Account]:
        """Top unlocked account - the one to be logged in. None if all locked."""
        r = self.db.execute(
            "SELECT * FROM accounts WHERE locked=0 "
            "ORDER BY position ASC, id ASC LIMIT 1").fetchone()
        return self._row(r) if r else None

    def counts(self):
        row = self.db.execute(
            "SELECT COUNT(*) n, COALESCE(SUM(locked),0) locked FROM accounts").fetchone()
        return int(row["n"]), int(row["locked"])

    @staticmethod
    def _row(r: sqlite3.Row) -> Account:
        return Account(
            id=r["id"], label=r["label"], login=r["login"], password=r["password"],
            note=r["note"], position=r["position"], locked=bool(r["locked"]),
            locked_at=r["locked_at"], added_at=r["added_at"],
            last_login_at=r["last_login_at"])

    # --- writes ---------------------------------------------------------
    def add(self, label="", login="", password="", note="") -> int:
        pos = (self.db.execute(
            "SELECT COALESCE(MAX(position),-1)+1 FROM accounts").fetchone()[0])
        cur = self.db.execute(
            "INSERT INTO accounts(label,login,password,note,position,added_at) "
            "VALUES(?,?,?,?,?,?)",
            (label, login, password, note, pos, datetime.now().isoformat()))
        self.db.commit()
        return cur.lastrowid

    def update(self, acc_id: int, **fields) -> None:
        allowed = {"label", "login", "password", "note"}
        cols = {k: v for k, v in fields.items() if k in allowed}
        if not cols:
            return
        sets = ", ".join(f"{k}=?" for k in cols)
        self.db.execute(f"UPDATE accounts SET {sets} WHERE id=?",
                        (*cols.values(), acc_id))
        self.db.commit()

    def delete(self, acc_id: int) -> None:
        self.db.execute("DELETE FROM accounts WHERE id=?", (acc_id,))
        self.db.commit()

    def set_locked(self, acc_id: int, locked: bool) -> None:
        self.db.execute(
            "UPDATE accounts SET locked=?, locked_at=? WHERE id=?",
            (1 if locked else 0,
             datetime.now().isoformat() if locked else None, acc_id))
        self.db.commit()

    def mark_login(self, acc_id: int) -> None:
        self.db.execute("UPDATE accounts SET last_login_at=? WHERE id=?",
                        (datetime.now().isoformat(), acc_id))
        self.db.commit()

    def move(self, acc_id: int, delta: int) -> None:
        """Swap position with the neighbour above (-1) or below (+1) in the
        full order, so ⬆/⬇ reorder the manual queue."""
        order = self.all()
        idx = next((i for i, a in enumerate(order) if a.id == acc_id), None)
        if idx is None:
            return
        j = idx + delta
        if not (0 <= j < len(order)):
            return
        a, b = order[idx], order[j]
        self.db.execute("UPDATE accounts SET position=? WHERE id=?", (b.position, a.id))
        self.db.execute("UPDATE accounts SET position=? WHERE id=?", (a.position, b.id))
        # Equal positions (e.g. legacy rows) would not visibly swap - nudge.
        if a.position == b.position:
            self.db.execute("UPDATE accounts SET position=? WHERE id=?",
                            (a.position + delta, a.id))
        self.db.commit()

    def close(self) -> None:
        self.db.close()
