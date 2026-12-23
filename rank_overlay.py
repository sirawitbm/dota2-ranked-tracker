"""Dota Rank Tracker: a small always-on-top widget with your MMR and your last 5
games as W/L boxes with the +/- of each. Ctrl+Shift+E reads your MMR off Dota's
screen (PaddleOCR's text model); it is also read by itself whenever your Profile page is open.
Every MMR change is one game. Ctrl+Shift+R hides and shows the widget (letters changeable); click it
for the history, where you fix a misread or mark where a session started."""

import html
import ctypes
import json
import os
import re
import secrets
import shutil
import sys
import threading
import time
from ctypes import wintypes
from pathlib import Path

from tracker_update import Updates, apply_update

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from PySide6.QtCore import QEvent, QObject, QPoint, QRect, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import (QKeySequence, QAction, QColor, QCursor, QFont, QFontMetrics, QIcon, QImage,
                           QPainter, QPainterPath, QPen, QPixmap)
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QButtonGroup, QDialog, QFrame, QGridLayout,
                               QHBoxLayout, QHeaderView, QLabel, QLineEdit, QMenu, QPushButton, QStyleFactory,
                               QSystemTrayIcon, QTableWidget, QTableWidgetItem, QTabWidget, QVBoxLayout, QWidget)

VERSION = "0.4.3"
APP_TITLE = f"Dota Rank Tracker v{VERSION}"
HERE = Path(getattr(sys, "_MEIPASS", Path(__file__).parent))
DATA_DIR = Path(os.environ.get("APPDATA", Path.home())) / "DotaRankTracker"
SETTINGS = DATA_DIR / "settings.json"
BACKUP_DIR = DATA_DIR / "backups"
PORTRAIT_DIR = DATA_DIR / "heroes"  # hero portraits, downloaded once each from Valve's image server
PORTRAIT_URL = "https://cdn.cloudflare.steamstatic.com/apps/dota2/images/dota_react/heroes/{}.png"
MEDAL = DATA_DIR / "medal.png"  # snapshot of your medal from Dota's screen
START_SPOT = DATA_DIR / "start_spot.png"  # what the first History click hits (the Dota logo) in the menus
RETYPE_MS = 10 * 60 * 1000  # no ranked game ends this fast, so a re-capture this soon replaces the last one
# hotkey id -> (setting, what it does, default letter); each is Ctrl+Shift+<letter>, changeable in Hotkeys…
HOTKEYS = {1: ("hide", "Hide / show the widget", "R"), 2: ("capture", "Capture MMR", "E"),
           3: ("history", "Go to History + capture", "D")}
BACKUPS = 7  # days of settings.json copies kept in the backups folder
GSI_PORT = 3132  # Dota posts its game state here (Turbo Tracker uses 3131)
RECENT_MATCHES = 32  # only recent matches are needed to suppress duplicate GSI events
GSI_CFG = "gamestate_integration_dotaranktracker.cfg"
AFTER_GAME_S = 10  # after a game ends, wait this long, then show the widget and go to History
# s between replayed clicks for Dota's menu to switch pages: measured logo -> profile -> History,
# 0.4 worked 15/15 (~1.1 s to the MMR), 0.35 failed 2/12, 0.2 and under always failed
CLICK_GAP = 0.4
READ_MS = 4000  # how often the MMR box is looked at while Dota is in front
READ_RETRY_S = 15  # retry a failed read without repeatedly OCR'ing an unchanged wrong page
MAX_JUMP = 100  # a larger change from the last log is treated as an OCR misread

# menu and history window in the widget's colours instead of the plain Windows look
STYLE = """
QMenu { background: #171b22; border: 1px solid #2c333e; border-radius: 10px; padding: 6px; color: #e6e8eb; font: 10pt "Segoe UI"; }
QMenu::item { padding: 7px 28px 7px 14px; border-radius: 6px; }
QMenu::item:selected { background: #2a303b; }
QMenu::separator { height: 1px; background: #2c333e; margin: 5px 8px; }
QToolTip { background: #171b22; color: #e6e8eb; border: 1px solid #2c333e; padding: 6px; }
QPushButton#autoCapture { background: #1d222b; color: #a7afbc; border: 1px solid #414a59;
                          border-radius: 6px; font: 600 7pt "Segoe UI"; }
QPushButton#autoCapture:checked { background: #20392b; color: #9de3ae; border-color: #3a7450; }
QPushButton#autoCapture:hover { border-color: #a7afbc; }
#history { background: #0e1116; }
#history QLabel { color: #e6e8eb; font: 10pt "Segoe UI"; }
#history QLabel#dim { color: #8b93a1; font: 9pt "Segoe UI"; }
#history QLabel#big { font: 700 26pt "Segoe UI"; }
#history QLineEdit { background: #0b0d11; color: #e6e8eb; border: 1px solid #2c333e; border-radius: 6px;
                     padding: 4px; font: 600 11pt "Segoe UI"; }
#history QLineEdit:focus { border-color: #d9a441; }
#history QLabel#card { border-radius: 10px; padding: 8px; }
#history QFrame#segbar { background: #151a21; border: 1px solid #2c333e; border-radius: 8px; }
#history QPushButton#seg { background: transparent; color: #8b93a1; border: 0; border-radius: 6px; padding: 5px 0;
                           font: 9pt "Segoe UI"; }
#history QPushButton#seg:hover { color: #e6e8eb; }
#history QPushButton#seg:checked { background: #2a303b; color: #e6e8eb; font: 600 9pt "Segoe UI"; }
#history QPushButton#seg:disabled { color: #4a5260; }
#history QPushButton { background: #c23b2a; color: #ffffff; border: 0; border-radius: 8px; padding: 8px 16px;
                       font: 600 10pt "Segoe UI"; }
#history QPushButton:hover { background: #d4493a; }
#history QTabWidget::pane { border: 0; }
#history QTabBar::tab { background: #151a21; color: #8b93a1; padding: 7px 16px; font: 9pt "Segoe UI"; }
#history QTabBar::tab:selected { background: #2a303b; color: #e6e8eb; }
QTableWidget { background: #0e1116; color: #e6e8eb; border: 1px solid #2c333e; border-radius: 8px;
               gridline-color: transparent; font: 10pt "Segoe UI"; selection-background-color: #2a303b; }
QTableWidget QLineEdit { background: #0b0d11; color: #e6e8eb; border: 1px solid #d9a441; padding: 2px 6px; }
QHeaderView::section { background: #0e1116; color: #8b93a1; border: 0; border-bottom: 1px solid #2c333e;
                       padding: 6px 4px; font: 9pt "Segoe UI"; }
"""

# history period card, in the widget's W/L box colours
TILE_LOOK = {
    "up": "background: rgba(76, 194, 107, 30); border: 1px solid rgba(76, 194, 107, 150);",
    "down": "background: rgba(224, 83, 63, 30); border: 1px solid rgba(224, 83, 63, 150);",
    "flat": "background: #151a21; border: 1px solid #2c333e;",
    "empty": "background: rgba(255, 255, 255, 6); border: 1px dashed #4a5260;",
}

WIN, LOSS, BG, LINE, TEXT, DIM, GOLD = (QColor("#4cc26b"), QColor("#e0533f"), QColor(14, 17, 22, 225),
                                        QColor("#2c333e"), QColor("#e6e8eb"), QColor("#8b93a1"), QColor("#d9a441"))


# --- settings and the MMR log -----------------------------------------------

def load_settings():
    try:
        s = json.loads(SETTINGS.read_text("utf-8"))
        if isinstance(s, dict):
            return migrate(s)
    except FileNotFoundError:
        return {}
    except (OSError, ValueError):
        pass
    # unreadable: keep a copy instead of silently overwriting the MMR log
    try:
        os.replace(SETTINGS, SETTINGS.with_name("settings.bad.json"))
    except OSError:
        pass
    return {}


def migrate(s):
    """v0.1 kept the log and session per OpenDota account; now there's just yours."""
    account = s.pop("account", None)
    s.pop("medal", None)  # was a rank number; the medal is a snapshot now
    if isinstance(s.get("mmr"), dict):
        s["mmr"] = s["mmr"].get(account) or next(iter(s["mmr"].values()), [])
    if isinstance(s.get("session"), dict):
        s["session"] = s["session"].get(account)
    return s


def backup(today=None):
    """Once a day, before the first save, keep a copy of settings.json; the last BACKUPS days stay."""
    target = BACKUP_DIR / f"settings-{today or time.strftime('%Y-%m-%d')}.json"
    if SETTINGS.exists() and not target.exists():
        BACKUP_DIR.mkdir(parents=True, exist_ok=True)
        shutil.copy2(SETTINGS, target)
        for old in sorted(BACKUP_DIR.glob("settings-*.json"))[:-BACKUPS]:
            old.unlink()


def save_settings(s):
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    try:
        backup()
    except OSError:  # a backup that can't be written must not stop the real save
        pass
    tmp = SETTINGS.with_suffix(".tmp")
    tmp.write_text(json.dumps(s), "utf-8")
    os.replace(tmp, SETTINGS)  # atomic: a crash mid-save never leaves a half-written file


def note(text):
    """One line in events.log (games starting/ending, the widget hiding/showing), to see what happened."""
    try:
        path = DATA_DIR / "events.log"
        if path.exists() and path.stat().st_size > 100_000:
            path.replace(path.with_suffix(".old.log"))
        with open(path, "a", encoding="utf-8") as f:
            f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + text + "\n")
    except OSError:
        pass


def hotkeys(settings):
    result = {}
    for name, _, default in HOTKEYS.values():
        stored = settings.get("keys", {}).get(name, default)
        if isinstance(stored, dict) and isinstance(stored.get("vk"), int) and 0 < stored["vk"] < 255 and isinstance(stored.get("mods"), int) and 0 <= stored["mods"] <= 15 and stored.get("label"):
            result[name] = stored
        else:
            letter = stored.upper() if isinstance(stored, str) and re.fullmatch("[a-zA-Z0-9]", stored) else default
            result[name] = {"mods": 6, "vk": ord(letter), "label": "Ctrl+Shift+" + letter}
    return result


def hotkey_problem(keys):
    if len({(k["mods"], k["vk"]) for k in keys.values()}) != len(keys):
        return "Each action needs its own shortcut."


class ShortcutField(QLineEdit):
    def __init__(self, binding):
        super().__init__(binding["label"])
        self.binding = binding
        self.setReadOnly(True)

    def event(self, event):
        if event.type() == QEvent.KeyPress:
            vk = event.nativeVirtualKey()
            if 0 < vk < 255 and vk not in (16, 17, 18, 91, 92, 160, 161, 162, 163, 164, 165):
                mods = event.modifiers()
                mask = sum(bit for flag, bit in ((Qt.ControlModifier, 2), (Qt.ShiftModifier, 4),
                           (Qt.AltModifier, 1), (Qt.MetaModifier, 8)) if mods & flag)
                label = QKeySequence(event.keyCombination()).toString(QKeySequence.NativeText)
                self.binding = {"mods": mask, "vk": vk, "label": label or f"VK {vk}"}
                self.setText(self.binding["label"])
            return True
        return super().event(event)


def add_log(log, mmr, now_ms):
    """Append an MMR entry; a re-capture within RETYPE_MS replaces the last one (fixes a misread)."""
    if log and now_ms - log[-1]["t"] < RETYPE_MS:
        log = log[:-1]
    return log + [{"t": now_ms, "mmr": mmr}]


def games(log):
    """Every MMR change is a game: [(time, mmr after, +/-)], oldest first. Games you
    didn't capture in between end up as one combined change."""
    return [(cur["t"], cur["mmr"], cur["mmr"] - prev["mmr"])
            for prev, cur in zip(log, log[1:]) if cur["mmr"] != prev["mmr"]]


PERIODS = (("Today", 0), ("7 days", 7), ("30 days", 30), ("90 days", 90), ("All", None))
DAY_STARTS = 6  # the day rolls over at 6 am, so a late-night session still counts as that evening


def period_start(days, now_ms):
    """Start (ms) of a period: today (0) or the last N days, each day running 6 am to 6 am;
    None = everything."""
    if days is None:
        return 0
    t = time.localtime(now_ms / 1000)
    day = t.tm_mday - (t.tm_hour < DAY_STARTS) - max(0, days - 1)  # mktime handles day 0 / negatives
    return int(time.mktime((t.tm_year, t.tm_mon, day, DAY_STARTS, 0, 0, 0, 0, -1)) * 1000)


def period_box(log, days, now_ms):
    """Summarize every available game inside the selected window."""
    w, l, total = summary(log, period_start(days, now_ms))
    if not w + l:
        return "empty", "—", "no games"
    look = "up" if total > 0 else "down" if total < 0 else "flat"
    return look, f"{total:+d}", f"{w}–{l} · {round(100 * w / (w + l))}% wins · {w + l} game{'s' * (w + l != 1)}"


def summary(log, since):
    """(wins, losses, mmr total) of the games captured at/after `since` (ms)."""
    ds = [d for t, _, d in games(log) if t >= since]
    wins = sum(d > 0 for d in ds)
    return wins, len(ds) - wins, sum(ds)


def daily_results(log, since=0):
    """(day start, wins, losses, MMR change), newest first; days run 6 am to 6 am."""
    days = {}
    for t, _, delta in games(log):
        if t < since:
            continue
        day = period_start(0, t)
        wins, losses, total = days.get(day, (0, 0, 0))
        days[day] = wins + (delta > 0), losses + (delta < 0), total + delta
    return [(day, *days[day]) for day in sorted(days, reverse=True)]


def number(text):
    """The one number in OCR text ("4,002" or "MMR 4002" -> 4002). None if there is no
    number or several (in-game K/D/A "5/3/10", clock "12:34")."""
    found = re.findall(r"\d+(?:[,. ]\d{3})*", text)
    digits = re.sub(r"\D", "", found[0]) if len(found) == 1 else ""
    return int(digits) if 0 < len(digits) <= 5 else None  # MMR never has 6 digits


def accept(log, value):
    """Log an auto-read only if it changed and it's a believable jump. The first MMR
    always comes from a Ctrl+Shift+E capture, so an auto-read never starts the log."""
    if value is None or not log:
        return False
    return value != log[-1]["mmr"] and abs(value - log[-1]["mmr"]) <= MAX_JUMP


def believable(log, value, manual):
    """Allow a manual first reading; after that, reject readings more than MAX_JUMP from the log."""
    if value is None:
        return False
    if not log:
        return manual
    return value == log[-1]["mmr"] or abs(value - log[-1]["mmr"]) <= MAX_JUMP


def same(a, b):
    """Two tiny greyscale thumbnails look alike (screen didn't change)."""
    return b is not None and max(abs(x - y) for x, y in zip(a, b)) <= 6


def looks_like(a, b):
    """Same picture, give or take an animated glow: the Dota logo spot across menu pages and
    hover differs by ~3-8 (mean per pixel), the same spot in a game by ~110."""
    return a.shape == b.shape and float(abs(a.astype("int16") - b.astype("int16")).mean()) < 30


# --- Windows bits (signatures declared; undeclared ctypes calls fail silently on 64-bit) ---

if os.name == "nt":
    U = ctypes.WinDLL("user32", use_last_error=True)
    U.RegisterHotKey.argtypes = (wintypes.HWND, ctypes.c_int, wintypes.UINT, wintypes.UINT)
    U.RegisterHotKey.restype = wintypes.BOOL
    U.UnregisterHotKey.argtypes = (wintypes.HWND, ctypes.c_int)
    U.SetWindowPos.argtypes = (wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int,
                               ctypes.c_int, ctypes.c_int, wintypes.UINT)
    U.SetWindowPos.restype = wintypes.BOOL
    U.GetForegroundWindow.restype = wintypes.HWND
    U.GetWindowTextW.argtypes = (wintypes.HWND, wintypes.LPWSTR, ctypes.c_int)
    U.SetWindowDisplayAffinity.argtypes = (wintypes.HWND, wintypes.DWORD)
    U.GetCursorPos.argtypes = (ctypes.POINTER(wintypes.POINT),)
    U.SetCursorPos.argtypes = (ctypes.c_int, ctypes.c_int)
    U.GetAsyncKeyState.argtypes = (ctypes.c_int,)
    U.GetAsyncKeyState.restype = ctypes.c_short
    U.mouse_event.argtypes = (wintypes.DWORD, wintypes.DWORD, wintypes.DWORD, wintypes.DWORD, ctypes.c_size_t)
    K = ctypes.WinDLL("kernel32", use_last_error=True)
    K.CreateMutexW.argtypes = (wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR)
    K.CreateMutexW.restype = wintypes.HANDLE
    try:
        DWM = ctypes.WinDLL("dwmapi")
        DWM.DwmSetWindowAttribute.argtypes = (wintypes.HWND, wintypes.DWORD, wintypes.LPCVOID, wintypes.DWORD)
    except OSError:
        DWM = None


def pin_topmost(hwnd):
    if os.name == "nt":  # HWND_TOPMOST, NOMOVE|NOSIZE|NOACTIVATE: stay on top without stealing focus
        U.SetWindowPos(hwnd, -1, 0, 0, 0, 0, 0x0002 | 0x0001 | 0x0010)


def dark_title_bar(hwnd):
    if os.name == "nt" and DWM:
        on = ctypes.c_int(1)
        DWM.DwmSetWindowAttribute(hwnd, 20, ctypes.byref(on), ctypes.sizeof(on))


def hide_from_capture(hwnd):
    if os.name == "nt":  # WDA_EXCLUDEFROMCAPTURE: our MMR reads see Dota, not the widget on top of it
        U.SetWindowDisplayAffinity(hwnd, 0x11)


def dota_in_front():
    if os.name != "nt":
        return False
    buf = ctypes.create_unicode_buffer(64)
    U.GetWindowTextW(U.GetForegroundWindow(), buf, 64)
    return buf.value == "Dota 2"


def spot(click):
    """The 48x48 box around a click."""
    return [click[0] - 24, click[1] - 24, 48, 48]


def replay(clicks, gap=CLICK_GAP):
    """Click each recorded spot in turn (menu navigation in Dota), then put the mouse back."""
    old = wintypes.POINT()
    U.GetCursorPos(ctypes.byref(old))
    for i, (x, y) in enumerate(clicks):
        if i:
            time.sleep(gap)
        U.SetCursorPos(x, y)
        time.sleep(0.02)
        U.mouse_event(0x0002, 0, 0, 0, 0)  # left down
        time.sleep(0.03)
        U.mouse_event(0x0004, 0, 0, 0, 0)  # left up
    U.SetCursorPos(old.x, old.y)


RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"


def starts_with_windows(on=None):
    """Read (on=None) or set the "start with Windows" entry for this exe."""
    import winreg
    if on is None:
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
                return winreg.QueryValueEx(key, "DotaRankTracker")[0] == f'"{sys.executable}"'
        except OSError:
            return False
    with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
        if on:
            winreg.SetValueEx(key, "DotaRankTracker", 0, winreg.REG_SZ, f'"{sys.executable}"')
        else:
            try:
                winreg.DeleteValue(key, "DotaRankTracker")
            except FileNotFoundError:
                pass
    return on


# --- Dota's game-state feed (Game State Integration) ---------------------------
# Dota posts JSON to a local address listed in a .cfg in its folder, once launched with
# -gamestateintegration. Real order (from a recorded match): HERO_SELECTION (no hero yet),
# STRATEGY_TIME (hero picked) ... GAME_IN_PROGRESS, win_team "radiant"/"dire" when the
# Ancient falls, POST_GAME. In the menus there's no "map" at all.

GSI_TEMPLATE = """"Dota Rank Tracker"
{{
	"uri"       "http://127.0.0.1:{port}/"
	"timeout"   "5.0"
	"buffer"    "0.5"
	"throttle"  "1.0"
	"heartbeat" "30.0"
	"auth"
	{{
		"token" "{token}"
	}}
	"data"
	{{
		"provider"  "1"
		"map"       "1"
		"player"    "1"
		"hero"      "1"
	}}
}}
"""
PICKS_DONE = {"DOTA_GAMERULES_STATE_STRATEGY_TIME", "DOTA_GAMERULES_STATE_TEAM_SHOWCASE",
              "DOTA_GAMERULES_STATE_WAIT_FOR_MAP_TO_LOAD", "DOTA_GAMERULES_STATE_PRE_GAME",
              "DOTA_GAMERULES_STATE_GAME_IN_PROGRESS"}


def ranked_lobby(value):
    """Ranked matchmaking is lobby 7. Missing lobby metadata remains unknown."""
    if type(value) is int or (isinstance(value, str) and value.isdecimal()):
        return int(value) == 7
    return None


def lookup_ranked(match):
    import urllib.request
    try:
        request = urllib.request.Request(f"https://api.opendota.com/api/matches/{match}",
                                         headers={"User-Agent": f"DotaRankTracker/{VERSION}"})
        with urllib.request.urlopen(request, timeout=6) as response:
            row = json.load(response)
        if isinstance(row, dict) and str(row.get("match_id")) == match:
            return ranked_lobby(row.get("lobby_type"))
    except (OSError, ValueError):
        pass
    return None


class GameWatcher:
    """Feed it every GSI message; it says ("started", hero) once picks are done and
    ("ended", hero) when the Ancient falls - once per match, only for games you play."""

    def __init__(self):
        self.matches = {}

    def feed(self, data):
        game, player = data.get("map") or {}, data.get("player") or {}
        match = str(game.get("matchid") or "")
        if not match or match == "0" or player.get("team_name") not in ("radiant", "dire"):
            return None  # menus, spectating, a demo
        if match not in self.matches:
            if len(self.matches) >= RECENT_MATCHES:
                del self.matches[next(iter(self.matches))]
            self.matches[match] = {"started": False, "ended": False, "hero": None}
        state = self.matches[match]
        state["hero"] = (data.get("hero") or {}).get("name") or state["hero"]
        if (game.get("win_team") or "none") != "none":
            if not state["ended"]:
                state["ended"] = True
                return "ended", state["hero"]
        elif game.get("game_state") in PICKS_DONE and not state["started"] and not state["ended"]:
            state["started"] = True
            return "started", state["hero"]
        return None


# internal names that don't just read as words
HERO_NAMES = {
    "antimage": "Anti-Mage", "abyssal_underlord": "Underlord", "centaur": "Centaur Warrunner",
    "doom_bringer": "Doom", "furion": "Nature's Prophet", "life_stealer": "Lifestealer", "magnataur": "Magnus",
    "necrolyte": "Necrophos", "nevermore": "Shadow Fiend", "obsidian_destroyer": "Outworld Destroyer",
    "queenofpain": "Queen of Pain", "rattletrap": "Clockwerk", "shredder": "Timbersaw",
    "skeleton_king": "Wraith King", "treant": "Treant Protector", "vengefulspirit": "Vengeful Spirit",
    "windrunner": "Windranger", "wisp": "Io", "zuus": "Zeus", "keeper_of_the_light": "Keeper of the Light",
}


def hero_name(internal):
    """npc_dota_hero_furion -> Nature's Prophet."""
    key = (internal or "").replace("npc_dota_hero_", "")
    return HERO_NAMES.get(key) or key.replace("_", " ").title()


class Portraits(QObject):
    """Hero portraits (the wide ones Dota's match history uses). Each is downloaded once into
    PORTRAIT_DIR; until it's there (or offline) you get None and the name is shown instead."""
    ready = Signal()

    def __init__(self):
        super().__init__()
        self.cache, self.asked = {}, set()

    def get(self, internal):
        key = (internal or "").replace("npc_dota_hero_", "")
        if not re.fullmatch(r"[a-z_]+", key):
            return None
        if key not in self.cache:
            path = PORTRAIT_DIR / f"{key}.png"
            if path.exists():
                self.cache[key] = QPixmap(str(path))
            elif key not in self.asked:
                self.asked.add(key)
                threading.Thread(target=self.fetch, args=(key, path), daemon=True).start()
                return None
            else:
                return None
        return self.cache[key]

    def fetch(self, key, path):
        import urllib.request
        try:
            req = urllib.request.Request(PORTRAIT_URL.format(key), headers={"User-Agent": "DotaRankTracker"})
            with urllib.request.urlopen(req, timeout=15) as r:
                png = r.read(2_000_000)
            if png[:8] == b"\x89PNG\r\n\x1a\n":  # only ever keep a real PNG
                PORTRAIT_DIR.mkdir(parents=True, exist_ok=True)
                path.write_bytes(png)
                self.ready.emit()
        except OSError:  # offline etc.: the name stays, try again next start
            pass


def parse_vdf(text):
    """Valve's KeyValues text ("key" "value" / "key" { ... }) as nested dicts, keys lower-cased."""
    tokens = re.findall(r'"((?:[^"\\]|\\.)*)"|([{}])', re.sub(r"//[^\n]*", "", text))
    root, stack, key = {}, [], None
    node = root
    for quoted, brace in tokens:
        if brace == "{":
            child = {}
            if key is not None:
                node[key.lower()] = child
            stack.append(node)
            node, key = child, None
        elif brace == "}":
            node = stack.pop() if stack else root
            key = None
        elif key is None:
            key = quoted
        else:
            node[key.lower()] = quoted
            key = None
    return root


def steam_dir():
    import winreg
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam") as key:
        return Path(winreg.QueryValueEx(key, "SteamPath")[0])


def dota_cfg_dir():
    """Dota's cfg folder in whichever Steam library has it, or None."""
    try:
        steam = steam_dir()
    except OSError:
        return None
    libs = [steam]
    vdf = steam / "steamapps" / "libraryfolders.vdf"
    if vdf.exists():
        libs += [Path(v["path"]) for v in parse_vdf(vdf.read_text("utf-8", "ignore")).get("libraryfolders", {}).values()
                 if isinstance(v, dict) and "path" in v]
    for lib in libs:
        cfg = lib / "steamapps" / "common" / "dota 2 beta" / "game" / "dota" / "cfg"
        if cfg.is_dir():
            return cfg
    return None


def launch_option_set():
    """Is -gamestateintegration in Dota's Steam launch options? None if we can't tell."""
    try:
        steam = steam_dir()
    except OSError:
        return None
    found = []
    for f in (steam / "userdata").glob("*/config/localconfig.vdf"):
        node = parse_vdf(f.read_text("utf-8", "ignore")).get("userlocalconfigstore", {})
        for part in ("software", "valve", "steam", "apps", "570"):
            node = node.get(part, {}) if isinstance(node, dict) else {}
        if isinstance(node, dict) and node:
            found.append("-gamestateintegration" in str(node.get("launchoptions", "")).split())
    return any(found) if found else None


def setup_gsi(token):
    """Make sure Dota's cfg folder has our file with this token. Returns a problem to tell
    the user about, or None."""
    cfg = dota_cfg_dir()
    if cfg is None:
        return "Couldn't find Dota 2 in your Steam folders, so games can't be seen ending."
    target = cfg / "gamestate_integration" / GSI_CFG
    text = GSI_TEMPLATE.format(port=GSI_PORT, token=token)
    try:
        if not target.exists() or target.read_text("utf-8", "ignore") != text:
            target.parent.mkdir(exist_ok=True)
            target.write_text(text, "utf-8")
    except OSError:
        return f"Windows blocked writing {target}."
    if launch_option_set() is False:
        return ("To capture after each game, add  -gamestateintegration  to Dota's launch options "
                "(Steam → Dota 2 → Properties), then restart Dota.")
    return None


def obs_page(log, now_ms):
    matches = games(log)
    last = matches[-1] if matches else None
    hero = next((e.get("hero") for e in reversed(log) if last and e["t"] == last[0]), None)
    name = html.escape(hero_name(hero)) if hero else ("Unknown hero" if last else "No games yet")
    rating = log[-1]["mmr"] if log else "—"
    def change(n):
        color = "win" if n > 0 else "loss" if n < 0 else ""
        return f'<b class="{color}">{n:+d}</b>'
    rows = []
    for label, since in (("Today", period_start(0, now_ms)), ("All time", 0)):
        wins, losses, delta = summary(log, since)
        rows.append(f'<div class="score">{label}<b class="win">{wins} W</b>'
                    f'<b class="loss">{losses} L</b>{change(delta)}</div>')
    recent = "".join(f'<b class="tile {"win" if d > 0 else "loss"}">{"W" if d > 0 else "L"}</b>'
                     for _, _, d in reversed(matches[-5:]))
    return ("""<!doctype html><meta charset="utf-8"><meta http-equiv="refresh" content="5">
<title>Dota Rank Tracker</title><style>
*{box-sizing:border-box}body{margin:0;color:#e8ebee;font:15px "Segoe UI",sans-serif}
main{width:350px;max-width:100vw;background:#101319;border:1px solid #39414b;border-radius:12px;
padding:12px;display:grid;grid-template-columns:74px 1fr;gap:12px;align-items:center}
aside{text-align:center;border-right:1px solid #37404a;font-weight:bold;font-size:20px}
small{display:block;color:#aab0bb;font-size:12px}.score{display:grid;grid-template-columns:1fr auto auto auto;gap:8px}
.win{color:#75d996}.loss{color:#fa8887}.tile{display:inline-block;padding:2px 6px;border:1px solid;border-radius:4px;
margin:5px 4px 5px 0}</style>""" + f'<main><aside>{rating}<small>MMR</small></aside><section>'
            + "".join(rows) + f'<div>{recent}</div>{name} {change(last[2]) + " MMR" if last else ""}</section></main>')


class GameFeed(QObject):
    """Listens for Dota's messages on 127.0.0.1 and hands them to the UI thread."""
    message = Signal(object)

    def start(self, token):
        feed = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                if self.path != "/obs" or self.headers.get("Host") not in (f"127.0.0.1:{GSI_PORT}", f"localhost:{GSI_PORT}"):
                    self.send_error(404)
                    return
                page = obs_page(feed.obs_log, int(time.time() * 1000)).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Cache-Control", "no-store")
                self.send_header("Content-Length", str(len(page)))
                self.end_headers()
                self.wfile.write(page)

            def do_POST(self):
                try:
                    data = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))))
                except ValueError:
                    data = None
                ok = isinstance(data, dict) and (data.get("auth") or {}).get("token") == token
                self.send_response(200 if ok else 403)  # 403: not from our Dota config
                self.end_headers()
                if ok:
                    feed.message.emit(data)

            def log_message(self, *args):
                pass

        server = ThreadingHTTPServer(("127.0.0.1", GSI_PORT), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()


def single_instance():
    if os.name != "nt":
        return True
    K.CreateMutexW(None, False, "Local\\DotaRankTracker")
    return ctypes.get_last_error() != 183  # ERROR_ALREADY_EXISTS


# --- reading your MMR off Dota's screen -------------------------------------

def grab(qt, area):
    """Screenshot of a global screen box [x, y, w, h] as a QImage."""
    x, y, w, h = area
    s = qt.screenAt(QPoint(x + w // 2, y + h // 2)) or qt.primaryScreen()
    g = s.geometry()
    return s.grabWindow(0, x - g.x(), y - g.y(), w, h).toImage()


def thumb(img):
    return bytes(img.scaled(24, 12, Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
                 .convertToFormat(QImage.Format_Grayscale8).constBits())


# PaddleOCR's tiny text recognizer (Apache-2.0, via RapidOCR's ONNX export) run with onnxruntime.
# It read 1000/1000 MMRs drawn in Dota's own font and the real Profile box, ~2 ms each.
# We find the text lines ourselves instead of shipping a detector + OpenCV (~70 MB).
MODEL = HERE / "models" / "PP-OCRv6_rec_tiny.onnx"
_ocr, _ocr_lock = None, threading.Lock()


def ocr_engine():
    """(onnxruntime session, character list), loaded once."""
    global _ocr
    with _ocr_lock:
        if _ocr is None:
            if not MODEL.is_file():
                raise FileNotFoundError(f"OCR model not found: {MODEL}")
            import onnxruntime  # slow import (~1 s), so it's warmed up at start
            from onnxruntime.capi import onnxruntime_pybind11_state as ort
            try:
                sess = onnxruntime.InferenceSession(str(MODEL), providers=["CPUExecutionProvider"])
            except (ort.Fail, ort.InvalidArgument, ort.InvalidGraph, ort.InvalidProtobuf, ort.NoSuchFile,
                    ort.NotFound, ort.NotImplemented, ort.RuntimeException, ort.EPFail) as exc:
                raise RuntimeError(f"Couldn't load OCR model: {exc}") from exc
            _ocr = sess, ["blank"] + sess.get_modelmeta().custom_metadata_map["character"].split("\n") + [" "]
        return _ocr


def pixels(img):
    import numpy as np
    img = img.convertToFormat(QImage.Format_RGB888)
    a = np.frombuffer(bytes(img.constBits()), np.uint8).reshape(img.height(), img.bytesPerLine())
    return a[:, :img.width() * 3].reshape(img.height(), img.width(), 3)


def text_lines(a):
    """Boxes (top, bottom, left, right) around each line of light text on Dota's dark UI."""
    g = a.mean(axis=2)
    ink = g > (g.min() + g.max()) / 2
    rows, out, y = ink.any(axis=1), [], 0
    while y < len(rows):
        if rows[y]:
            top = y
            while y < len(rows) and rows[y]:
                y += 1
            if y - top >= 4:  # thinner is a line or a speck, not text
                cols = ink[top:y].any(axis=0).nonzero()[0]
                out.append((top, y, cols[0], cols[-1] + 1))
        y += 1
    return out


def recognize(img, box):
    top, bottom, left, right = box
    pad = max(2, (bottom - top) // 4)
    x, y = max(0, left - pad), max(0, top - pad)
    line = img.copy(x, y, min(img.width(), right + pad) - x, min(img.height(), bottom + pad) - y)
    a = pixels(line.scaledToHeight(48, Qt.SmoothTransformation))[:, :, ::-1] / 127.5 - 1  # BGR in -1..1
    sess, chars = ocr_engine()
    from onnxruntime.capi import onnxruntime_pybind11_state as ort
    try:
        output = sess.run(None, {"x": a.transpose(2, 0, 1)[None].astype("float32")})
    except (ort.Fail, ort.InvalidArgument, ort.RuntimeException, ort.EPFail, ort.EngineError,
            ort.DeviceReset, ort.NotImplemented) as exc:
        raise RuntimeError(f"OCR recognition failed: {exc}") from exc
    idx = output[0][0].argmax(axis=1)
    return "".join(chars[i] for k, i in enumerate(idx) if i and (k == 0 or i != idx[k - 1]))  # CTC decode


def read_number(img):
    """The MMR in a screenshot, or None if no number is found; processing errors propagate."""
    return number(" ".join(recognize(img, b) for b in text_lines(pixels(img))))


def cut_out(img):
    """The medal without Dota's near-black panel behind it: dark pixels fade to see-through."""
    import numpy as np
    a = pixels(img)
    alpha = np.clip((a.max(axis=2).astype(np.int16) - 22) * 6, 0, 255).astype(np.uint8)
    rgba = np.ascontiguousarray(np.dstack([a, alpha]))
    h, w = alpha.shape
    return QImage(rgba.data, w, h, w * 4, QImage.Format_RGBA8888).copy()


class Reader(QObject):
    done = Signal(object, object, str)  # MMR or None, medal snapshot taken with it, "auto" / "manual"
    error = Signal(str, str)  # diagnostic, "auto" / "manual" / "startup"

    def warm_up(self):
        def work():
            try:
                ocr_engine()
            except (ImportError, OSError, ValueError, RuntimeError, KeyError) as exc:
                self.error.emit(f"{type(exc).__name__}: {exc}", "startup")
        threading.Thread(target=work, daemon=True).start()

    def run(self, mmr_img, medal_img, mode):
        def work():
            try:
                value = read_number(mmr_img)
            except (ImportError, OSError, ValueError, RuntimeError, KeyError) as exc:
                self.error.emit(f"{type(exc).__name__}: {exc}", mode)
            else:
                self.done.emit(value, medal_img, mode)
        threading.Thread(target=work, daemon=True).start()


class AreaPicker(QWidget):
    """A frozen screenshot of the screen under the mouse; drag a box around your MMR or medal."""

    def __init__(self, qt, on_pick, hint, shot=None):
        super().__init__(None, Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool)
        screen = qt.screenAt(QCursor.pos()) or qt.primaryScreen()
        self.shot = shot or screen.grabWindow(0)
        self.on_pick, self.hint, self.start, self.box = on_pick, hint, None, QRect()
        self.setGeometry(screen.geometry())
        self.setCursor(Qt.CrossCursor)

    def paintEvent(self, _):
        p = QPainter(self)
        p.drawPixmap(self.rect(), self.shot)
        dim, hole = QPainterPath(), QPainterPath()
        dim.addRect(QRectF(self.rect()))
        hole.addRect(QRectF(self.box))
        p.fillPath(dim.subtracted(hole), QColor(0, 0, 0, 150))
        p.setPen(QPen(GOLD, 2))
        p.drawRect(self.box)
        p.setFont(QFont("Segoe UI", 12, QFont.DemiBold))
        hint = self.hint
        r = p.fontMetrics().boundingRect(self.rect(), Qt.AlignHCenter, hint).adjusted(-18, -10, 18, 10)
        r.moveTop(40)
        p.setRenderHint(QPainter.Antialiasing)
        p.setBrush(QColor("#171b22"))
        p.setPen(QPen(LINE, 1))
        p.drawRoundedRect(r, 10, 10)
        p.setPen(TEXT)
        p.drawText(r, Qt.AlignCenter, hint)

    def mousePressEvent(self, e):
        self.start = e.position().toPoint()

    def mouseMoveEvent(self, e):
        if self.start:
            self.box = QRect(self.start, e.position().toPoint()).normalized()
            self.update()

    def mouseReleaseEvent(self, _):
        if self.box.width() >= 8 and self.box.height() >= 6:
            self.close()
            g = self.geometry()
            self.on_pick([self.box.x() + g.x(), self.box.y() + g.y(), self.box.width(), self.box.height()])

    def keyPressEvent(self, e):
        if e.key() == Qt.Key_Escape:
            self.close()
            self.on_pick(None)


# --- the small widget ------------------------------------------------------

class Overlay(QWidget):
    W, H = 270, 90
    TILES_X, TILES_Y = 84, 40
    TILE_COUNT, TILE_SIZE, TILE_GAP = 5, 24, 5

    def __init__(self, app):
        super().__init__(None, Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint
                         | Qt.WindowDoesNotAcceptFocus | Qt.NoDropShadowWindowHint)
        self.app = app
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setFixedSize(self.W, self.H)
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip("Click: history · Drag: move · Ctrl+Shift+E: capture · Ctrl+Shift+D: History + capture · Ctrl+Shift+R: hide")
        self.note = None  # (text, colour) under the MMR for a moment after a capture
        self._press = None
        self.auto_button = QPushButton("Auto", parent=self, objectName="autoCapture", checkable=True,
                                       focusPolicy=Qt.NoFocus, cursor=Qt.PointingHandCursor)
        tiles_right = self.TILES_X + self.TILE_COUNT * (self.TILE_SIZE + self.TILE_GAP) - self.TILE_GAP
        self.auto_button.setGeometry(tiles_right + 8, self.TILES_Y, 28, self.TILE_SIZE)
        self.auto_button.setAccessibleName("After-match auto capture")
        self.auto_button.setToolTip("Automatically open Dota's History and capture MMR after a match. "
                                    "Manual capture shortcuts still work when off.")
        self.update_auto()
        self.auto_button.clicked.connect(app.set_auto)

    def update_auto(self):
        on = self.app.settings.get("auto_after_game", True)
        self.auto_button.setChecked(on)

    # click opens history, drag moves
    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton:
            self._press = (e.globalPosition().toPoint(), self.pos(), False)
        elif e.button() == Qt.RightButton:
            self.app.menu.popup(e.globalPosition().toPoint())

    def mouseMoveEvent(self, e):
        if not self._press:
            return
        start, origin, dragging = self._press
        delta = e.globalPosition().toPoint() - start
        if dragging or delta.manhattanLength() > 4:
            self._press = (start, origin, True)
            self.move(origin + delta)

    def mouseReleaseEvent(self, e):
        if self._press and e.button() == Qt.LeftButton:
            if self._press[2]:
                self.app.settings["pos"] = [self.x(), self.y()]
                save_settings(self.app.settings)
            else:
                self.app.open_history()
        self._press = None

    def nativeEvent(self, event_type, message):
        if os.name == "nt" and event_type == b"windows_generic_MSG":
            msg = wintypes.MSG.from_address(int(message))
            if msg.message == 0x0312 and msg.wParam in HOTKEYS:  # WM_HOTKEY
                # run after this native handler returns, not nested inside it
                QTimer.singleShot(0, {1: self.app.toggle_overlay, 2: self.app.capture_mmr,
                                      3: self.app.history_shortcut}[int(msg.wParam)])
                return True, 0
        return super().nativeEvent(event_type, message)

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(QPen(LINE, 1))
        p.setBrush(BG)
        p.drawRoundedRect(QRectF(0.5, 0.5, self.W - 1, self.H - 1), 12, 12)

        # left: medal, and your MMR under it so a bad capture is easy to spot (fix it in the history)
        log = self.app.mmr_log()
        medal = self.app.medal
        if medal:
            m = medal.scaled(64, 64, Qt.KeepAspectRatio, Qt.SmoothTransformation)
            p.drawPixmap(8 + (64 - m.width()) // 2, 4 + (64 - m.height()) // 2, m)
        else:
            p.setPen(Qt.NoPen)
            p.setBrush(QColor("#1d222b"))
            p.drawEllipse(QRectF(14, 10, 52, 52))
        text, color = self.note or ((f"{log[-1]['mmr']:,}", TEXT) if log else (hotkeys(self.app.settings)["capture"]["label"], DIM))
        if self.note and self.note[1] == GOLD:  # just captured: the number itself, in gold
            text = f"{log[-1]['mmr']:,}" if log else text
        p.setFont(self._font(10 if log and text[0].isdigit() else 8, QFont.Bold))
        p.setPen(color)
        p.drawText(QRectF(0, 66, 80, 18), Qt.AlignCenter, text)

        # right, top: session (or today) W-L and MMR total
        x, right = self.TILES_X, self.W - 12
        start = self.app.session_start()
        w, l, total = summary(log, start or period_start(0, int(time.time() * 1000)))
        parts = [(f"{'session' if start else 'today'} {w}–{l}", DIM)]
        if w + l:
            parts.append((f" {total:+d}", WIN if total >= 0 else LOSS))
        tx = x
        for text, color in parts:
            p.setFont(self._font(10, QFont.DemiBold if color != DIM else QFont.Normal))
            p.setPen(color)
            p.drawText(QRectF(tx, 12, right - tx, 20), Qt.AlignLeft | Qt.AlignVCenter, text)
            tx += QFontMetrics(p.font()).horizontalAdvance(text)

        # right: last 5 games, newest on the left
        last = games(log)[::-1][:self.TILE_COUNT]
        size, gap, y = self.TILE_SIZE, self.TILE_GAP, self.TILES_Y
        for i in range(self.TILE_COUNT):
            r = QRectF(x + i * (size + gap), y, size, size)
            if i < len(last):
                d = last[i][2]
                c = WIN if d > 0 else LOSS
                p.setPen(Qt.NoPen)
                p.setBrush(QColor(c.red(), c.green(), c.blue(), 50))
                p.drawRoundedRect(r, 5, 5)
                p.setPen(QPen(c, 1.2))
                p.setBrush(Qt.NoBrush)
                p.drawRoundedRect(r.adjusted(0.5, 0.5, -0.5, -0.5), 5, 5)
                p.setFont(self._font(9, QFont.Bold))
                p.drawText(r, Qt.AlignCenter, "W" if d > 0 else "L")
                p.setFont(self._font(8, QFont.DemiBold))
                p.drawText(QRectF(r.x() - 6, r.bottom() + 1, r.width() + 12, 13), Qt.AlignCenter, f"{d:+d}")
            else:  # not played yet
                p.setPen(QPen(QColor("#4a5260"), 1, Qt.DashLine))
                p.setBrush(QColor(255, 255, 255, 8))
                p.drawRoundedRect(r.adjusted(0.5, 0.5, -0.5, -0.5), 5, 5)

    def flash(self, text, color):
        self.note = (text, color)
        self.update()
        QTimer.singleShot(3000, lambda: (setattr(self, "note", None), self.update()))

    @staticmethod
    def _font(pt, weight=QFont.Normal):
        f = QFont("Segoe UI", pt)
        f.setWeight(weight)
        return f


# --- the history window ------------------------------------------------------

class MmrGraph(QWidget):
    """Your MMR across the chosen period: a line, a green/red dot per win/loss, the high and low marked."""

    def __init__(self):
        super().__init__()
        self.setFixedHeight(120)
        self.points = []  # [(mmr, +/- or None for the starting point)], oldest first

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(QPen(LINE, 1))
        p.setBrush(QColor("#151a21"))
        p.drawRoundedRect(QRectF(0.5, 0.5, self.width() - 1, self.height() - 1), 10, 10)
        p.setFont(Overlay._font(8))
        if len(self.points) < 2:
            p.setPen(DIM)
            p.drawText(self.rect(), Qt.AlignCenter, "The graph shows up after a couple of games")
            return
        mmrs = [m for m, _ in self.points]
        lo, hi = min(mmrs), max(mmrs)
        pad = max(10, (hi - lo) * 0.12)
        lo, hi = lo - pad, hi + pad
        left, right, top, bottom = 46, self.width() - 14, 12, self.height() - 12
        xy = [QPoint(int(left + (right - left) * i / (len(mmrs) - 1)),
                     int(bottom - (bottom - top) * (m - lo) / (hi - lo))) for i, m in enumerate(mmrs)]
        for value in (max(mmrs), min(mmrs)):  # the high and low, as faint guide lines
            y = int(bottom - (bottom - top) * (value - lo) / (hi - lo))
            p.setPen(QPen(QColor(255, 255, 255, 18), 1, Qt.DashLine))
            p.drawLine(left, y, right, y)
            p.setPen(DIM)
            p.drawText(QRect(4, y - 8, left - 10, 16), Qt.AlignRight | Qt.AlignVCenter, f"{value:,}")
        p.setPen(QPen(QColor("#8b93a1"), 1.6))
        for a, b in zip(xy, xy[1:]):
            p.drawLine(a, b)
        r = 3 if len(xy) > 60 else 4
        for pt, (_, d) in zip(xy, self.points):
            p.setPen(Qt.NoPen)
            p.setBrush(DIM if d is None else WIN if d > 0 else LOSS)
            p.drawEllipse(pt, r, r)


class History(QWidget):
    """Every MMR you captured. Click a number to fix it, ⚑ to start the session at
    that game, × to delete it."""

    def __init__(self, app):
        super().__init__()
        self.app = app
        self.setObjectName("history")
        self.setWindowTitle(APP_TITLE)
        self.setWindowIcon(app_icon())
        self.resize(540, 760)
        self.big, self.session, self.hint = QLabel(), QLabel(), QLabel(
            "Click an MMR to fix a misread · ⚑ starts the session at that game · × deletes")
        self.big.setObjectName("big")
        self.hint.setObjectName("dim")
        self.hint.setWordWrap(True)
        self.session.setWordWrap(True)
        self.button = QPushButton(clicked=app.toggle_session)
        self.table = QTableWidget(0, 6)  # When, Hero, MMR, +/-, flag, delete
        self.table.setStyle(QStyleFactory.create("Fusion"))  # whole-row tint, not Windows 11's per-cell boxes
        self.table.setHorizontalHeaderLabels(["When", "Hero", "MMR", "+/-", "", ""])
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setDefaultSectionSize(38)
        self.table.setIconSize(QSize(56, 32))
        for c in (0, 1):
            self.table.horizontalHeaderItem(c).setTextAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        self.table.setShowGrid(False)
        self.table.setSelectionMode(QAbstractItemView.NoSelection)
        self.table.setEditTriggers(QAbstractItemView.CurrentChanged | QAbstractItemView.DoubleClicked)
        h = self.table.horizontalHeader()
        h.setSectionResizeMode(0, QHeaderView.Stretch)
        for c, wdt in ((1, 72), (2, 70), (3, 60), (4, 36), (5, 36)):
            h.setSectionResizeMode(c, QHeaderView.Fixed)
            self.table.setColumnWidth(c, wdt)
        self.table.itemChanged.connect(self.edited)
        self.table.cellClicked.connect(self.clicked)

        self.daily_table = QTableWidget(0, 5)
        self.daily_table.setHorizontalHeaderLabels(["Day", "Wins", "Losses", "Win %", "MMR +/-"])
        self.daily_table.verticalHeader().hide()
        self.daily_table.verticalHeader().setDefaultSectionSize(38)
        self.daily_table.setShowGrid(False)
        self.daily_table.setSelectionMode(QAbstractItemView.NoSelection)
        self.daily_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.daily_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        for c, width in ((1, 55), (2, 55), (3, 60), (4, 80)):
            self.daily_table.horizontalHeader().setSectionResizeMode(c, QHeaderView.Fixed)
            self.daily_table.setColumnWidth(c, width)
        self.daily_hint = QLabel("Days run from 6 am to 6 am. A 3 am game belongs to the previous day.",
                                 objectName="dim", wordWrap=True)
        daily = QWidget()
        daily_layout = QVBoxLayout(daily)
        daily_layout.setContentsMargins(0, 8, 0, 0)
        daily_layout.addWidget(self.daily_hint)
        daily_layout.addWidget(self.daily_table)
        self.tabs = QTabWidget()
        self.tabs.addTab(self.table, "Matches")
        self.tabs.addTab(daily, "By day")

        # pick a period; the card and the table show just that period
        self.picker = QFrame(objectName="segbar")
        seg = QHBoxLayout(self.picker)
        seg.setContentsMargins(3, 3, 3, 3)
        seg.setSpacing(2)
        self.periods = QButtonGroup(self)
        for name, days in PERIODS:
            b = QPushButton(name, objectName="seg", checkable=True, cursor=Qt.PointingHandCursor)
            b.setProperty("days", days)
            self.periods.addButton(b)
            seg.addWidget(b)
        self.periods.buttonClicked.connect(self.pick_period)
        self.card = QLabel(alignment=Qt.AlignCenter, objectName="card")
        self.graph = MmrGraph()

        self.medal = QLabel()
        top = QHBoxLayout()
        top.addWidget(self.medal)
        top.addWidget(self.big)
        top.addStretch()
        top.addWidget(self.button, 0, Qt.AlignVCenter)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(18, 16, 18, 18)
        lay.addLayout(top)
        lay.addWidget(self.picker)
        lay.addWidget(self.card)
        lay.addWidget(self.graph)
        lay.addWidget(self.session)
        lay.addWidget(self.hint)
        lay.addWidget(self.tabs)

    def refresh(self):
        log, start = self.app.mmr_log(), self.app.session_start()
        self.big.setText(f"{log[-1]['mmr']:,} MMR" if log else "No MMR yet")
        medal = self.app.medal
        self.medal.setVisible(bool(medal))
        if medal:
            self.medal.setPixmap(medal.scaled(72, 72, Qt.KeepAspectRatio, Qt.SmoothTransformation))
        if start:
            w, l, total = summary(log, start)
            self.session.setText(f"Session: {w}–{l}, <span style='color:{(WIN if total >= 0 else LOSS).name()}'>"
                                 f"{total:+d} MMR</span> · since {when(start)}")
        else:
            self.session.setText("<span style='color:#8b93a1'>No session running. Press ⚑ on a game to start "
                                 "one there, or Start session to start from now.</span>")
        self.button.setText("End session" if start else "Start session")
        now = int(time.time() * 1000)
        days = self.app.settings.get("period")
        for b in self.periods.buttons():
            b.setChecked(b.property("days") == days)
        since = period_start(days, now)
        look, big, small = period_box(log, days, now)
        self.card.setStyleSheet(TILE_LOOK[look])  # like the widget's W/L boxes: tinted up or down
        color = {"up": WIN, "down": LOSS, "flat": TEXT, "empty": DIM}[look].name()
        start_text = f"since {when(max(since, log[0]["t"]) if log else since)}" if days is not None else (
            f"since your first capture, {when(log[0]['t'])}" if log else "")
        self.card.setText(f"<div style='color:{color}; font-size:22pt; font-weight:700'>{big}</div>"
                          f"<div style='color:#e6e8eb; font-size:9pt'>{small}</div>"
                          f"<div style='color:#8b93a1; font-size:8pt'>{start_text}</div>")

        t = self.table
        t.blockSignals(True)
        shown = [i for i in range(len(log)) if log[i]["t"] >= since][::-1]  # newest first
        first = shown[-1] if shown else len(log)  # graph from the MMR just before the period
        self.graph.points = [(e["mmr"], None) for e in log[max(0, first - 1):first]] + [
            (log[i]["mmr"], log[i]["mmr"] - log[i - 1]["mmr"] if i else None) for i in reversed(shown)]
        self.graph.points = [pt for k, pt in enumerate(self.graph.points)  # repeats of the same MMR aren't games
                             if k == 0 or pt[1] != 0]
        self.graph.update()
        t.setRowCount(len(shown))
        for row, i in enumerate(shown):
            e = log[i]
            d = e["mmr"] - log[i - 1]["mmr"] if i else None
            in_session = start is not None and e["t"] >= start and d
            portrait = self.app.portraits.get(e.get("hero"))
            cells = [(when(e["t"]), DIM), ("" if portrait or not e.get("hero") else hero_name(e["hero"]), TEXT),
                     (str(e["mmr"]), TEXT),
                     (f"{d:+d}" if d else "–", WIN if d and d > 0 else LOSS if d else DIM),
                     ("⚑", GOLD if e["t"] == start else DIM), ("×", DIM)]
            for c, (text, color) in enumerate(cells):
                item = QTableWidgetItem(text)
                item.setForeground(color)
                item.setData(Qt.UserRole, e["t"])
                item.setTextAlignment(Qt.AlignCenter if c > 1 else Qt.AlignLeft | Qt.AlignVCenter)
                if c != 2:
                    item.setFlags(Qt.ItemIsEnabled)
                if in_session:
                    item.setBackground(QColor(217, 164, 65, 22))
                if c == 1 and e.get("hero"):
                    item.setToolTip(hero_name(e["hero"]))
                    if portrait:
                        item.setData(Qt.DecorationRole, portrait.scaled(56, 32, Qt.KeepAspectRatio,
                                                                       Qt.SmoothTransformation))
                if c == 4:
                    item.setToolTip("Start the session at this game" if d else "")
                    if not d:
                        item.setText("")
                if c == 5:
                    item.setToolTip("Delete this entry")
                t.setItem(row, c, item)
        t.blockSignals(False)

        rows = daily_results(log, since)
        self.daily_table.setRowCount(len(rows))
        for row, (day, wins, losses, total) in enumerate(rows):
            cells = [(time.strftime("%a %d %b %Y", time.localtime(day / 1000)), TEXT),
                     (str(wins), WIN), (str(losses), LOSS),
                     (f"{round(100 * wins / (wins + losses))}%", TEXT),
                     (f"{total:+d}", WIN if total > 0 else LOSS if total < 0 else DIM)]
            for col, (text, color) in enumerate(cells):
                item = QTableWidgetItem(text)
                item.setForeground(color)
                item.setTextAlignment(Qt.AlignLeft | Qt.AlignVCenter if col == 0 else Qt.AlignCenter)
                item.setToolTip("From 6 am on this date until 6 am the following morning")
                self.daily_table.setItem(row, col, item)
        self.daily_hint.setText("Days run from 6 am to 6 am. A 3 am game belongs to the previous day."
                                if rows else "No games in this period. Days run from 6 am to 6 am.")

    def pick_period(self, button):
        self.app.settings["period"] = button.property("days")
        save_settings(self.app.settings)
        self.refresh()

    def edited(self, item):
        v = item.text().strip().replace(",", "")
        log = self.app.mmr_log()
        if item.column() == 2 and v.isdigit() and int(v) < 20000:
            self.app.set_log([dict(e, mmr=int(v)) if e["t"] == item.data(Qt.UserRole) else e for e in log])
        else:
            QTimer.singleShot(0, self.refresh)  # not a number: put the old one back

    def clicked(self, row, col):
        item = self.table.item(row, col)
        t = item and item.data(Qt.UserRole)
        if col == 4 and item.text():
            self.app.set_session(t)
        elif col == 5:
            self.app.set_log([e for e in self.app.mmr_log() if e["t"] != t])


class HotkeyDialog(QDialog):
    """Record one global keyboard shortcut per action."""

    def __init__(self, app):
        super().__init__(None, Qt.WindowStaysOnTopHint)
        self.app = app
        self.setObjectName("history")  # same dark look as the history window
        self.setWindowTitle("Hotkeys")
        self.setWindowIcon(app_icon())
        keys = hotkeys(app.settings)
        grid, self.edits = QGridLayout(), {}
        for row, (name, label, _) in enumerate(HOTKEYS.values()):
            edit = ShortcutField(keys[name])
            grid.addWidget(QLabel(label), row, 0)
            grid.addWidget(edit, row, 1)
            self.edits[name] = edit
        self.error = QLabel(objectName="dim", wordWrap=True)
        save = QPushButton("Save", clicked=self.save)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(18, 16, 18, 16)
        lay.addLayout(grid)
        lay.addWidget(self.error)
        lay.addWidget(save, 0, Qt.AlignRight)
        dark_title_bar(int(self.winId()))

    def save(self):
        keys = {name: e.binding for name, e in self.edits.items()}
        problem = hotkey_problem(keys)
        taken = [] if problem else self.app.register_hotkeys(keys)
        if problem or taken:
            if taken and os.name == "nt":
                for hid in HOTKEYS:
                    U.UnregisterHotKey(int(self.app.overlay.winId()), hid)
            self.error.setText(f"<span style='color:#e0533f'>{problem or ', '.join(taken) + ' is unavailable. Try another shortcut.'}</span>")
            return
        self.app.settings["keys"] = keys
        save_settings(self.app.settings)
        self.app.update_menu()
        self.accept()


def when(ms):
    return time.strftime("%a %d %b, %H:%M", time.localtime(ms / 1000))


# --- app glue --------------------------------------------------------------

class App:
    def __init__(self, qt):
        self.qt = qt
        self.settings = load_settings()
        self.medal = QPixmap(str(MEDAL)) if MEDAL.exists() else None
        self.overlay = Overlay(self)
        self.history = None
        self.asking = False
        self.reader = Reader()
        self.reader.done.connect(self.on_read)
        self.reader.error.connect(self.on_ocr_error)
        self.ocr_problem = None
        self.reading = False  # an auto-read is running
        self.read_retry_at = 0
        self.recording = None  # clicks while recording the way to History
        self.seen = self.read_seen = None  # thumbnails: last look at the MMR box, and last one OCR'd
        self.watcher, self.last_game, self.auto_hidden = GameWatcher(), None, False
        self.portraits = Portraits()
        self.portraits.ready.connect(lambda: self.history and self.history.refresh())
        self.current_match = None
        self.match_ranked = None
        self.rank_check = None
        self.rank_result = None
        self.passive_capture = False
        self.after_timer = QTimer(timeout=self.try_after_game)

        self.menu = rounded_menu()
        self.menu.addAction(APP_TITLE).setEnabled(False)
        self.menu.addSeparator()
        self.toggle_act = QAction("Hide widget", self.menu, triggered=self.toggle_overlay)
        self.capture_act = QAction("Capture MMR", self.menu, triggered=self.capture_mmr)
        self.go_act = QAction("Go to History + capture", self.menu, triggered=self.history_shortcut)
        self.session_act = QAction("Start session", self.menu, triggered=self.toggle_session)
        self.menu.addAction(self.toggle_act)
        self.menu.addAction(self.capture_act)
        self.menu.addAction(self.go_act)
        self.menu.addAction(self.session_act)
        self.menu.addAction(QAction("History", self.menu, triggered=self.open_history))
        self.menu.addAction(QAction("Set MMR + medal screen areas…", self.menu, triggered=self.pick_area))
        self.menu.addAction(QAction("Re-record the way to History…", self.menu, triggered=self.start_recording))
        self.menu.addAction(QAction("Hotkeys…", self.menu, triggered=self.edit_hotkeys))
        self.auto_act = QAction("After each game: go to History + capture", self.menu, checkable=True,
                                triggered=self.set_auto)
        self.menu.addAction(self.auto_act)
        self.ranked_act = QAction("Only capture ranked matches automatically", self.menu,
                                  checkable=True, triggered=self.set_ranked)
        self.ranked_act.setChecked(self.settings.get("ranked_only", True))
        self.menu.addAction(self.ranked_act)
        self.menu.addAction("Copy OBS widget URL", lambda: self.qt.clipboard().setText(f"http://127.0.0.1:{GSI_PORT}/obs"))
        self.autostart_act = QAction("Start with Windows", self.menu, checkable=True,
                                     triggered=lambda on: starts_with_windows(on))
        if getattr(sys, "frozen", False):  # only the exe can start itself
            self.menu.addAction(self.autostart_act)
        self.menu.addSeparator()
        if getattr(sys, "frozen", False):
            self.updates = Updates()
            self.updates.finished.connect(self.update_checked, Qt.QueuedConnection)
            self.update_busy = self.update_requested = False
            self.update_ready = None
            self.update_act = self.menu.addAction("Check for updates…", lambda: self.check_updates(True))
            self.update_timer = QTimer(timeout=self.check_updates)
            self.update_timer.start(4 * 60 * 60 * 1000)
            if (DATA_DIR / "updates" / "last-error.txt").exists():
                QTimer.singleShot(3000, lambda: self.tray.showMessage(
                    "Update incomplete", "Your previous version is running. Use Check for updates to retry."))
            QTimer.singleShot(8000, self.check_updates)
        self.menu.addAction(QAction("Quit", self.menu, triggered=self.quit))
        self.menu.aboutToShow.connect(self.update_menu)
        self.tray = QSystemTrayIcon(self.icon(), qt)
        self.tray.setToolTip(APP_TITLE)
        self.tray.setContextMenu(self.menu)
        self.tray.activated.connect(lambda r: r == QSystemTrayIcon.Trigger and self.toggle_overlay())
        self.tray.show()

        self.place()
        self.overlay.show()
        hwnd = int(self.overlay.winId())
        hide_from_capture(hwnd)
        taken = self.register_hotkeys(hotkeys(self.settings))
        if taken:
            self.tray.showMessage("Dota Rank Tracker", f"{', '.join(taken)} is used by another app. "
                                  "Right-click the widget → Hotkeys… to choose another shortcut.")
        if self.settings.get("hidden"):
            self.overlay.hide()
        self.update_menu()

        # Dota borderless can push itself above us; re-assert topmost now and then
        self.top_timer = QTimer(timeout=lambda: self.overlay.isVisible() and pin_topmost(int(self.overlay.winId())))
        self.top_timer.start(5000)
        self.read_timer = QTimer(timeout=self.auto_read)
        self.read_timer.start(READ_MS)
        self.reader.warm_up()
        self.start_game_feed()

    def start_game_feed(self):
        """Hear from Dota when picks are done (hide the widget) and when a game ends."""
        token = self.settings.setdefault("gsi_token", secrets.token_urlsafe(24))
        save_settings(self.settings)
        problem = setup_gsi(token) if os.name == "nt" else None
        try:
            self.feed = GameFeed()
            self.feed.obs_log = tuple(dict(entry) for entry in self.mmr_log())
            self.feed.message.connect(self.on_game)
            self.feed.start(token)
        except OSError:
            problem = f"Port {GSI_PORT} is in use by another program, so games can't be seen ending."
        if problem:
            self.tray.showMessage("Dota Rank Tracker", problem)

    def on_game(self, data):
        game = data.get("map") or {}
        match = str(game.get("matchid") or "")
        if match.isdecimal() and match != "0" and (data.get("player") or {}).get("team_name") in ("radiant", "dire"):
            if match != self.current_match and match not in self.watcher.matches:
                if self.current_match is not None:
                    self.after_timer.stop()
                self.current_match = match
                self.match_ranked = None
                self.last_game = None
                self.passive_capture = False
            ranked = ranked_lobby(game.get("lobby_type"))
            if match == self.current_match and ranked is not None:
                self.match_ranked = ranked
        event = self.watcher.feed(data)
        if not event or self.current_match != match:
            return
        kind, hero = event
        note(f"game {kind} ({hero}), widget {'shown' if self.overlay.isVisible() else 'hidden'}")
        if kind == "started":  # picks are done: get out of the way for the match
            if self.overlay.isVisible():
                self.overlay.hide()
                self.auto_hidden = True
        else:
            self.last_game = {"hero": hero, "t": int(time.time() * 1000)}
            QTimer.singleShot(AFTER_GAME_S * 1000, lambda: self.current_match == match and self.after_game())

    def after_game(self):
        """A few seconds after the Ancient falls: widget back (always: Ctrl+ability keys in a match
        can hit the hide hotkey by accident), then to History once the menu shows."""
        self.overlay.show()
        self.overlay.raise_()
        self.overlay.update()
        pin_topmost(int(self.overlay.winId()))
        self.auto_hidden = False
        if self.settings.get("hidden"):
            self.settings["hidden"] = False
            save_settings(self.settings)
        note(f"after game: widget {'shown' if self.overlay.isVisible() else 'hidden'}")
        if self.settings.get("ranked_only", True) or self.settings.get("auto_after_game", True):
            self.next_lookup = 0
            self.after_until = time.time() + 20 * 60  # the post-game screen can stay up a while
            self.after_timer.start(2000)
            self.try_after_game()

    def try_after_game(self):
        if self.settings.get("ranked_only", True):
            if time.time() > self.after_until or not self.current_match:
                return self.after_timer.stop()
            if self.rank_check and not self.rank_check.is_alive():
                match, result = self.rank_result
                if match == self.current_match and self.match_ranked is None:
                    self.match_ranked = result
                self.rank_check = None
            if self.match_ranked is None:
                if not self.rank_check and time.time() >= self.next_lookup:
                    match = self.current_match
                    def lookup():
                        self.rank_result = (match, lookup_ranked(match))
                    self.next_lookup = time.time() + 30
                    self.rank_check = threading.Thread(target=lookup, daemon=True)
                    self.rank_check.start()
                return
            if not self.match_ranked:
                self.last_game = None
                return self.after_timer.stop()
            self.passive_capture = True
        if not self.settings.get("auto_after_game", True):
            return self.after_timer.stop()
        clicks, log = self.settings.get("history_clicks"), self.mmr_log()
        done = log and self.last_game and log[-1]["t"] > self.last_game["t"]  # captured already
        if not clicks or not START_SPOT.exists() or done or time.time() > self.after_until:
            return self.after_timer.stop()
        if self.recording is None and not self.asking and self.in_menus(clicks):
            self.after_timer.stop()
            note("going to History")
            self.go_history(clicks, CLICK_GAP)

    def set_ranked(self, on):
        self.settings["ranked_only"] = on
        if on and self.match_ranked is not True:
            self.passive_capture = False
        save_settings(self.settings)

    def set_auto(self, on):
        self.settings["auto_after_game"] = on
        if not on:
            self.after_timer.stop()
        self.overlay.update_auto()
        self.auto_act.setChecked(on)
        save_settings(self.settings)

    def place(self):
        geo = self.qt.primaryScreen().availableGeometry()
        x, y = self.settings.get("pos") or (geo.right() - Overlay.W - 24, geo.top() + 24)
        # keep it on a visible screen if monitors changed
        screen = next((s for s in self.qt.screens() if s.availableGeometry().contains(QPoint(x + 20, y + 20))), None)
        if screen is None:
            x, y = geo.right() - Overlay.W - 24, geo.top() + 24
        else:
            bounds = screen.availableGeometry()
            x = max(bounds.left(), min(x, bounds.right() - Overlay.W + 1))
        self.overlay.move(x, y)


    def update_menu(self):
        keys = {name: binding["label"] for name, binding in hotkeys(self.settings).items()}
        self.overlay.setToolTip(f"Click: history · Drag: move · Capture: {keys['capture']} · Go to History: {keys['history']} · Hide: {keys['hide']}")
        self.toggle_act.setText(f"{'Hide' if self.overlay.isVisible() else 'Show'} widget\t{keys['hide']}")
        self.capture_act.setText(f"Capture MMR\t{keys['capture']}")
        self.go_act.setText(f"Go to History + capture\t{keys['history']}")
        self.session_act.setText("End session" if self.session_start() else "Start session")
        self.auto_act.setChecked(self.settings.get("auto_after_game", True))
        if getattr(sys, "frozen", False):
            self.autostart_act.setChecked(starts_with_windows())

    def register_hotkeys(self, keys):
        """Register each shortcut and return labels for unavailable combinations."""
        if os.name != "nt":
            return []
        hwnd, taken = int(self.overlay.winId()), []
        for hid in HOTKEYS:
            U.UnregisterHotKey(hwnd, hid)
        for hid, (name, _, _) in HOTKEYS.items():
            if not U.RegisterHotKey(hwnd, hid, 0x4000 | keys[name]["mods"], keys[name]["vk"]):
                taken.append(keys[name]["label"])
        return taken

    def edit_hotkeys(self):
        if os.name == "nt":
            for hid in HOTKEYS:
                U.UnregisterHotKey(int(self.overlay.winId()), hid)
        try:
            HotkeyDialog(self).exec()
        finally:
            self.register_hotkeys(hotkeys(self.settings))

    def icon(self):
        return QIcon(self.medal) if self.medal else app_icon()

    def set_medal(self, img):
        """Keep the medal snapshot taken with a good MMR read (so it's the History page, not a game)."""
        img = cut_out(img)
        self.medal = QPixmap.fromImage(img)
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        img.save(str(MEDAL))
        self._changed()

    def mmr_log(self):
        return self.settings.get("mmr", [])

    def session_start(self):
        return self.settings.get("session")

    def _changed(self):
        save_settings(self.settings)
        self.overlay.update()
        self.tray.setIcon(self.icon())
        if self.history:
            self.history.refresh()

    def set_log(self, log):
        self.settings["mmr"] = sorted(log, key=lambda e: e["t"])
        if hasattr(self, "feed"):
            self.feed.obs_log = tuple(dict(entry) for entry in self.mmr_log())
        self._changed()

    def save_mmr(self, value):
        log = add_log(self.mmr_log(), value, int(time.time() * 1000))
        game = self.last_game
        if game and game["hero"] and (len(log) < 2 or log[-2]["t"] < game["t"]):  # ended since the last capture
            log[-1] = dict(log[-1], hero=game["hero"])
        self.set_log(log)
        self.passive_capture = False

    def auto_read(self):
        """While Dota is in front, OCR the MMR box once it holds still (a menu page, not the moving
        game world). Successful reads are cached; failures retry after a cooldown."""
        area = self.settings.get("mmr_area")
        if self.settings.get("ranked_only", True) and not self.passive_capture:
            return
        if (not area or not self.mmr_log() or self.reading or self.asking
                or time.monotonic() < self.read_retry_at or not dota_in_front()):
            return
        img = grab(self.qt, area)
        t = thumb(img)
        still, self.seen = same(t, self.seen), t
        if still and not same(t, self.read_seen):
            self.read_seen, self.reading = t, True
            self.reader.run(img, self.medal_img(), "auto")

    def medal_img(self):
        area = self.settings.get("medal_area")
        return grab(self.qt, area) if area else None

    def capture_mmr(self, medal=True):
        """Ctrl+Shift+E: read the MMR (and medal) boxes and log, no questions. First time: pick the boxes."""
        if self.asking:
            return
        area = self.settings.get("mmr_area")
        if not area:
            return self.pick_area()
        self.overlay.flash("reading…", DIM)
        self.reader.run(grab(self.qt, area), self.medal_img() if medal else None, "manual")

    def on_read(self, value, medal_img, mode):
        if mode == "auto":
            self.reading = False
            if self.settings.get("ranked_only", True) and not self.passive_capture:
                return
        manual = mode == "manual"
        log = self.mmr_log()
        good = believable(log, value, manual)
        if value is not None:
            self.ocr_problem = None
        if mode == "auto" and not good:
            self.retry_auto_read()
        if value is not None and not good:
            note(f"rejected {mode} MMR {value}; last MMR {log[-1]['mmr'] if log else 'none'}")
        if good and medal_img is not None:  # any page can show a number there, e.g. Heroes (with Axe
            self.set_medal(medal_img)       # where your medal goes), so only keep it with a real MMR
        if manual and value is None:
            self.overlay.flash("can't read", LOSS)
            self.tray.showMessage("Dota Rank Tracker", "Couldn't read a number in your MMR box. Open Dota's History "
                                  "page, or right-click the widget → Set MMR + medal screen areas.")
        elif good:
            if not log or value != log[-1]["mmr"]:
                self.save_mmr(value)
            if manual:
                self.overlay.flash("captured", GOLD)
        elif manual:
            delta = value - log[-1]["mmr"]
            self.overlay.flash("MMR change too large", LOSS)
            self.tray.showMessage("Dota Rank Tracker", f"MMR read differs by {delta:+,}; "
                                  f"maximum accepted change is +/-{MAX_JUMP}. It wasn't saved.")

    def retry_auto_read(self):
        self.reading = False
        self.read_seen = None
        self.read_retry_at = time.monotonic() + READ_RETRY_S

    def on_ocr_error(self, message, mode):
        if mode == "auto":
            self.retry_auto_read()
        if message != self.ocr_problem:
            note(f"OCR error ({mode}): {message}")
        if mode != "auto" or message != self.ocr_problem:
            self.overlay.flash("OCR error", LOSS)
            self.tray.showMessage("Dota Rank Tracker", "The OCR reader failed. See events.log in "
                                  f"{DATA_DIR} for details. {message[:200]}")
        self.ocr_problem = message

    def pick_area(self):
        """Two boxes on one frozen screenshot: the MMR number, then the medal (Esc skips the medal)."""
        if self.asking:
            return
        self.asking = True
        self.picker = AreaPicker(self.qt, self.on_pick_mmr, "1/2  Drag a box around your MMR number\n"
                                 "(Dota → your profile → History, top right) · Esc to cancel")
        self.picker.show()
        self.picker.activateWindow()

    def on_pick_mmr(self, area):
        if not area:
            self.asking = False
            return
        self.settings["mmr_area"] = area
        self.picker = AreaPicker(self.qt, self.on_pick_medal, "2/2  Now drag a box tightly around your medal\n"
                                 "(left of your name) · Esc to skip", self.picker.shot)
        self.picker.show()
        self.picker.activateWindow()

    def on_pick_medal(self, area):
        self.asking = False
        if area:
            self.settings["medal_area"] = area
        save_settings(self.settings)
        QTimer.singleShot(300, self.capture_mmr)  # once the picker is off the screen

    # Ctrl+Shift+D: your recorded clicks to Dota's History page, then a capture
    def history_shortcut(self):
        if self.recording is not None:
            return self.stop_recording()
        clicks = self.settings.get("history_clicks")
        if not clicks:
            return self.start_recording()
        if not self.settings.get("mmr_area"):
            return self.pick_area()
        if not START_SPOT.exists():  # recorded before this check existed
            return self.start_recording()
        self.go_history(clicks, CLICK_GAP)

    def in_menus(self, clicks):
        """Dota in front and its logo where the first click goes, like when you recorded:
        so never click into a game."""
        return dota_in_front() and looks_like(pixels(grab(self.qt, spot(clicks[0]))),
                                              pixels(QImage(str(START_SPOT))))

    def go_history(self, clicks, gap, retry=True):
        """Replay the clicks, then capture as soon as the MMR shows. Not there in time
        (slower PC, slow page): once more with double the gap."""
        if not self.in_menus(clicks):
            return self.overlay.flash("not in menus", LOSS)
        self.overlay.flash("going to History…", DIM)
        clicking = threading.Thread(target=replay, args=(clicks, gap), daemon=True)
        clicking.start()
        start, last = time.time(), [None]

        def check():
            if clicking.is_alive():
                return
            try:
                value = read_number(grab(self.qt, self.settings["mmr_area"]))
            except (ImportError, OSError, ValueError, RuntimeError, KeyError) as exc:
                self.go_timer.stop()
                self.on_ocr_error(f"{type(exc).__name__}: {exc}", "manual")
                return
            agreed, last[0] = value is not None and value == last[0], value  # not a frame mid-fade
            if agreed:
                self.go_timer.stop()
                self.capture_mmr(medal=False)  # the MMR right away; the medal is still fading in,
                QTimer.singleShot(1200, lambda: self.settings.get("medal_area") and
                                  self.capture_mmr())  # re-check MMR before keeping the settled medal
            elif time.time() - start > len(clicks) * gap + 2:
                self.go_timer.stop()
                if retry:
                    self.go_history(clicks, gap * 2, False)
                else:
                    self.capture_mmr()  # says it can't read
        self.go_timer = QTimer(timeout=check)
        self.go_timer.start(50)

    def start_recording(self):
        self.recording, self.was_down = [], True
        self.rec_timer = QTimer(timeout=self.record_click)
        self.rec_timer.start(15)
        self.overlay.note = ("recording clicks", WIN)
        self.overlay.update()
        self.tray.showMessage("Recording your way to History", "In Dota, click the Dota logo (top left), then your "
                              f"profile, then History. Then press {hotkeys(self.settings)['history']['label']} to save.")

    def record_click(self):
        down = bool(U.GetAsyncKeyState(0x01) & 0x8000)  # left mouse button
        if down and not self.was_down and dota_in_front():
            p = wintypes.POINT()
            U.GetCursorPos(ctypes.byref(p))
            self.recording.append([p.x, p.y])
        self.was_down = down

    def stop_recording(self):
        self.rec_timer.stop()
        clicks, self.recording = self.recording, None
        self.overlay.note = None
        if clicks:
            self.settings["history_clicks"] = clicks
            save_settings(self.settings)
            grab(self.qt, spot(clicks[0])).save(str(START_SPOT))  # the logo, to check before each replay
            self.overlay.flash(f"saved {len(clicks)} clicks", WIN)
            QTimer.singleShot(800, self.capture_mmr)
        else:
            self.overlay.flash("nothing recorded", LOSS)

    def set_session(self, start):
        self.settings["session"] = start
        self._changed()

    def toggle_session(self):
        self.set_session(None if self.session_start() else int(time.time() * 1000))

    def toggle_overlay(self):
        show = not self.overlay.isVisible()
        note(f"widget {'shown' if show else 'hidden'} by you")
        self.auto_hidden = False  # your choice wins over the in-game hide
        self.overlay.setVisible(show)
        if show:
            pin_topmost(int(self.overlay.winId()))
        self.settings["hidden"] = not show
        save_settings(self.settings)
        self.update_menu()

    def open_history(self):
        if not self.history:
            self.history = History(self)
        self.history.refresh()
        self.history.showNormal()
        dark_title_bar(int(self.history.winId()))
        self.history.raise_()
        self.history.activateWindow()

    def check_updates(self, requested=False):
        failure = DATA_DIR / "updates" / "last-error.txt"
        if failure.exists():
            if not requested:
                return
            failure.unlink(missing_ok=True)
        self.update_requested |= requested
        if self.update_busy or self.update_ready:
            return
        self.update_busy = True
        self.update_act.setText("Checking for updates…")
        self.updates.check(VERSION, DATA_DIR / "updates")

    def update_checked(self, result, error):
        self.update_busy = False
        self.update_act.setText("Check for updates…")
        if error:
            note(f"Update check failed: {error}")
        if result:
            self.update_ready = result
            self.update_act.setText("Update downloaded")
            self.install_when_idle()
        elif self.update_requested:
            self.tray.showMessage("Dota Rank Tracker", error or f"Version {VERSION} is up to date.")
        self.update_requested = False

    def install_when_idle(self):
        if dota_in_front() or self.recording is not None or self.asking or self.after_timer.isActive():
            QTimer.singleShot(15000, self.install_when_idle)
            return
        package, setup = self.update_ready
        try:
            apply_update(package, setup, DATA_DIR / "updates")
        except OSError as error:
            self.update_ready = None
            self.update_act.setText("Check for updates…")
            self.tray.showMessage("Update failed", str(error))
            return
        self.quit()

    def quit(self):
        self.tray.hide()
        self.qt.exit(0)


def rounded_menu(title="", parent=None):
    m = QMenu(title, parent)  # rounded corners need a see-through, frameless popup
    m.setAttribute(Qt.WA_TranslucentBackground)
    m.setWindowFlags(m.windowFlags() | Qt.FramelessWindowHint | Qt.NoDropShadowWindowHint)
    return m


def app_icon():
    pm = QPixmap(64, 64)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    path = QPainterPath()
    path.addRoundedRect(QRectF(4, 4, 56, 56), 14, 14)
    p.fillPath(path, QColor("#c23b2a"))
    p.setPen(QColor("white"))
    p.setFont(QFont("Segoe UI", 26, QFont.Bold))
    p.drawText(pm.rect(), Qt.AlignCenter, "R")
    p.end()
    return QIcon(pm)


def main():
    if not single_instance():
        return
    qt = QApplication(sys.argv)
    qt.setQuitOnLastWindowClosed(False)
    qt.setApplicationName("Dota Rank Tracker")
    qt.setApplicationVersion(VERSION)
    qt.setStyleSheet(STYLE)
    App(qt)
    sys.exit(qt.exec())


if __name__ == "__main__":
    main()
