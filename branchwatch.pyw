"""Branchwatch: a transparent Windows desktop widget with a GitHub repo's live branch graph.

- Fetches a commits-only clone of the repo every minute (a few KB) and the PR list
  every 5 minutes (gh, optional). Idle otherwise: it repaints only when something
  changes or the mouse is over it.
- Hover a commit for its title, author, date and time. Hover a "+N" pill for the
  commits inside, click it to expand. Hover a branch label for ahead/behind and PR.
- New branches get a NEW chip for 24 h and a Windows notification.
- Drag to move, drag the right edge to resize, wheel to scroll back in time,
  double-click to jump to the newest commit, right-click for options.
"""
from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import datetime as dt
import hashlib
import json
import math
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import traceback
import urllib.request
import webbrowser

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
import gitgraph as gg  # noqa: E402

from PySide6.QtCore import (QEasingCurve, QObject, QPointF, QRect, QRectF, Qt, QTimer,  # noqa: E402
                            QVariantAnimation, Signal)
from PySide6.QtGui import (QAction, QBrush, QColor, QCursor, QFont, QFontMetricsF, QGuiApplication,  # noqa: E402
                           QIcon, QImage, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap,
                           QRadialGradient)
from PySide6.QtNetwork import QLocalServer, QLocalSocket  # noqa: E402
from PySide6.QtWidgets import (QApplication, QGraphicsBlurEffect, QGraphicsScene, QMenu,  # noqa: E402
                               QSystemTrayIcon, QWidget)

def _arg_instance() -> str:
    """`--instance NAME`: another widget beside the first one, with its own repo, config, state, hotkey
    and autostart entry (kept in instances/NAME). Without it the widget uses config.json and data/."""
    a = sys.argv[1:]
    for i, x in enumerate(a):
        if x == "--instance" and i + 1 < len(a):
            return re.sub(r"[^\w-]", "", a[i + 1])
        if x.startswith("--instance="):
            return re.sub(r"[^\w-]", "", x.split("=", 1)[1])
    return ""


INSTANCE = _arg_instance()
DATA = os.path.join(HERE, "instances", INSTANCE) if INSTANCE else os.path.join(HERE, "data")
REPO = os.path.join(DATA, "repo.git")
CONFIG_PATH = os.path.join(DATA, "config.json") if INSTANCE else os.path.join(HERE, "config.json")
STATE_PATH = os.path.join(DATA, "state.json")
LOG_PATH = os.path.join(DATA, "widget.log")
PID_PATH = os.path.join(DATA, "widget.pid")
AVATARS = os.path.join(DATA, "avatars")
APP_ID = f"Branchwatch-{INSTANCE}" if INSTANCE else "Branchwatch"
APP_NAME = "Branchwatch"
LEGACY_APP_IDS = ("WavesBranchWidget",)   # older autostart entries to clean up

DEFAULT_CONFIG = {
    "repo": "",                      # GitHub "owner/name" or a clone URL
    "repo_url": "",                  # optional: explicit clone URL (derived from "repo")
    "github_slug": "",               # optional: "owner/name" for links and PRs (derived from "repo")
    "title": "",                     # optional: header title (default: the repo name)
    "poll_seconds": 60,
    "pr_poll_seconds": 300,
    "max_commits": 600,
    "new_badge_hours": 24,
    "recent_glow_hours": 24,
    "return_to_newest_seconds": 90,
    "trunk_branches": ["main", "master", "develop", "trunk", "release/*"],
    "activity_days": 21,             # how far back the PR activity column looks
    "hotkey": "W",                   # Ctrl+Alt+<letter or digit> brings it to the front; one per instance
}
DEFAULT_STATE = {
    "repo": "",                      # clone URL the known branches and colours belong to
    "x": None, "y": None, "width": 820,  # where you last dragged it (any monitor setup)
    "height": None,                  # None = fit the lanes on screen; a number = the height you dragged
    "placements": {},                # monitor setup -> {"screen", "dx", "dy"}: your spot on that set of monitors
    "background": "transparent",     # transparent | glass | frosted
    "blur_px": 10,                   # frosted: how much the desktop behind it is blurred (screen pixels)
    "layer": "desktop",              # desktop | top | normal
    "locked": False,
    "autostart": True,
    "notify_branches": True,
    "notify_commits": False,
    "peek_on_new": True,             # pop above all windows for a moment when a branch appears
    "known": {},                     # branch -> first seen (unix, 0 = before the widget)
    "colors": {},                    # branch -> colour index, so a branch keeps its colour
    "feed": True,                    # PR activity column on the right (reviews, comments, replies)
    "notify_comments": True,         # toast when someone else reviews or comments on a PR
    "activity_read_until": None,     # PR activity before this time counts as read
    "activity_read": [],             # ids of single items read after that (clicked)
}

# ---------------------------------------------------------------- look
PAD = 14.0
HEADER = 34.0
AXIS = 22.0
COL = 26.0
LANE = 25.0
R = 5.5
FONTS = ["Segoe UI Variable Text", "Segoe UI"]
MAIN_COLOR = "#3FB950"
PALETTE = ["#58A6FF", "#FFA657", "#BC8CFF", "#FF7B72", "#39D0C8", "#F2CC60", "#F778BA", "#8CC8FF"]
TEXT = QColor(236, 239, 246)
MUTED = QColor(236, 239, 246, 150)
FAINT = QColor(236, 239, 246, 90)
INK = QColor(11, 13, 19)
NEW_BG = QColor("#FFD33D")
PR_COLORS = {"OPEN": "#3FB950", "MERGED": "#A371F7", "CLOSED": "#F85149", "DRAFT": "#8B949E"}
DIM = 0.26

MENU_QSS = """
QMenu { background: rgba(18,21,29,246); color: #e8ebf2; border: 1px solid rgba(255,255,255,30);
        border-radius: 9px; padding: 5px; font-family: 'Segoe UI Variable Text','Segoe UI'; font-size: 12px; }
QMenu::item { padding: 6px 26px 6px 28px; border-radius: 6px; }
QMenu::item:selected { background: rgba(88,166,255,46); }
QMenu::item:disabled { color: rgba(232,235,242,110); }
QMenu::separator { height: 1px; background: rgba(255,255,255,24); margin: 5px 8px; }
QMenu::indicator { width: 14px; height: 14px; left: 8px; }
QMenu::right-arrow { width: 8px; height: 8px; right: 8px; }
"""

user32 = ctypes.windll.user32
kernel32 = ctypes.windll.kernel32
user32.FindWindowW.restype = wt.HWND
user32.FindWindowW.argtypes = [wt.LPCWSTR, wt.LPCWSTR]
user32.SetWindowLongPtrW.restype = ctypes.c_ssize_t
user32.SetWindowLongPtrW.argtypes = [wt.HWND, ctypes.c_int, ctypes.c_ssize_t]
user32.SetWindowPos.argtypes = [wt.HWND, wt.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_uint]
GWLP_HWNDPARENT = -8
HWND_BOTTOM = 1
SWP_NOSIZE, SWP_NOMOVE, SWP_NOZORDER, SWP_NOACTIVATE = 0x1, 0x2, 0x4, 0x10
WM_WINDOWPOSCHANGING, WM_MOUSEACTIVATE, MA_NOACTIVATE, WM_HOTKEY = 0x0046, 0x0021, 3, 0x0312
HWND_TOPMOST, HWND_NOTOPMOST = -1, -2
GWL_EXSTYLE, WS_EX_TOPMOST = -20, 0x8
SWP_SHOWWINDOW = 0x40
WM_EXITSIZEMOVE = 0x0232                     # the end of a drag (startSystemMove) or a keyboard move
WM_SETTINGCHANGE, SPI_SETDESKWALLPAPER = 0x001A, 0x0014
PW_RENDERFULLCONTENT = 0x2
gdi32 = ctypes.windll.gdi32
user32.GetDC.restype = wt.HDC
user32.GetDC.argtypes = [wt.HWND]
user32.ReleaseDC.argtypes = [wt.HWND, wt.HDC]
user32.PrintWindow.argtypes = [wt.HWND, wt.HDC, wt.UINT]
user32.GetWindowRect.argtypes = [wt.HWND, ctypes.POINTER(wt.RECT)]
gdi32.CreateCompatibleDC.restype = wt.HDC
gdi32.CreateCompatibleDC.argtypes = [wt.HDC]
gdi32.CreateCompatibleBitmap.restype = wt.HBITMAP
gdi32.CreateCompatibleBitmap.argtypes = [wt.HDC, ctypes.c_int, ctypes.c_int]
gdi32.SelectObject.restype = wt.HGDIOBJ
gdi32.SelectObject.argtypes = [wt.HDC, wt.HGDIOBJ]
gdi32.DeleteObject.argtypes = [wt.HGDIOBJ]
gdi32.DeleteDC.argtypes = [wt.HDC]
gdi32.GetDIBits.argtypes = [wt.HDC, wt.HBITMAP, wt.UINT, wt.UINT, ctypes.c_void_p, ctypes.c_void_p, wt.UINT]
MOD_ALT, MOD_CONTROL, MOD_NOREPEAT = 0x1, 0x2, 0x4000
HOTKEY_ID, HOTKEY_VK, HOTKEY_TEXT = 0x5741, 0x57, "Ctrl+Alt+W"
EDGE = 7.0                                   # px along the borders that resize the widget
CORNER = 16.0                                # px from a corner that resize both ways
E_L, E_T, E_R, E_B = 1, 2, 4, 8
MIN_W = 420
FEED_W = 318.0                               # PR activity column
FEED_GAP = 12.0
FEED_ROW = 40.0


class WINDOWPOS(ctypes.Structure):
    _fields_ = [("hwnd", wt.HWND), ("hwndInsertAfter", wt.HWND), ("x", ctypes.c_int), ("y", ctypes.c_int),
                ("cx", ctypes.c_int), ("cy", ctypes.c_int), ("flags", ctypes.c_uint)]


def log(msg: str) -> None:
    try:
        os.makedirs(DATA, exist_ok=True)
        if os.path.exists(LOG_PATH) and os.path.getsize(LOG_PATH) > 256_000:
            os.replace(LOG_PATH, LOG_PATH + ".old")
        with open(LOG_PATH, "a", encoding="utf-8") as f:
            f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {msg}\n")
    except OSError:
        pass


def load_json(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        return {**default, **data}
    except (OSError, ValueError):
        return json.loads(json.dumps(default))


def save_json(path, data):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
    os.replace(tmp, path)


def screen_ids() -> dict:
    """The connected monitors by a stable name (maker, model, serial): Windows renumbers DISPLAYn."""
    out = {}
    for s in sorted(QGuiApplication.screens(), key=lambda s: (s.geometry().x(), s.geometry().y())):
        base = " ".join(p for p in (s.manufacturer(), s.model() or s.name(), s.serialNumber()) if p) or s.name()
        sid, n = base, 2
        while sid in out:                        # two identical monitors without a serial
            sid, n = f"{base} #{n}", n + 1
        out[sid] = s
    return out


def layout_key(ids: dict) -> str:
    """One monitor setup, e.g. "AU Optronics B160QAN + Dell Inc. DELL U2419H 0A1B2C3D"."""
    return " + ".join(sorted(ids))


GITHUB_RE = re.compile(r"^(?:https?://github\.com/|git@github\.com:)?([\w.-]+)/([\w.-]+?)(?:\.git)?/?$")


def resolve_repo(cfg: dict) -> bool:
    """Fill repo_url, github_slug and title from "repo". False if no repo is configured."""
    spec = (cfg.get("repo") or "").strip()
    url, slug = (cfg.get("repo_url") or "").strip(), (cfg.get("github_slug") or "").strip()
    if spec:
        m = GITHUB_RE.match(spec)
        if m:
            slug = slug or f"{m[1]}/{m[2]}"
            url = url or (spec if ("://" in spec or spec.startswith("git@")) else f"https://github.com/{slug}.git")
        else:
            url = url or spec
    if url and not slug:
        m = re.search(r"github\.com[:/]([\w.-]+)/([\w.-]+?)(?:\.git)?/?$", url)
        if m:
            slug = f"{m[1]}/{m[2]}"
    name = slug.split("/")[-1] if slug else os.path.basename(url.rstrip("/\\")).removesuffix(".git")
    cfg.update(repo_url=url, github_slug=slug, title=(cfg.get("title") or "").strip() or name)
    return bool(url)


def open_url(url: str) -> None:
    if url and "github.com//" not in url:   # no GitHub slug (another git host): nothing to open
        webbrowser.open(url)


def font(px: float, weight=QFont.Weight.Normal) -> QFont:
    f = QFont()
    f.setFamilies(FONTS)
    f.setPixelSize(int(round(px)))
    f.setWeight(weight)
    return f


def qc(c, alpha: float = 1.0) -> QColor:
    c = QColor(c)
    c.setAlphaF(max(0.0, min(1.0, c.alphaF() * alpha)))
    return c


def halo_text(p: QPainter, rect: QRectF, flags: int, text: str, color: QColor,
              halo: QColor = QColor(8, 10, 16, 72)) -> None:
    """Light text with a dark outline: readable on light and dark wallpapers alike."""
    p.setPen(halo)
    for dx, dy in ((-1, 0), (1, 0), (0, -1), (0, 1), (-0.8, -0.8), (0.8, 0.8), (-0.8, 0.8), (0.8, -0.8)):
        p.drawText(rect.translated(dx, dy + 0.4), flags, text)
    p.setPen(color)
    p.drawText(rect, flags, text)


def when(ts: int) -> str:
    d = dt.datetime.fromtimestamp(ts)
    return f"{d:%a} {d.day} {d:%b %Y}, {d:%H:%M}"


def when_short(ts: int) -> str:
    d = dt.datetime.fromtimestamp(ts)
    return f"{d.day} {d:%b}, {d:%H:%M}"


def ago(ts: float) -> str:
    s = max(0, time.time() - ts)
    if s < 60:
        return "just now"
    if s < 3600:
        return f"{int(s // 60)} min ago"
    if s < 86400:
        return f"{int(s // 3600)} h ago"
    if s < 14 * 86400:
        d = int(s // 86400)
        return "yesterday" if d == 1 else f"{d} days ago"
    return f"{int(s // (7 * 86400))} weeks ago"


# ---------------------------------------------------------------- background loading

def fetch_prs(slug: str) -> dict:
    exe = shutil.which("gh") or r"C:\Program Files\GitHub CLI\gh.exe"
    if not slug or not os.path.exists(exe):
        return {}                     # not a GitHub repo, or no GitHub CLI: no PR chips
    out = subprocess.run(
        [exe, "pr", "list", "-R", slug, "--state", "all", "-L", "60", "--json",
         "number,state,isDraft,headRefName,baseRefName,title,author,url,createdAt"],
        capture_output=True, timeout=45, creationflags=gg.NO_WINDOW)
    if out.returncode != 0:
        raise RuntimeError(out.stderr.decode("utf-8", "replace").strip()[:300])
    by_head: dict = {}
    for pr in sorted(json.loads(out.stdout.decode("utf-8", "replace")), key=lambda p: p["number"]):
        cur = by_head.get(pr["headRefName"])
        if cur is None or cur["state"] != "OPEN" or pr["state"] == "OPEN":
            by_head[pr["headRefName"]] = pr
    return by_head


def _gh_exe() -> str:
    return shutil.which("gh") or r"C:\Program Files\GitHub CLI\gh.exe"


def gh_api(path: str, timeout: int = 45):
    out = subprocess.run([_gh_exe(), "api", path], capture_output=True, timeout=timeout, creationflags=gg.NO_WINDOW)
    if out.returncode != 0:
        raise RuntimeError(out.stderr.decode("utf-8", "replace").strip()[:300])
    return json.loads(out.stdout.decode("utf-8", "replace") or "null")


_GH_LOGIN = None


def gh_login() -> str:
    """The GitHub account gh is signed in as ("" if unknown): its own comments are not "new"."""
    global _GH_LOGIN
    if _GH_LOGIN is None:
        try:
            _GH_LOGIN = (gh_api("user") or {}).get("login", "")
        except Exception as e:
            log(f"gh user failed: {e}")
            return ""
    return _GH_LOGIN


def iso_ts(s: str) -> float:
    return dt.datetime.strptime(s, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=dt.timezone.utc).timestamp() if s else 0.0


def body_lines(body: str) -> list[str]:
    """A comment's readable lines: markdown marks, quotes, code blocks and images left out."""
    out, fence = [], False
    for ln in (body or "").replace("\r", "").splitlines():
        s = ln.strip()
        if s.startswith("```"):
            fence = not fence
            continue
        if fence or not s or s.startswith((">", "<!--", "![", "<img", "---", "|")):
            continue
        s = re.sub(r"^#+\s*", "", s)
        s = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", s)
        s = re.sub(r"(\*\*|__|`)", "", s)
        if s:
            out.append(s)
    return out


def login_email(login: str) -> str:
    """The noreply address the avatar cache understands for a GitHub login."""
    return f"{login}@users.noreply.github.com" if login else ""


def fetch_login_avatars(logins) -> None:
    os.makedirs(AVATARS, exist_ok=True)
    index_path = os.path.join(AVATARS, "index.json")
    index = load_json(index_path, {})
    now, changed = time.time(), False
    for login in sorted(set(l for l in logins if l)):
        key = avatar_key(login_email(login))
        entry = index.get(key) or {}
        if entry.get("ok") or now - entry.get("t", 0) < 86400:
            continue
        ok = False
        try:
            req = urllib.request.Request(f"https://github.com/{login}.png?size=64", headers={"User-Agent": APP_NAME})
            with urllib.request.urlopen(req, timeout=15) as r:
                data = r.read(2_000_000)
            with open(os.path.join(AVATARS, key + ".img"), "wb") as f:
                f.write(data)
            ok = True
        except Exception as e:
            log(f"avatar for {login}: {e}")
        index[key] = {"ok": ok, "t": now}
        changed = True
    if changed:
        save_json(index_path, index)


VERBS = {"comment": "commented on", "reply": "replied in", "inline": "commented on code in",
         "CHANGES_REQUESTED": "requested changes on", "APPROVED": "approved", "COMMENTED": "reviewed",
         "DISMISSED": "dismissed a review on", "opened": "opened", "merged": "merged", "closed": "closed"}
KIND_COLORS = {"CHANGES_REQUESTED": "#F85149", "APPROVED": "#3FB950", "merged": "#A371F7", "closed": "#F85149",
               "opened": "#58A6FF", "reply": "#39D0C8", "inline": "#FFA657"}


def fetch_activity(slug: str, days: int) -> dict | None:
    """Recent PR conversation: reviews, comments, code comments and replies, PRs opened/merged/closed."""
    if not slug or not os.path.exists(_gh_exe()):
        return None
    since_ts = time.time() - days * 86400
    since = dt.datetime.fromtimestamp(since_ts, dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    pulls = gh_api(f"repos/{slug}/pulls?state=all&sort=updated&direction=desc&per_page=30") or []
    by_num = {p["number"]: p for p in pulls}
    items, open_prs = [], []

    def add(kind, login, ts, num, body, url, iid, path="", sha=""):
        p = by_num.get(num) or {}
        items.append({"id": iid, "kind": kind, "login": login or "", "ts": ts, "pr": num,
                      "title": p.get("title") or f"#{num}", "lines": body_lines(body)[:40], "url": url,
                      "body": (body or "").replace("\r\n", "\n").strip(),
                      "path": path, "head": (p.get("head") or {}).get("ref", ""), "sha": sha or ""})

    for p in pulls:
        n = p["number"]
        recent = iso_ts(p["updated_at"]) >= since_ts
        if not recent and p["state"] != "open":
            continue
        author = (p.get("user") or {}).get("login", "")
        created = iso_ts(p["created_at"])
        if created >= since_ts:
            add("opened", author, created, n, p.get("body") or "", p["html_url"], f"pr{n}-open")
        reviews = gh_api(f"repos/{slug}/pulls/{n}/reviews?per_page=100") or []
        latest: dict = {}
        for r in reviews:
            st, who = r.get("state", ""), (r.get("user") or {}).get("login", "")
            if st == "PENDING":
                continue
            if st in ("APPROVED", "CHANGES_REQUESTED", "DISMISSED") and who != author:
                latest[who] = st
            ts = iso_ts(r.get("submitted_at") or "")
            if ts >= since_ts and (st != "COMMENTED" or (r.get("body") or "").strip()):
                add(st, who, ts, n, r.get("body") or "", r.get("html_url") or p["html_url"], f"rv{r['id']}",
                    sha=r.get("commit_id") or "")
        if p.get("merged_at") and iso_ts(p["merged_at"]) >= since_ts:
            who = ""
            try:
                who = ((gh_api(f"repos/{slug}/pulls/{n}") or {}).get("merged_by") or {}).get("login", "")
            except Exception as e:
                log(f"pr {n} merged_by: {e}")
            add("merged", who, iso_ts(p["merged_at"]), n, "", p["html_url"], f"pr{n}-merged",
                sha=p.get("merge_commit_sha") or "")
        elif p.get("closed_at") and iso_ts(p["closed_at"]) >= since_ts:
            add("closed", "", iso_ts(p["closed_at"]), n, "", p["html_url"], f"pr{n}-closed")
        if p["state"] == "open":
            open_prs.append({"number": n, "title": p["title"], "url": p["html_url"], "author": author,
                             "draft": bool(p.get("draft")), "head": (p.get("head") or {}).get("ref", ""),
                             "reviews": latest})

    for c in gh_api(f"repos/{slug}/issues/comments?since={since}&sort=created&direction=desc&per_page=100") or []:
        ts = iso_ts(c["created_at"])
        if ts < since_ts:
            continue
        num = int(c["issue_url"].rsplit("/", 1)[1])
        add("comment", (c.get("user") or {}).get("login", ""), ts, num, c.get("body") or "", c["html_url"], f"ic{c['id']}")
    for c in gh_api(f"repos/{slug}/pulls/comments?since={since}&sort=created&direction=desc&per_page=100") or []:
        ts = iso_ts(c["created_at"])
        if ts < since_ts:
            continue
        num = int(c["pull_request_url"].rsplit("/", 1)[1])
        line = c.get("line") or c.get("original_line")
        path = (c.get("path") or "") + (f":{line}" if line else "")
        add("reply" if c.get("in_reply_to_id") else "inline", (c.get("user") or {}).get("login", ""), ts, num,
            c.get("body") or "", c["html_url"], f"rc{c['id']}", path, c.get("commit_id") or "")

    items.sort(key=lambda i: -i["ts"])
    items = items[:60]
    try:
        fetch_login_avatars([i["login"] for i in items] + [p["author"] for p in open_prs]
                            + [w for p in open_prs for w in p["reviews"]])
    except Exception as e:
        log(f"login avatars failed: {e}")
    return {"me": gh_login(), "items": items, "open": open_prs, "days": days}


NOREPLY_RE = re.compile(r"^(?:(\d+)\+)?([^@+]+)@users\.noreply\.github\.com$", re.IGNORECASE)


def avatar_key(email: str) -> str:
    return hashlib.sha1(email.strip().lower().encode("utf-8")).hexdigest()[:16]


def _avatar_url(slug: str, sha: str, email: str) -> str:
    """The GitHub profile picture of a commit's author ("" if the email is not on a GitHub account)."""
    m = NOREPLY_RE.match(email.strip())
    if m:
        return f"https://avatars.githubusercontent.com/u/{m[1]}?s=64" if m[1] else f"https://github.com/{m[2]}.png?size=64"
    if not slug:
        return ""
    exe = shutil.which("gh") or r"C:\Program Files\GitHub CLI\gh.exe"
    if os.path.exists(exe):        # works for private repos too
        out = subprocess.run([exe, "api", f"repos/{slug}/commits/{sha}", "--jq", '.author.avatar_url // ""'],
                             capture_output=True, timeout=30, creationflags=gg.NO_WINDOW)
        url = out.stdout.decode("utf-8", "replace").strip() if out.returncode == 0 else ""
    else:                          # public repos without gh: the unauthenticated API (60 calls/h)
        req = urllib.request.Request(f"https://api.github.com/repos/{slug}/commits/{sha}",
                                     headers={"Accept": "application/vnd.github+json", "User-Agent": APP_NAME})
        with urllib.request.urlopen(req, timeout=15) as r:
            url = (json.load(r).get("author") or {}).get("avatar_url") or ""
    return url + ("&" if "?" in url else "?") + "s=64" if url else ""


def fetch_avatars(slug: str, commits, limit: int = 20) -> int:
    """Download each commit author's profile picture once into data/avatars (misses retried daily)."""
    os.makedirs(AVATARS, exist_ok=True)
    index_path = os.path.join(AVATARS, "index.json")
    index = load_json(index_path, {})
    latest = {}
    for c in commits:
        e = c.email.strip().lower()
        if e and (e not in latest or c.atime > latest[e].atime):
            latest[e] = c
    now, got, tried = time.time(), 0, 0
    for email, c in sorted(latest.items(), key=lambda kv: -kv[1].atime):
        key = avatar_key(email)
        entry = index.get(key) or {}
        if entry.get("ok") or now - entry.get("t", 0) < 86400:
            continue
        if tried >= limit:
            break
        tried += 1
        ok = False
        try:
            url = _avatar_url(slug, c.sha, email)
            if url:
                req = urllib.request.Request(url, headers={"User-Agent": APP_NAME})
                with urllib.request.urlopen(req, timeout=15) as r:
                    data = r.read(2_000_000)
                with open(os.path.join(AVATARS, key + ".img"), "wb") as f:
                    f.write(data)
                ok, got = True, got + 1
        except Exception as e:
            log(f"avatar for {c.author}: {e}")
        index[key] = {"ok": ok, "t": now}
    if tried:
        save_json(index_path, index)
    return got


class Loader(QObject):
    done = Signal(object, object, str, bool)   # (commits, branches, main) | None, prs | None, error, fetched

    def __init__(self, cfg):
        super().__init__()
        self.cfg = cfg
        self.busy = False
        self.queued = None
        self.activity = None            # last fetch_activity() result, read by the widget with the PR list

    def start(self, do_fetch: bool, do_prs: bool):
        if self.busy:
            q = self.queued or (False, False)
            self.queued = (q[0] or do_fetch, q[1] or do_prs)
            return
        self.busy = True
        threading.Thread(target=self._run, args=(do_fetch, do_prs), daemon=True).start()

    def _run(self, do_fetch, do_prs):
        err, raw, prs = "", None, None
        try:
            gg.ensure_clone(REPO, self.cfg["repo_url"])
            if do_fetch:
                try:
                    gg.fetch(REPO)
                except Exception as e:  # offline, auth...: keep showing the local copy
                    err = str(e).splitlines()[-1][:200] if str(e) else "fetch failed"
                    log(f"fetch failed: {e}")
            raw = gg.read_repo(REPO, self.cfg["max_commits"])
        except Exception as e:
            err = str(e)[:200]
            log("load failed: " + traceback.format_exc())
        if do_prs:
            try:
                prs = fetch_prs(self.cfg["github_slug"])
            except Exception as e:
                log(f"pr list failed: {e}")
            try:
                self.activity = fetch_activity(self.cfg["github_slug"], int(self.cfg.get("activity_days", 21)))
            except Exception as e:
                log(f"activity failed: {e}")
            if raw:
                try:
                    fetch_avatars(self.cfg["github_slug"], raw[0])
                except Exception as e:
                    log(f"avatars failed: {e}")
        self.done.emit(raw, prs, err, do_fetch)

    def finished(self):
        self.busy = False
        if self.queued:
            q, self.queued = self.queued, None
            self.start(*q)


# ---------------------------------------------------------------- hover card

class Card(QWidget):
    W = 356.0
    SH = 12.0
    AV = 16.0                           # avatar size

    def __init__(self):
        super().__init__(None, Qt.WindowType.ToolTip | Qt.WindowType.FramelessWindowHint
                         | Qt.WindowType.NoDropShadowWindowHint | Qt.WindowType.WindowDoesNotAcceptFocus)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.rows: list = []
        self.accent = QColor(MAIN_COLOR)
        self.f_title = font(13, QFont.Weight.DemiBold)
        self.f_text = font(12)
        self.f_hint = font(11)
        self.f_chip = font(10, QFont.Weight.Bold)
        self.f_avatar = font(6.5, QFont.Weight.DemiBold)
        self.avatar = None              # callable: email -> QImage | None (set by the widget)
        self.hide_timer = QTimer(self, singleShot=True, interval=130, timeout=self.hide)

    def _measure(self):
        inner = self.W - 30
        h = 12.0
        out = []
        for row in self.rows:
            kind = row[0]
            if kind == "chips":
                rh = 20
            elif kind == "title":
                fm = QFontMetricsF(self.f_title)
                br = fm.boundingRect(QRectF(0, 0, inner, 1000), int(Qt.TextFlag.TextWordWrap.value), row[1])
                rh = min(br.height(), fm.lineSpacing() * 3) + 2
            elif kind == "text":
                rh = QFontMetricsF(self.f_text).lineSpacing() + 2
            elif kind == "who":
                rh = max(QFontMetricsF(self.f_text).lineSpacing() + 2, self.AV + 2)
            elif kind == "list":
                rh = (QFontMetricsF(self.f_text).lineSpacing() + 1) * len(row[1]) + 2
            elif kind == "hint":
                rh = QFontMetricsF(self.f_hint).lineSpacing() + 9
            elif kind == "body":
                fm = QFontMetricsF(self.f_text)
                br = fm.boundingRect(QRectF(0, 0, inner, 4000), int(Qt.TextFlag.TextWordWrap.value), row[1])
                rh = min(br.height(), fm.lineSpacing() * 22) + 4
            else:  # gap
                rh = row[1]
            out.append((row, h, rh))
            h += rh + 3
        return out, h + 8

    def show_rows(self, rows, anchor: QRect, accent):
        self.hide_timer.stop()
        self.rows, self.accent = rows, QColor(accent)
        self.W = 470.0 if any(r[0] == "body" for r in rows) else Card.W
        self.layout_rows, h = self._measure()
        w, sh = self.W, self.SH
        self.resize(int(w + 2 * sh), int(h + 2 * sh))
        screen = QGuiApplication.screenAt(anchor.center()) or QGuiApplication.primaryScreen()
        geo = screen.availableGeometry()
        x = anchor.center().x() - 30 - sh
        y = anchor.bottom() + 8 - sh
        if y + self.height() > geo.bottom():
            y = anchor.top() - 8 - self.height() + sh
        x = max(geo.left() - sh, min(x, geo.right() - self.width() + sh))
        self.move(int(x), int(y))
        self.update()
        if not self.isVisible():
            self.show()

    def hide_soon(self):
        if self.isVisible() and not self.hide_timer.isActive():
            self.hide_timer.start()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        sh = self.SH
        card = QRectF(sh, sh, self.width() - 2 * sh, self.height() - 2 * sh)
        for i in range(int(sh), 0, -1):  # soft shadow
            a = 0.22 * (1 - i / sh) ** 2
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(0, 0, 0, int(255 * a)))
            p.drawRoundedRect(card.adjusted(-i, -i + 3, i, i + 3), 10 + i, 10 + i)
        p.setBrush(QColor(17, 20, 28, 246))
        p.setPen(QPen(QColor(255, 255, 255, 30), 1))
        p.drawRoundedRect(card, 10, 10)
        bar = QPainterPath()
        bar.addRoundedRect(QRectF(card.left() + 1, card.top() + 12, 3, card.height() - 24), 1.5, 1.5)
        p.fillPath(bar, self.accent)

        left, inner = card.left() + 16, card.width() - 30
        for row, y, rh in self.layout_rows:
            y += card.top()
            kind = row[0]
            if kind == "chips":
                x = left
                for text, fg, bg in row[1]:
                    fm = QFontMetricsF(self.f_chip)
                    cw = fm.horizontalAdvance(text) + 14
                    r = QRectF(x, y + 1, cw, 18)
                    p.setPen(Qt.PenStyle.NoPen)
                    p.setBrush(QColor(bg))
                    p.drawRoundedRect(r, 9, 9)
                    p.setPen(QColor(fg))
                    p.setFont(self.f_chip)
                    p.drawText(r, int(Qt.AlignmentFlag.AlignCenter.value), text)
                    x += cw + 6
                if len(row) > 2 and row[2]:
                    p.setFont(self.f_hint)
                    p.setPen(MUTED)
                    p.drawText(QRectF(x, y, left + inner - x, 20),
                               int((Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter).value), row[2])
            elif kind == "title":
                p.setFont(self.f_title)
                p.setPen(TEXT)
                fm = QFontMetricsF(self.f_title)
                text = row[1]
                if fm.boundingRect(QRectF(0, 0, inner, 1000), int(Qt.TextFlag.TextWordWrap.value), text).height() > rh:
                    while len(text) > 10 and fm.boundingRect(QRectF(0, 0, inner, 1000),
                                                             int(Qt.TextFlag.TextWordWrap.value), text + "…").height() > rh:
                        text = text[:-4]
                    text += "…"
                p.drawText(QRectF(left, y, inner, rh),
                           int((Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop).value) | int(Qt.TextFlag.TextWordWrap.value),
                           text)
            elif kind == "text":
                p.setFont(self.f_text)
                p.setPen(QColor(row[2]) if len(row) > 2 and row[2] else QColor(220, 224, 233))
                text = QFontMetricsF(self.f_text).elidedText(row[1], Qt.TextElideMode.ElideRight, inner)
                p.drawText(QRectF(left, y, inner, rh), int(Qt.AlignmentFlag.AlignVCenter.value), text)
            elif kind == "who":
                people, text, color = row[1][:4], row[2], row[3]
                s, step = self.AV, self.AV - 5
                for i, (name, email) in enumerate(people):
                    self.draw_avatar(p, QRectF(left + i * step, y + (rh - s) / 2, s, s), name, email)
                tx = left + (len(people) - 1) * step + s + 7
                p.setFont(self.f_text)
                p.setPen(QColor(color) if color else QColor(220, 224, 233))
                text = QFontMetricsF(self.f_text).elidedText(text, Qt.TextElideMode.ElideRight, left + inner - tx)
                p.drawText(QRectF(tx, y, left + inner - tx, rh), int(Qt.AlignmentFlag.AlignVCenter.value), text)
            elif kind == "list":
                p.setFont(self.f_text)
                fm = QFontMetricsF(self.f_text)
                ly = y
                for item in row[1]:
                    color = QColor(200, 205, 216) if not item.startswith("+") else MUTED
                    p.setPen(color)
                    bullet = "" if item.startswith("+") else "•  "
                    p.drawText(QRectF(left, ly, inner, fm.lineSpacing()), int(Qt.AlignmentFlag.AlignVCenter.value),
                               fm.elidedText(bullet + item, Qt.TextElideMode.ElideRight, inner))
                    ly += fm.lineSpacing() + 1
            elif kind == "body":
                p.setFont(self.f_text)
                p.setPen(QColor(214, 219, 229))
                p.save()
                p.setClipRect(QRectF(left, y, inner, rh))
                p.drawText(QRectF(left, y, inner, 4000),
                           int((Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop).value) | int(Qt.TextFlag.TextWordWrap.value),
                           row[1])
                p.restore()
            elif kind == "hint":
                p.setPen(QPen(QColor(255, 255, 255, 22), 1))
                p.drawLine(QPointF(left, y + 3), QPointF(left + inner, y + 3))
                p.setFont(self.f_hint)
                p.setPen(FAINT)
                p.drawText(QRectF(left, y + 7, inner, rh - 7), int(Qt.AlignmentFlag.AlignVCenter.value),
                           QFontMetricsF(self.f_hint).elidedText(row[1], Qt.TextElideMode.ElideRight, inner))

    def draw_avatar(self, p: QPainter, r: QRectF, name: str, email: str):
        """GitHub profile picture in a circle, or the author's initials when there is none."""
        img = self.avatar(email) if self.avatar else None
        p.save()
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        if img is not None:
            clip = QPainterPath()
            clip.addEllipse(r)
            p.setClipPath(clip)
            p.drawImage(r, img)
            p.setClipping(False)
        else:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(PALETTE[sum(map(ord, name)) % len(PALETTE)]))
            p.drawEllipse(r)
            parts = name.split()
            letters = (parts[0][:1] + (parts[-1][:1] if len(parts) > 1 else "")).upper() if parts else "?"
            p.setPen(INK)
            p.setFont(self.f_avatar)
            p.drawText(r, int(Qt.AlignmentFlag.AlignCenter.value), letters)
        p.setPen(QPen(QColor(17, 20, 28), 1.5))   # ring in the card colour: separates stacked avatars
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawEllipse(r)
        p.restore()


# ---------------------------------------------------------------- the widget

class Edge:
    __slots__ = ("path", "color", "segs", "straight", "bounds")

    def __init__(self, path, color, segs, straight):
        self.path, self.color, self.segs, self.straight = path, color, segs, straight
        self.bounds = path.boundingRect().adjusted(-4, -4, 4, 4)  # straight lines have zero height


def edge_path(x1, y1, x2, y2, turn_at_start: bool) -> QPainterPath:
    p = QPainterPath(QPointF(x1, y1))
    if abs(y2 - y1) < 0.5:
        p.lineTo(x2, y2)
        return p
    s = 1 if y2 > y1 else -1
    r = min(COL / 2, abs(y2 - y1) / 2)
    xv = x1 + COL / 2 if turn_at_start else x2 - COL / 2
    k = 0.5523 * r
    p.lineTo(xv - r, y1)
    p.cubicTo(xv - r + k, y1, xv, y1 + s * (r - k), xv, y1 + s * r)
    p.lineTo(xv, y2 - s * r)
    p.cubicTo(xv, y2 - s * (r - k), xv + r - k, y2, xv + r, y2)
    p.lineTo(x2, y2)
    return p


# ---------------------------------------------------------------- frosted backdrop

class BIH(ctypes.Structure):
    _fields_ = [("biSize", wt.DWORD), ("biWidth", ctypes.c_long), ("biHeight", ctypes.c_long),
                ("biPlanes", wt.WORD), ("biBitCount", wt.WORD), ("biCompression", wt.DWORD),
                ("biSizeImage", wt.DWORD), ("biXPelsPerMeter", ctypes.c_long), ("biYPelsPerMeter", ctypes.c_long),
                ("biClrUsed", wt.DWORD), ("biClrImportant", wt.DWORD)]


class BITMAPINFO(ctypes.Structure):
    # room for colour masks / a palette after the header, in case a driver writes them
    _fields_ = [("bmiHeader", BIH), ("bmiColors", wt.DWORD * 256)]


def window_rect(hwnd) -> QRect:
    """A window's rectangle in physical screen pixels."""
    r = wt.RECT()
    user32.GetWindowRect(hwnd, ctypes.byref(r))
    return QRect(r.left, r.top, r.right - r.left, r.bottom - r.top)


def grab_desktop():
    """The desktop as it looks without any window on it (wallpaper and icons) for every monitor, and its
    top-left in physical pixels. PrintWindow on Progman renders it from DWM: no flicker, ~70 ms for 2 screens."""
    progman = user32.FindWindowW("Progman", None)
    if not progman:
        return None
    rect = window_rect(progman)
    w, h = rect.width(), rect.height()
    if w <= 0 or h <= 0:
        return None
    sdc = user32.GetDC(None)
    mdc = gdi32.CreateCompatibleDC(sdc)
    bmp = gdi32.CreateCompatibleBitmap(sdc, w, h)
    old = gdi32.SelectObject(mdc, bmp)
    try:
        if not user32.PrintWindow(progman, mdc, PW_RENDERFULLCONTENT):
            return None
        bi = BITMAPINFO()
        bi.bmiHeader = BIH(ctypes.sizeof(BIH), w, -h, 1, 32, 0, 0, 0, 0, 0, 0)   # top-down 32-bit
        buf = ctypes.create_string_buffer(w * h * 4)
        if gdi32.GetDIBits(mdc, bmp, 0, h, buf, ctypes.byref(bi), 0) != h:
            return None
        raw = buf.raw                       # kept alive until the copy is done
        img = QImage(raw, w, h, w * 4, QImage.Format.Format_RGB32).copy()
        return img, rect.topLeft()
    finally:
        gdi32.SelectObject(mdc, old)
        gdi32.DeleteObject(bmp)
        gdi32.DeleteDC(mdc)
        user32.ReleaseDC(None, sdc)


def blur_image(img: QImage, radius: float) -> QImage:
    """Gaussian-like blur (Qt's QGraphicsBlurEffect). The edges are extended first so they don't go dark."""
    pad = int(radius * 2) + 2
    w, h = img.width(), img.height()
    src = QImage(w + 2 * pad, h + 2 * pad, QImage.Format.Format_RGB32)
    p = QPainter(src)
    p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
    p.drawImage(QRectF(src.rect()), img)          # a stretched copy fills the margin with the edge colours
    p.drawImage(pad, pad, img)
    p.end()
    scene = QGraphicsScene()
    item = scene.addPixmap(QPixmap.fromImage(src))
    fx = QGraphicsBlurEffect()
    fx.setBlurRadius(radius)
    fx.setBlurHints(QGraphicsBlurEffect.BlurHint.QualityHint)
    item.setGraphicsEffect(fx)
    out = QImage(w, h, QImage.Format.Format_RGB32)
    out.fill(0)
    p = QPainter(out)
    scene.render(p, QRectF(0, 0, w, h), QRectF(pad, pad, w, h), Qt.AspectRatioMode.IgnoreAspectRatio)
    p.end()
    return out


class Backdrop:
    """A blurred copy of the desktop behind the widget, for the frosted glass background. On the desktop
    layer only the wallpaper and the icons are ever behind the widget, so this is exactly what it covers."""
    SCALE = 0.5                          # blurred at half resolution: 4x faster and looks the same

    def __init__(self):
        self.img = None                  # QImage of every monitor, blurred, at SCALE
        self.origin = None               # physical position of its top-left pixel
        self.sig = None                  # (thumbnail hash, blur) of the last grab: skip the blur when equal

    def refresh(self, blur_px: float) -> bool:
        """Grab the desktop again; blur it if it changed. True when the image is new."""
        got = grab_desktop()
        if got is None:
            return False
        img, origin = got
        thumb = img.scaled(48, 32, Qt.AspectRatioMode.IgnoreAspectRatio,
                           Qt.TransformationMode.SmoothTransformation).convertToFormat(QImage.Format.Format_RGB32)
        data = bytes(thumb.constBits())
        if sum(data) < len(data) * 3:   # (nearly) black: locked screen or monitors asleep, keep the old one
            return False
        sig = (hashlib.md5(data).hexdigest(), blur_px, origin.x(), origin.y(), img.width(), img.height())
        if sig == self.sig and self.img is not None:
            return False
        s = self.SCALE
        canvas = QImage(max(1, round(img.width() * s)), max(1, round(img.height() * s)), QImage.Format.Format_RGB32)
        canvas.fill(0)
        p = QPainter(canvas)
        for scr in QGuiApplication.screens():      # one monitor at a time: no blur across their seams
            g, dpr = scr.geometry(), scr.devicePixelRatio()
            phys = QRect(g.x(), g.y(), round(g.width() * dpr), round(g.height() * dpr))
            part = img.copy(phys.translated(-origin.x(), -origin.y()))
            if part.isNull() or part.width() < 4 or part.height() < 4:
                continue
            small = part.scaled(max(1, round(part.width() * s)), max(1, round(part.height() * s)),
                                Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation)
            p.drawImage(round((phys.x() - origin.x()) * s), round((phys.y() - origin.y()) * s),
                        blur_image(small, blur_px * s))
        p.end()
        self.img, self.origin, self.sig = canvas, origin, sig
        return True

    def source(self, win: QRect) -> QRectF | None:
        """Where a window (physical rect) sits in the blurred image."""
        if self.img is None:
            return None
        s = self.SCALE
        return QRectF((win.x() - self.origin.x()) * s, (win.y() - self.origin.y()) * s, win.width() * s,
                      win.height() * s)


def noise_tile(size: int = 96) -> QImage:
    """Fine grain, like Windows' acrylic: it keeps the blur from looking like a flat smudge."""
    import random
    rnd = random.Random(7)
    data = bytes(rnd.randint(96, 160) for _ in range(size * size))
    return QImage(data, size, size, size, QImage.Format.Format_Grayscale8).copy()


class Widget(QWidget):
    def __init__(self, cfg, state):
        super().__init__(None)
        self.cfg, self.state = cfg, state
        self.setWindowTitle(f"{APP_NAME} · {cfg['title']}")
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setMouseTracking(True)
        self.setWindowFlags(self._flags())
        self._peeking = False
        self._hotkey_hwnd = 0

        self.f_title = font(14, QFont.Weight.DemiBold)
        self.f_meta = font(11.5)
        self.f_label = font(11.5, QFont.Weight.DemiBold)
        self.f_chip = font(9, QFont.Weight.Bold)
        self.f_pill = font(10, QFont.Weight.Bold)
        self.f_axis = font(10.5)
        self.fm_label = QFontMetricsF(self.f_label)
        self.fm_chip = QFontMetricsF(self.f_chip)

        self.raw = None
        self.g = None
        self.prs: dict = {}
        self.activity = None                 # fetch_activity() result
        self.activity_ids: set | None = None # ids seen in the last load (to toast only what is new)
        self.feed_scroll = 0.0
        self.feed_max = 0.0
        self.feed_hits: list = []
        self.copied: dict = {}               # item id -> when its text was copied (check mark for a moment)
        self.hover_target = None             # (segment, sha) a hovered PR item points at in the graph
        self.hover_t0 = 0.0
        self.f_feed = font(11.5)
        self.f_feed_b = font(11.5, QFont.Weight.DemiBold)
        self.f_feed_s = font(10.5)
        if self.state.get("activity_read_until") is None:   # first run: the last 3 days show as new
            self.state["activity_read_until"] = time.time() - 3 * 86400
        self.err = ""
        self.last_sync = 0.0
        self.last_pr = 0.0
        self.syncing = False
        self.nocollapse: set = set()
        self.scroll = 0.0
        self.max_scroll = 0.0
        self.pinned = True
        self.hover = None
        self.focus_seg = None
        self.reveal = 0.0
        self.layer = None
        self.layer_dirty = True
        self.pulses: dict = {}
        self.toast_url = ""
        self.hits: list = []
        self.header_hits: list = []
        self._press = None
        self._resize_edges = 0               # E_* flags while dragging a border
        self._resize_start = None            # (global mouse pos, geometry) at the press
        self.vshift = None                   # fixed height, lanes taller than it: user scroll (Shift+wheel)
        self.vshift_max = 0.0

        self.card = Card()
        self.avatar_imgs: dict = {}      # avatar key -> QImage, or False when there is none (yet)
        self.card.avatar = self.avatar_image
        self.loader = Loader(cfg)
        self.loader.done.connect(self.on_loaded)

        self.scroll_anim = QVariantAnimation(self, duration=220, easingCurve=QEasingCurve.Type.OutCubic)
        self.scroll_anim.valueChanged.connect(self._on_scroll_value)
        self.yoff = 0.0
        self.fit_anim = QVariantAnimation(self, duration=240, easingCurve=QEasingCurve.Type.OutCubic,
                                          startValue=0.0, endValue=1.0)
        self.fit_anim.valueChanged.connect(self._on_fit_value)
        self.scroll_anim.finished.connect(lambda: self.fit(True))
        self.reveal_anim = QVariantAnimation(self, duration=160, easingCurve=QEasingCurve.Type.OutCubic)
        self.reveal_anim.valueChanged.connect(self._on_reveal_value)
        # frosted: the glass gets darker only while the mouse is on the top bar, the handle to drag it by
        self.grip, self._grip_target = 0.0, 0.0
        self.grip_anim = QVariantAnimation(self, duration=180, easingCurve=QEasingCurve.Type.OutCubic)
        self.grip_anim.valueChanged.connect(self._on_grip_value)

        self.poll = QTimer(self, interval=int(cfg["poll_seconds"] * 1000), timeout=lambda: self.refresh(True))
        self.tick = QTimer(self, interval=30_000, timeout=self.update)
        self.idle_return = QTimer(self, singleShot=True, interval=int(cfg["return_to_newest_seconds"] * 1000),
                                  timeout=self._return_to_newest)
        self.pulse_timer = QTimer(self, interval=33, timeout=self._pulse_tick)
        self.save_timer = QTimer(self, singleShot=True, interval=600, timeout=lambda: save_json(STATE_PATH, self.state))
        self.peek_timer = QTimer(self, singleShot=True, timeout=self._end_peek)
        # Monitors come and go (a second screen shows up late after logon, or drops while it sleeps, and Qt
        # then moves the widget to the primary). Once they settle, put it back on your spot for that setup.
        self.state["placements"] = dict(self.state.get("placements") or {})
        self.screens_timer = QTimer(self, singleShot=True, interval=1500, timeout=self._screens_settled)
        # Frosted background: a blurred copy of the desktop behind it, grabbed again when the wallpaper or
        # the monitors change, and every 3 min for slideshows and icons (the blur only reruns on a change)
        self.backdrop = Backdrop()
        self.noise_pm = QPixmap.fromImage(noise_tile())
        self._frost_img, self._frost_key = None, None
        self.backdrop_timer = QTimer(self, interval=180_000, timeout=self.refresh_backdrop)
        self.backdrop_timer.start()
        QTimer.singleShot(400, self.refresh_backdrop)
        app = QGuiApplication.instance()
        app.screenAdded.connect(self._screen_added)
        app.screenRemoved.connect(lambda s: self._screens_changed("removed", s))
        app.primaryScreenChanged.connect(lambda s: self._screens_changed("new primary", s))
        for s in QGuiApplication.screens():
            s.geometryChanged.connect(lambda _r, s=s: self._screens_changed("moved", s))

        self.tray = QSystemTrayIcon(self._icon(), self)
        self.tray_menu = QMenu()
        self._style_menu(self.tray_menu)
        self.tray_menu.aboutToShow.connect(lambda: self.fill_menu(self.tray_menu, None))
        self.tray.setContextMenu(self.tray_menu)
        self.tray.activated.connect(self._tray_activated)
        self.tray.messageClicked.connect(self._toast_clicked)
        self.tray.setToolTip(f"{APP_NAME} · {self.cfg['title']}")
        self.tray.show()

        self.resize(max(MIN_W, int(state.get("width") or 820)),
                    max(self.min_height(), int(state.get("height") or HEADER + 4 + 3 * LANE + AXIS + 8)))
        self._place(True)

    # ---------------------------------------------------------- window plumbing
    def _flags(self):
        f = Qt.WindowType.FramelessWindowHint | Qt.WindowType.Tool | Qt.WindowType.NoDropShadowWindowHint
        if self.state["layer"] == "top":
            f |= Qt.WindowType.WindowStaysOnTopHint
        return f

    def _header_screen(self, x, y):
        """The monitor under the widget's header (None: the header would be off every screen)."""
        return QGuiApplication.screenAt(QRect(int(x), int(y), self.width(), 40).center())

    def _place(self, initial: bool):
        """Put the widget on your spot for the monitors connected now: the spot saved for this set of
        monitors, else where you last dragged it (if that is on a screen now), else a primary corner."""
        ids = screen_ids()
        key = layout_key(ids)
        p = self.state["placements"].get(key)
        x, y = self.state.get("x"), self.state.get("y")
        if p and p.get("screen") in ids:
            s = ids[p["screen"]]
            x, y = s.geometry().x() + int(p["dx"]), s.geometry().y() + int(p["dy"])
            if self._header_screen(x, y) is None:    # e.g. the monitor got a lower resolution
                a = s.availableGeometry()
                x = max(a.left(), min(x, a.right() + 1 - self.width()))
                y = max(a.top(), min(y, a.bottom() + 1 - self.height()))
            why = "your spot for these monitors"
        elif x is not None and y is not None and self._header_screen(x, y):
            why = "where you last put it"
        elif not initial and self._header_screen(self.x(), self.y()):
            return                                    # nothing saved for these monitors: stay put
        else:
            geo = QGuiApplication.primaryScreen().availableGeometry()
            x, y = geo.right() - self.width() - 28, geo.top() + 28
            why = "default corner"
        if initial or (x, y) != (self.x(), self.y()):
            self.move(int(x), int(y))
            log(f"placed at {x},{y} ({why}); monitors: {key}")

    def _remember_place(self):
        """After you drag or resize it: keep this spot for the monitors connected now (see _place)."""
        ids = screen_ids()
        s = self._header_screen(self.x(), self.y()) or self.screen()
        sid = next((k for k, v in ids.items() if v is s), None)
        self.state["x"], self.state["y"] = self.x(), self.y()
        if sid:
            geo = s.geometry()
            self.state["placements"][layout_key(ids)] = {"screen": sid, "dx": self.x() - geo.x(),
                                                         "dy": self.y() - geo.y()}
        self._save()

    def _screen_added(self, s):
        s.geometryChanged.connect(lambda _r, s=s: self._screens_changed("moved", s))
        self._screens_changed("added", s)

    def _screens_changed(self, what, s):
        log(f"monitor {what}: {s.name()}")
        self.screens_timer.start()                    # monitors flap a few times: wait until they settle

    def _screens_settled(self):
        self._place(False)
        self.refresh_backdrop()

    def refresh_backdrop(self):
        if self.state["background"] != "frosted":
            return
        t0 = time.perf_counter()
        try:
            changed = self.backdrop.refresh(float(self.state.get("blur_px") or 10))
        except Exception:
            log("backdrop: " + traceback.format_exc())
            return
        if changed:
            log(f"backdrop: desktop grabbed and blurred in {(time.perf_counter() - t0) * 1000:.0f} ms")
            self.update()

    def apply_layer(self):
        hwnd = int(self.winId())
        owner = user32.FindWindowW("Progman", None) if self.state["layer"] == "desktop" else None
        user32.SetWindowLongPtrW(hwnd, GWLP_HWNDPARENT, int(owner or 0))
        if self.state["layer"] == "desktop" and not self._peeking:
            user32.SetWindowPos(hwnd, HWND_BOTTOM, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE)
        if self._hotkey_hwnd != hwnd:
            if self._hotkey_hwnd:
                user32.UnregisterHotKey(self._hotkey_hwnd, HOTKEY_ID)
            ok = user32.RegisterHotKey(hwnd, HOTKEY_ID, MOD_CONTROL | MOD_ALT | MOD_NOREPEAT, HOTKEY_VK)
            self._hotkey_hwnd = hwnd if ok else 0
            if not ok:
                log(f"hotkey {HOTKEY_TEXT} is taken by another app")

    def peek(self, seconds: float = 8.0):
        """Show the widget above every window for a moment, without taking focus."""
        if not self.isVisible():
            self.show()
            self.apply_layer()
        if self.state["layer"] == "top":
            return
        self._peeking = True
        hwnd = int(self.winId())
        # While owned by the desktop (Progman) Windows often ignores HWND_TOPMOST although SetWindowPos
        # succeeds, so drop the owner for the peek (_end_peek -> apply_layer gives it back) and check.
        user32.SetWindowLongPtrW(hwnd, GWLP_HWNDPARENT, 0)
        for _ in range(3):
            user32.SetWindowPos(hwnd, HWND_TOPMOST, 0, 0, 0, 0,
                                SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE | SWP_SHOWWINDOW)
            if user32.GetWindowLongW(hwnd, GWL_EXSTYLE) & WS_EX_TOPMOST:
                break
        else:
            log("peek: Windows kept the widget below the other windows")
        self.peek_timer.start(int(seconds * 1000))

    def _end_peek(self):
        if self.underMouse() or self.card.isVisible():
            self.peek_timer.start(1500)
            return
        self._peeking = False
        user32.SetWindowPos(int(self.winId()), HWND_NOTOPMOST, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE)
        self.apply_layer()

    def _toast_clicked(self):
        self.peek(12)
        if self.toast_url:
            open_url(self.toast_url)

    def handle_command(self, cmd: str):
        cmd = cmd.strip().lower() or "peek"
        if cmd == "peek":
            self.peek()
        elif cmd == "refresh":
            self.refresh(True, True)
        elif cmd == "quit":
            self.quit()
        elif cmd == "selftest":
            self.selftest()
        elif cmd == "reload":
            self.reload()
        elif cmd == "place":                # back to your spot for the monitors connected now
            self._place(False)

    def reload(self):
        """Re-read config.json (e.g. after --repo or "Change repository...") and start over on its repo."""
        cfg = load_json(CONFIG_PATH, DEFAULT_CONFIG)
        if not resolve_repo(cfg):
            return
        if cfg["repo_url"] != self.state.get("repo"):
            self.state.update(known={}, colors={}, repo=cfg["repo_url"])
            self.raw, self.prs = None, {}
            self.nocollapse.clear()
            self.pulses.clear()
            self._save()
        self.cfg.clear()
        self.cfg.update(cfg)            # the loader shares this dict
        self.setWindowTitle(f"{APP_NAME} · {cfg['title']}")
        self.tray.setToolTip(f"{APP_NAME} · {cfg['title']}")
        log(f"reload: {cfg['repo_url']}")
        self.refresh(True, True)
        self.update()

    def change_repo(self):
        self.card.hide()
        spec = ask_repo(self.cfg.get("repo") or self.cfg.get("github_slug") or self.cfg.get("repo_url"))
        if spec:
            set_repo(spec)
            self.reload()

    def selftest(self):
        """Synthetic hover/scroll/expand inside the running widget (no real mouse); results in the log."""
        from PySide6.QtCore import QEvent, QPoint
        from PySide6.QtGui import QMouseEvent, QWheelEvent
        out = []

        def move(pt):
            ev = QMouseEvent(QEvent.Type.MouseMove, QPointF(pt), QPointF(self.mapToGlobal(pt.toPoint())),
                             Qt.MouseButton.NoButton, Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier)
            QApplication.sendEvent(self, ev)
            QApplication.processEvents()

        def view(pt):
            return QPointF(pt.x() - self.scroll, pt.y() - self.yoff)

        try:
            self.peek(20)
            tip = max((b for b in self.g.branches.values() if b.name != self.g.main), key=lambda b: b.ctime)
            pt = self._node_pt(tip.sha)
            move(view(pt))
            out.append(f"hover commit {tip.sha[:7]}: hover={self.hover and self.hover[0]} card={self.card.isVisible()} "
                       f"card_at={self.card.pos().x()},{self.card.pos().y()} size={self.card.width()}x{self.card.height()}")
            self.grab().save(os.path.join(DATA, "selftest-widget.png"))
            self.card.grab().save(os.path.join(DATA, "selftest-card.png"))
            lab = next(l for l in self.labels if l["sha"] == tip.sha)
            move(view(lab["parts"][0][1].center()))
            out.append(f"hover label: hover={self.hover and self.hover[0]} {self.hover and self.hover[2]}")
            self.card.grab().save(os.path.join(DATA, "selftest-card-label.png"))
            move(QPointF(self.width() * 0.4, HEADER / 2))           # the top bar's empty middle
            t0 = time.time()
            while time.time() - t0 < 0.4:
                QApplication.processEvents()
            on_bar = (self._grip_target, round(self.grip, 2), self.cursor().shape().name)
            self.grab().save(os.path.join(DATA, "selftest-topbar.png"))
            move(QPointF(self.width() * 0.4, self.height() * 0.6))  # over the graph
            t0 = time.time()
            while time.time() - t0 < 0.4:
                QApplication.processEvents()
            out.append(f"top bar tint: on the bar {on_bar}, over the graph "
                       f"{(self._grip_target, round(self.grip, 2))}")
            move(QPointF(self.width() / 2, HEADER + 4 + 2))
            before, h_before = self.scroll, self.height()
            wheel = QWheelEvent(QPointF(200, 120), QPointF(self.mapToGlobal(QPoint(200, 120))), QPoint(0, 0),
                                QPoint(0, 360), Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier,
                                Qt.ScrollPhase.NoScrollPhase, False)
            QApplication.sendEvent(self, wheel)
            t0 = time.time()
            while time.time() - t0 < 0.8:
                QApplication.processEvents()
            out.append(f"wheel: scroll {before:.0f} -> {self.scroll:.0f}, height {h_before} -> {self.height()}, "
                       f"lanes {self.vmin}..{self.vmax}")
            self.grab().save(os.path.join(DATA, "selftest-scrolled.png"))
            self.scroll_to(self.max_scroll, animate=False)
            pill = next(n for n in reversed(self.nodes) if n["kind"] == "pill")
            cols = len(self.g.columns)
            self.click(("pill", pill["pill"], pill["rect"], pill["seg"]), Qt.KeyboardModifier.NoModifier)
            out.append(f"expand pill +{len(pill['pill'].shas)}: columns {cols} -> {len(self.g.columns)}")
            self.nocollapse.clear()
            self.rebuild()
            m = QMenu()
            self.fill_menu(m, None)
            out.append(f"menu actions: {len(m.actions())}; hotkey registered: {bool(self._hotkey_hwnd)}")
            self.set_hover(None)
        except Exception:
            out.append("FAILED " + traceback.format_exc())
        for line in out:
            log("selftest " + line)

    def set_layer(self, mode):
        self.state["layer"] = mode
        self._save()
        if self._hotkey_hwnd:
            user32.UnregisterHotKey(self._hotkey_hwnd, HOTKEY_ID)
            self._hotkey_hwnd = 0
        pos = self.pos()
        self.setWindowFlags(self._flags())
        self.move(pos)
        self.show()
        self.apply_layer()

    def nativeEvent(self, event_type, message):
        et = event_type.data() if hasattr(event_type, "data") else bytes(event_type)
        if et != b"windows_generic_MSG":
            return False, 0
        msg = wt.MSG.from_address(int(message))
        if msg.message == WM_EXITSIZEMOVE:          # you finished dragging it: that is the spot to keep
            QTimer.singleShot(50, self._remember_place)
            return False, 0
        if msg.message == WM_SETTINGCHANGE and msg.wParam == SPI_SETDESKWALLPAPER:
            QTimer.singleShot(1500, self.refresh_backdrop)   # after the wallpaper's fade-in
            return False, 0
        if msg.message == WM_HOTKEY and msg.wParam == HOTKEY_ID:
            if self._peeking:
                self.peek_timer.stop()
                self._end_peek()
            else:
                self.peek(10)
            return True, 0
        if self.state["layer"] == "desktop":
            if msg.message == WM_WINDOWPOSCHANGING and not self._peeking:
                wp = WINDOWPOS.from_address(msg.lParam)
                if not wp.flags & SWP_NOZORDER:
                    wp.hwndInsertAfter = HWND_BOTTOM
            elif msg.message == WM_MOUSEACTIVATE:
                return True, MA_NOACTIVATE
        return False, 0

    def _save(self):
        self.save_timer.start()

    def moveEvent(self, e):
        # Not saved here: Windows and Qt also move it (a monitor that drops out), and that must not
        # replace your spot. Your own drags and resizes save it (WM_EXITSIZEMOVE, mouseReleaseEvent).
        self.card.hide()
        if self.state["background"] == "frosted":
            self.update()                             # the blurred desktop slides along under it

    def _icon(self, size: int = 64) -> QIcon:
        pm = QPixmap(size, size)
        pm.fill(Qt.GlobalColor.transparent)
        p = QPainter(pm)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.scale(size / 64, size / 64)
        p.setPen(QPen(QColor(MAIN_COLOR), 6, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        p.drawLine(10, 46, 54, 46)
        p.setPen(QPen(QColor(PALETTE[0]), 6, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        path = edge_path(16, 46, 50, 18, True)
        p.drawPath(path)
        for (x, y, c) in ((14, 46, MAIN_COLOR), (50, 46, MAIN_COLOR), (34, 18, PALETTE[0]), (52, 18, PALETTE[0])):
            p.setPen(QPen(INK, 3))
            p.setBrush(QColor(c))
            p.drawEllipse(QPointF(x, y), 7.5, 7.5)
        p.end()
        return QIcon(pm)

    # ---------------------------------------------------------- data
    def refresh(self, fetch=True, prs=None):
        if prs is None:
            prs = time.time() - self.last_pr >= self.cfg["pr_poll_seconds"]
        if fetch:
            self.syncing = True
        self.loader.start(fetch, prs)
        self.update()

    def on_loaded(self, raw, prs, err, fetched):
        if fetched:
            self.syncing = False
        self.loader.finished()
        if prs is not None:   # an avatar pass ran with the PR list: look again for missing pictures
            self.avatar_imgs = {k: v for k, v in self.avatar_imgs.items() if v}
        if prs is not None:
            self.prs = prs
            self.last_pr = time.time()
            if self.loader.activity is not None:
                self._on_activity(self.loader.activity)
        if raw:
            if fetched and not err:
                self.last_sync = time.time()
                self.err = ""
            elif err:
                self.err = err
            self._detect(self.raw, raw, fetched)
            self.raw = raw
            self.rebuild()
        elif err:
            self.err = err
        self.tray.setToolTip(f"{self.cfg['title']} branches · {self._status_text()}")
        self.update()

    def _detect(self, old, new, fetched):
        commits, branches, main = new
        known = self.state["known"]
        first = not known
        now = time.time()
        fresh = []
        for name in branches:
            if name not in known:
                known[name] = 0 if first else now
                if not first:
                    fresh.append(name)
        for name in list(known):
            if name not in branches:
                del known[name]
        self._save()
        if fresh:
            by = {c.sha: c for c in commits}
            for name in fresh:
                b = branches[name]
                self.pulses[b.sha] = now
                c = by.get(b.sha)
                log(f"new branch {name} at {b.sha[:7]}")
                if self.state["notify_branches"]:
                    who = f"{c.author} · {c.subject}" if c else ""
                    self.toast_url = f"https://github.com/{self.cfg['github_slug']}/tree/{name}"
                    self.tray.showMessage(f"New branch in {self.cfg['title']}", f"{name}\n{who}", self._icon(), 10_000)
            self.pulse_timer.start()
            if self.state["peek_on_new"]:
                self.peek(12)
        if old and self.state["notify_commits"]:
            seen = {c.sha for c in old[0]}
            added = [c for c in commits if c.sha not in seen]
            if added and not fresh:
                c = added[-1]
                names = [n for n, b in branches.items() if b.sha == c.sha]
                where = names[0] if names else "?"
                self.toast_url = f"https://github.com/{self.cfg['github_slug']}/commit/{c.sha}"
                more = f" (+{len(added) - 1} more)" if len(added) > 1 else ""
                self.tray.showMessage(f"New commit on {where}{more}", f"{c.subject}\n{c.author}", self._icon(), 8000)

    def is_new(self, name) -> bool:
        t = self.state["known"].get(name, 0)
        return bool(t) and time.time() - t < self.cfg["new_badge_hours"] * 3600

    def label_widths(self, names) -> list[float]:
        out = []
        for n in names:
            w = 16 + self.fm_label.horizontalAdvance(n)
            if self.is_new(n):
                w += self.fm_chip.horizontalAdvance("NEW") + 12 + 5
            pr = self.prs.get(n)
            if pr and n != (self.raw[2] if self.raw else "main"):
                w += self.fm_chip.horizontalAdvance(f"#{pr['number']}") + 12 + 5
            out.append(w)
        return out

    def label_cols(self, names) -> int:
        total = 12 + sum(self.label_widths(names)) + 4 * (len(names) - 1)
        return int(math.ceil(total / COL)) + 1

    def rebuild(self):
        if not self.raw:
            return
        commits, branches, main = self.raw
        fresh = [gg.Commit(c.sha, c.parents, c.author, c.email, c.atime, c.ctime, c.subject) for c in commits]
        self.g = gg.build(fresh, branches, main, collapse_min=3, label_cols=self.label_cols,
                          nocollapse=self.nocollapse, trunks=tuple(self.cfg["trunk_branches"]),
                          truncated=len(commits) >= self.cfg["max_commits"],
                          colors=self.state.get("colors"), ncolors=len(PALETTE))
        if self.g.colors != self.state.get("colors"):
            self.state["colors"] = self.g.colors
            self._save()
        self._layout()

    # ---------------------------------------------------------- geometry
    def cx(self, col) -> float:
        return PAD + 12 + col * COL

    def ly(self, lane) -> float:
        return self.graph_top + (self.lane_max - lane) * LANE + LANE / 2

    def xcol(self, sha) -> int:
        c = self.g.commits[sha]
        return c.x if c.x >= 0 else self.pill_of[sha].x

    def seg_color(self, seg_id) -> QColor:
        seg = self.g.segments[seg_id]
        if seg.kind == "main":
            return QColor(MAIN_COLOR)
        return QColor(PALETTE[(max(seg.color, 1) - 1) % len(PALETTE)])

    def _layout(self):
        g = self.g
        self.lane_min, self.lane_max = g.lanes
        self.graph_top = HEADER + 4
        self.pill_of = {s: p for p in g.pills for s in p.shas}
        colors = {s.id: self.seg_color(s.id) for s in g.segments}
        self.colors = colors

        # labels first (merge edges route around them)
        self.labels = []
        label_right = {}
        flag_lane = dict(g.flags)
        for sha, names in g.tips.items():
            c = g.commits[sha]
            if c.x < 0:
                continue
            names = sorted(names, key=lambda n: (n != g.main, n))
            widths = self.label_widths(names)
            x, y = self.cx(c.x), self.ly(g.segments[c.seg].lane)
            if sha in flag_lane:
                ly, lx = self.ly(flag_lane[sha]), x + 10
            else:
                ly, lx = y, x + 12
            parts = []
            for n, w in zip(names, widths):
                parts.append((n, QRectF(lx, ly - 9.5, w, 19)))
                lx += w + 4
            self.labels.append({"sha": sha, "seg": c.seg, "parts": parts, "flag": sha in flag_lane,
                                "node": QPointF(x, y), "y": ly})
            label_right[sha] = lx

        edges = []
        seen = set()
        for c in g.commits.values():
            for idx, p in enumerate(c.parents):
                if p not in g.commits:
                    continue
                xp, xc = self.xcol(p), self.xcol(c.sha)
                if xp == xc:
                    continue
                sp, sc = g.commits[p].seg, c.seg
                lp, lc = g.segments[sp].lane, g.segments[sc].lane
                key = (xp, lp, xc, lc, idx > 0)
                if key in seen:
                    continue
                seen.add(key)
                turn_start = idx == 0
                if idx > 0 and lp != lc and p in label_right and self.cx(xc) - COL / 2 < label_right[p] + 4:
                    turn_start = True  # the label sits on the parent's lane: drop down right away
                owner = sc if idx == 0 else sp
                path = edge_path(self.cx(xp), self.ly(lp), self.cx(xc), self.ly(lc), turn_start)
                edges.append(Edge(path, colors[owner], {sp, sc}, lp == lc))
        # history cut off on the left: lines run to the edge
        for seg in g.segments:
            first = g.commits[seg.commits[0]]
            if seg.base is None and first.parents:
                y = self.ly(seg.lane)
                path = QPainterPath(QPointF(-400, y))
                path.lineTo(self.cx(self.xcol(first.sha)), y)
                edges.append(Edge(path, colors[seg.id], {seg.id}, True))
        edges.sort(key=lambda e: e.straight)  # curves under the lanes' own lines
        self.edges = edges

        # nodes and pills
        self.nodes = []
        for col, item in enumerate(g.columns):
            if isinstance(item, gg.Pill):
                x, y = self.cx(col), self.ly(g.segments[item.seg].lane)
                text = f"+{len(item.shas)}"
                w = max(24.0, QFontMetricsF(self.f_pill).horizontalAdvance(text) + 12)
                self.nodes.append({"kind": "pill", "pill": item, "seg": item.seg, "pt": QPointF(x, y),
                                   "rect": QRectF(x - w / 2, y - 8, w, 16), "text": text})
            else:
                kind = "tip" if item.sha in g.tips else ("merge" if len(item.parents) > 1 else "commit")
                self.nodes.append({"kind": kind, "sha": item.sha, "seg": item.seg,
                                   "pt": QPointF(self.cx(col), self.ly(g.segments[item.seg].lane))})

        # day axis
        self.days = []
        last_day = None
        today = dt.date.today()
        for col, item in enumerate(g.columns):
            sha = item.shas[-1] if isinstance(item, gg.Pill) else item.sha
            d = dt.date.fromtimestamp(g.commits[sha].ctime)
            if d != last_day:
                if d == today:
                    text = "today"
                elif d == today - dt.timedelta(days=1):
                    text = "yesterday"
                else:
                    text = f"{d.day} {d:%b}"
                self.days.append((self.cx(col) - COL / 2, text, d == today, last_day is not None))
                last_day = d

        right = self.cx(len(g.columns) - 1) + COL
        for lab in self.labels:
            right = max(right, lab["parts"][-1][1].right() + 8)
        self.content_w = right + PAD

        # where each lane has something drawn (x ranges), to fit the height to what is on screen
        ext: dict = {0: [(-1e9, 1e9)]}
        for seg in g.segments:
            ext.setdefault(seg.lane, []).append((self.cx(seg.start) - COL, self.cx(seg.end) + COL))
        for lab in self.labels:
            lane = dict(g.flags).get(lab["sha"])
            if lane is not None:
                ext.setdefault(lane, []).append((lab["node"].x() - 4, lab["parts"][-1][1].right() + 4))
        self.lane_ext = ext
        first = not hasattr(self, "vmin")
        self._update_scroll_range(keep_pinned=True)
        self.fit(animate=not first)
        self.layer_dirty = True
        self.update()

    def _update_scroll_range(self, keep_pinned=False):
        if not self.g:
            return
        self.max_scroll = max(0.0, self.content_w - self.view_w())
        if keep_pinned and self.pinned:
            self.scroll = self.max_scroll
        self.scroll = max(0.0, min(self.scroll, self.max_scroll))

    def visible_lanes(self, scroll) -> tuple[int, int]:
        x0, x1 = scroll + PAD + 40, scroll + self.view_w() - PAD - 20  # ignore what sits in the fades
        lanes = [l for l, spans in self.lane_ext.items() if any(a < x1 and b > x0 for a, b in spans)]
        return min(lanes + [0]), max(lanes + [0])

    def min_height(self) -> int:
        return int(HEADER + 4 + 2 * LANE + AXIS + 8)

    def _fit_geometry(self, vmin, vmax):
        need = (vmax - vmin + 1) * LANE
        yoff = (self.lane_max - vmax) * LANE
        fixed = self.state.get("height")
        self.vshift_max = 0.0
        if not fixed:                         # auto: the window grows and shrinks with the lanes
            return yoff, self.graph_top + need + AXIS + 8
        avail = fixed - self.graph_top - AXIS - 8
        if need <= avail:                     # room to spare: centre the lanes
            return yoff - (avail - need) / 2, float(fixed)
        self.vshift_max = need - avail        # too tall: main stays in view, Shift+wheel scrolls
        default = vmax * LANE + LANE / 2 - avail / 2
        shift = self.vshift if self.vshift is not None else default
        return yoff + max(0.0, min(self.vshift_max, shift)), float(fixed)

    def fit(self, animate=True, union_with=None, force=False):
        """Fit to the lanes visible at the scroll target: resize (auto height) or re-centre (fixed height)."""
        if not self.g:
            return
        target = self.scroll_anim.endValue() if self.scroll_anim.state() == QVariantAnimation.State.Running else self.scroll
        vmin, vmax = self.visible_lanes(float(target))
        if union_with:
            vmin, vmax = min(vmin, union_with[0]), max(vmax, union_with[1])
        if not force and (vmin, vmax) == (getattr(self, "vmin", None), getattr(self, "vmax", None)):
            return
        if (vmin, vmax) != (getattr(self, "vmin", None), getattr(self, "vmax", None)):
            self.vshift = None
        self.vmin, self.vmax = vmin, vmax
        yoff, height = self._fit_geometry(vmin, vmax)
        self.fit_anim.stop()
        if not animate:
            self.yoff = yoff
            self.resize(self.width(), int(round(height)))
            self.layer_dirty = True
            self.update()
            return
        self._fit_from = (self.yoff, float(self.height()))
        self._fit_to = (yoff, height)
        self.fit_anim.start()

    def _on_fit_value(self, v):
        v = float(v)
        (y0, h0), (y1, h1) = self._fit_from, self._fit_to
        self.yoff = y0 + (y1 - y0) * v
        h = int(round(h0 + (h1 - h0) * v))
        if h != self.height():
            self.resize(self.width(), h)
        self.layer_dirty = True
        self.update()

    # ---------------------------------------------------------- painting
    def _alpha(self, segs) -> float:
        if self.focus_seg is None:
            return 1.0
        return 1.0 if self.focus_seg in segs else DIM

    def render_layer(self):
        dpr = self.devicePixelRatioF()
        W, h = self.width(), self.height()
        w = self.view_w()                      # the graph's part of the widget (the PR column is on its right)
        img = QImage(int(W * dpr), int(h * dpr), QImage.Format.Format_ARGB32_Premultiplied)
        img.setDevicePixelRatio(dpr)
        img.fill(Qt.GlobalColor.transparent)
        self.layer = img
        self.layer_dirty = False
        if not self.g:
            return
        g = self.g
        p = QPainter(img)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        clip = QRectF(PAD, self.graph_top - 6, w - 2 * PAD, h - self.graph_top + 4)
        p.setClipRect(clip)
        p.translate(-self.scroll, 0)
        view = QRectF(self.scroll + PAD - 60, self.yoff - 60, w - 2 * PAD + 120, h + 120)
        bottom = h - AXIS - 6

        # day guides + axis (only scrolled sideways)
        p.setFont(self.f_axis)
        fm = QFontMetricsF(self.f_axis)
        last_right = -1e9
        for x, text, is_today, guide in self.days:
            if x > view.right() or x < view.left() - 120:
                continue
            if guide:
                pen = QPen(QColor(150, 160, 180, 60), 1, Qt.PenStyle.DashLine)
                pen.setDashPattern([2, 4])
                p.setPen(pen)
                p.drawLine(QPointF(x, self.graph_top + 2), QPointF(x, bottom + 4))
            tw = fm.horizontalAdvance(text)
            if x + 4 > last_right + 8:
                r = QRectF(x + 4, bottom + 5, tw + 2, AXIS - 6)
                halo_text(p, r, int(Qt.AlignmentFlag.AlignVCenter.value), text,
                          QColor("#FFD33D") if is_today else QColor(236, 239, 246, 215))
                last_right = x + 4 + tw

        # the graph itself: clipped above the axis, shifted to the lanes on screen
        p.resetTransform()
        p.setClipRect(QRectF(PAD, self.graph_top - 8, w - 2 * PAD, bottom - self.graph_top + 10))
        p.translate(-self.scroll, -self.yoff)

        # edges: dark underlay for light wallpapers, then colour
        for e in self.edges:
            if not e.bounds.intersects(view):
                continue
            p.setPen(QPen(QColor(0, 0, 0, int(80 * self._alpha(e.segs))), 5.2,
                          Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
            p.drawPath(e.path)
        for e in self.edges:
            if not e.bounds.intersects(view):
                continue
            p.setPen(QPen(qc(e.color, self._alpha(e.segs)), 2.6,
                          Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
            p.drawPath(e.path)

        # flag stems
        for lab in self.labels:
            if lab["flag"]:
                a = self._alpha({lab["seg"]})
                pen = QPen(qc(self.colors[lab["seg"]], 0.75 * a), 1.4, Qt.PenStyle.DotLine, Qt.PenCapStyle.RoundCap)
                p.setPen(pen)
                n = lab["node"]
                p.drawLine(QPointF(n.x(), n.y()), QPointF(n.x(), lab["y"]))
                p.drawLine(QPointF(n.x(), lab["y"]), QPointF(n.x() + 10, lab["y"]))

        # nodes
        glow_after = time.time() - self.cfg["recent_glow_hours"] * 3600
        for nd in self.nodes:
            pt = nd["pt"]
            if pt.x() < view.left() or pt.x() > view.right():
                continue
            color = self.colors[nd["seg"]]
            a = self._alpha({nd["seg"]})
            if nd["kind"] == "pill":
                r = nd["rect"]
                p.setPen(QPen(QColor(0, 0, 0, int(90 * a)), 4))
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.drawRoundedRect(r, 8, 8)
                p.setPen(QPen(qc(color, a), 1.6))
                p.setBrush(QColor(15, 18, 26, int(235 * a)))
                p.drawRoundedRect(r, 8, 8)
                p.setFont(self.f_pill)
                p.setPen(qc(color.lighter(125), a))
                p.drawText(r, int(Qt.AlignmentFlag.AlignCenter.value), nd["text"])
                continue
            c = g.commits[nd["sha"]]
            if c.atime >= glow_after:
                grad = QRadialGradient(pt, 15)
                grad.setColorAt(0, qc(color, 0.55 * a))
                grad.setColorAt(1, qc(color, 0))
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(grad)
                p.drawEllipse(pt, 15, 15)
            if nd["kind"] == "tip":
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(qc(color, 0.28 * a))
                p.drawEllipse(pt, R + 5, R + 5)
                p.setPen(QPen(qc(INK, 0.95 * a), 2.2))
                p.setBrush(qc(color, a))
                p.drawEllipse(pt, R + 1.5, R + 1.5)
            elif nd["kind"] == "merge":
                p.setPen(QPen(qc(INK, 0.95 * a), 5))
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.drawEllipse(pt, R - 0.5, R - 0.5)
                p.setPen(QPen(qc(color, a), 2.6))
                p.setBrush(qc(INK, 0.9 * a))
                p.drawEllipse(pt, R - 0.5, R - 0.5)
            else:
                p.setPen(QPen(qc(INK, 0.95 * a), 2.2))
                p.setBrush(qc(color, a))
                p.drawEllipse(pt, R, R)

        # branch labels
        main = g.main
        for lab in self.labels:
            color = self.colors[lab["seg"]]
            a = self._alpha({lab["seg"]})
            for name, r in lab["parts"]:
                if r.right() < view.left() or r.left() > view.right():
                    continue
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QColor(0, 0, 0, int(70 * a)))
                p.drawRoundedRect(r.adjusted(-1, 0, 1, 2), 10, 10)
                p.setBrush(QColor(15, 18, 26, int(228 * a)))
                p.setPen(QPen(qc(color, 0.85 * a), 1.2))
                p.drawRoundedRect(r, 9.5, 9.5)
                x = r.left() + 8
                if self.is_new(name):
                    cw = self.fm_chip.horizontalAdvance("NEW") + 12
                    cr = QRectF(x - 3, r.top() + 3, cw, r.height() - 6)
                    p.setPen(Qt.PenStyle.NoPen)
                    p.setBrush(qc(NEW_BG, a))
                    p.drawRoundedRect(cr, 6.5, 6.5)
                    p.setFont(self.f_chip)
                    p.setPen(qc(INK, a))
                    p.drawText(cr, int(Qt.AlignmentFlag.AlignCenter.value), "NEW")
                    x += cw + 2
                p.setFont(self.f_label)
                p.setPen(qc(TEXT, a))
                tw = self.fm_label.horizontalAdvance(name)
                p.drawText(QRectF(x, r.top(), tw + 2, r.height()), int(Qt.AlignmentFlag.AlignVCenter.value), name)
                x += tw + 5
                pr = self.prs.get(name)
                if pr and name != main:
                    state = "DRAFT" if pr.get("isDraft") and pr["state"] == "OPEN" else pr["state"]
                    text = f"#{pr['number']}"
                    cw = self.fm_chip.horizontalAdvance(text) + 12
                    cr = QRectF(x, r.top() + 3, cw, r.height() - 6)
                    pc = QColor(PR_COLORS.get(state, "#8B949E"))
                    p.setPen(Qt.PenStyle.NoPen)
                    p.setBrush(qc(pc, 0.30 * a))
                    p.drawRoundedRect(cr, 6.5, 6.5)
                    p.setFont(self.f_chip)
                    p.setPen(qc(pc.lighter(135), a))
                    p.drawText(cr, int(Qt.AlignmentFlag.AlignCenter.value), text)
        p.end()

        # fade the edges when there is more history to scroll to
        fp = QPainter(img)
        fp.setCompositionMode(QPainter.CompositionMode.CompositionMode_DestinationIn)
        fade = 34.0
        if self.scroll > 1:
            gr = QLinearGradient(PAD, 0, PAD + fade, 0)
            gr.setColorAt(0, QColor(0, 0, 0, 0))
            gr.setColorAt(1, QColor(0, 0, 0, 255))
            fp.fillRect(QRectF(PAD, 0, fade, h), gr)
        if self.scroll < self.max_scroll - 1:
            gr = QLinearGradient(w - PAD - fade, 0, w - PAD, 0)
            gr.setColorAt(0, QColor(0, 0, 0, 255))
            gr.setColorAt(1, QColor(0, 0, 0, 0))
            fp.fillRect(QRectF(w - PAD - fade, 0, fade, h), gr)
        fp.end()

    # ---------------------------------------------------------- PR activity column
    def feed_w(self) -> float:
        if not self.state.get("feed", True) or self.activity is None or self.width() < 640:
            return 0.0
        return min(FEED_W, self.width() * 0.42)

    def view_w(self) -> float:
        """Width of the graph's part: the whole widget, minus the PR activity column when it shows."""
        fw = self.feed_w()
        return self.width() - (fw + FEED_GAP - 4 if fw else 0.0)

    def is_unread(self, it) -> bool:
        me = (self.activity or {}).get("me", "")
        if not it["login"] or it["login"] == me:
            return False
        return it["ts"] > (self.state.get("activity_read_until") or 0) and it["id"] not in self.state.get("activity_read", [])

    def unread_items(self) -> list:
        return [it for it in (self.activity or {}).get("items", []) if self.is_unread(it)]

    def mark_activity_read(self):
        self.state["activity_read_until"] = time.time()
        self.state["activity_read"] = []
        self._save()
        self.update()

    def _on_activity(self, act):
        had = self.activity is not None
        self.activity = act
        ids = {it["id"] for it in act["items"]}
        if self.activity_ids is not None:
            fresh = [it for it in act["items"] if it["id"] not in self.activity_ids and self.is_unread(it)]
            if fresh:
                it = fresh[0]
                more = f" (+{len(fresh) - 1} more)" if len(fresh) > 1 else ""
                log(f"new PR activity: {[(i['kind'], i['login'], i['pr']) for i in fresh]}")
                if self.state.get("notify_comments", True):
                    self.toast_url = it["url"]
                    text = " ".join(it["lines"])[:180] or it["title"]
                    self.tray.showMessage(f"{it['login']} {VERBS.get(it['kind'], it['kind'])} #{it['pr']}{more}",
                                          text, self._icon(), 12_000)
                if self.state["peek_on_new"]:
                    self.peek(12)
        self.activity_ids = ids
        if not had:
            self._update_scroll_range(keep_pinned=True)
            self.layer_dirty = True
        self.update()

    @staticmethod
    def _decision(pr) -> tuple[str, str]:
        """(text, colour) of an open PR's review state."""
        revs = pr["reviews"]
        ch = [w for w, s in revs.items() if s == "CHANGES_REQUESTED"]
        ok = [w for w, s in revs.items() if s == "APPROVED"]
        if pr["draft"]:
            return "draft", PR_COLORS["DRAFT"]
        if ch:
            return "changes requested · " + ", ".join(ch), "#F85149"
        if ok:
            return "approved · " + ", ".join(ok), "#3FB950"
        return "waiting for review", "#F2CC60"

    def _label_box(self, p, r: QRectF, border: QColor, alpha: float = 1.0, hover=False):
        """The same dark rounded label the branch names use, so the column belongs to the graph."""
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(0, 0, 0, int(70 * alpha)))
        p.drawRoundedRect(r.adjusted(-1, 0, 1, 2), 10, 10)
        p.setBrush(QColor(15, 18, 26, int(228 * alpha)))
        p.setPen(QPen(QColor(255, 255, 255, 200) if hover else qc(border, 0.85 * alpha), 1.4 if hover else 1.2))
        p.drawRoundedRect(r, 9.5, 9.5)

    def _copy_icon(self, p, r: QRectF, done: bool, hover: bool):
        """Two small overlapping pages; a check mark for a moment after copying."""
        p.save()
        p.setBrush(Qt.BrushStyle.NoBrush)
        if done:
            p.setPen(QPen(QColor(MAIN_COLOR).lighter(120), 1.6, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap,
                          Qt.PenJoinStyle.RoundJoin))
            path = QPainterPath(QPointF(r.left() + 1.5, r.center().y()))
            path.lineTo(r.left() + 4.8, r.bottom() - 2)
            path.lineTo(r.right() - 1, r.top() + 2)
            p.drawPath(path)
        else:
            p.setPen(QPen(QColor(236, 239, 246, 235 if hover else 120), 1.1))
            p.drawRoundedRect(QRectF(r.left() + 3.5, r.top() + 0.5, 8, 9), 1.8, 1.8)
            p.setBrush(QColor(15, 18, 26))
            p.drawRoundedRect(QRectF(r.left() + 0.5, r.top() + 3, 8, 9), 1.8, 1.8)
        p.restore()

    def copy_item(self, it):
        QGuiApplication.clipboard().setText(it.get("body") or "")
        self.copied[it["id"]] = time.time()
        self.update()
        QTimer.singleShot(1700, self.update)

    def paint_feed(self, p: QPainter):
        self.feed_hits = []
        fw = self.feed_w()
        if not fw:
            return
        act = self.activity
        w, h = self.width(), self.height()
        x0, x1 = w - PAD + 4 - fw, w - PAD + 4
        fm, fmb, fms = QFontMetricsF(self.f_feed), QFontMetricsF(self.f_feed_b), QFontMetricsF(self.f_feed_s)
        vc = int(Qt.AlignmentFlag.AlignVCenter.value)
        center = int(Qt.AlignmentFlag.AlignCenter.value)
        hov = self.hover[1] if self.hover and self.hover[0] in ("act", "actpr", "actcopy") else None
        p.save()
        y = HEADER + 6

        # one pill per open PR, like a branch label: "#9  changes requested · leonelmerino", then the NEW count
        unread = self.unread_items()
        rows_pr = act["open"][:2]
        if not rows_pr and not act["items"]:
            text = f"no PR activity in {act['days']} days"
            tw = fms.horizontalAdvance(text)
            r = QRectF(x1 - tw - 24, y, tw + 24, 21)
            self._pill(p, r)
            p.setFont(self.f_feed_s)
            p.setPen(FAINT)
            p.drawText(r, center, text)
            p.restore()
            return
        for i, pr in enumerate(rows_pr):
            text, col = self._decision(pr)
            c = QColor(col)
            chip = f"#{pr['number']}"
            cw = self.fm_chip.horizontalAdvance(chip) + 12
            badge = f"{len(unread)} NEW" if unread and i == 0 else ""
            bw = self.fm_chip.horizontalAdvance(badge) + 14 if badge else 0
            avail = fw - 16 - cw - 7 - (bw + 6 if badge else 0)
            tw = min(fm.horizontalAdvance(text), avail)
            r = QRectF(x1 - (16 + cw + 7 + tw + (bw + 6 if badge else 0)), y, 16 + cw + 7 + tw, 21)
            self._label_box(p, r, c, hover=hov is pr)
            cr = QRectF(r.left() + 7, r.top() + 3.5, cw, r.height() - 7)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(qc(c, 0.30))
            p.drawRoundedRect(cr, 7, 7)
            p.setFont(self.f_chip)
            p.setPen(c.lighter(135))
            p.drawText(cr, center, chip)
            p.setFont(self.f_feed)
            p.setPen(TEXT)
            p.drawText(QRectF(cr.right() + 7, r.top(), tw + 2, r.height()), vc,
                       fm.elidedText(text, Qt.TextElideMode.ElideRight, tw))
            self.feed_hits.append((r, ("actpr", pr, r)))
            if badge:
                br = QRectF(x1 - bw, y + 2.5, bw, 16)
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QColor(0, 0, 0, 60))
                p.drawRoundedRect(br.adjusted(-1, 0, 1, 2), 9, 9)
                p.setBrush(NEW_BG)
                p.drawRoundedRect(br, 8, 8)
                p.setFont(self.f_chip)
                p.setPen(INK)
                p.drawText(br, center, badge)
                self.feed_hits.append((br.adjusted(-3, -3, 3, 3), ("acthead", unread, br)))
            y += 25

        # the conversation, newest first: one label per item; the wheel scrolls it a whole item at a time
        items = act["items"]
        top, bottom = y + 2, h - AXIS + 6
        per = max(1, int((bottom - top + 4) // FEED_ROW))
        self.feed_max = float(max(0, len(items) - per)) * FEED_ROW
        self.feed_scroll = min(self.feed_scroll, self.feed_max)
        first = int(round(self.feed_scroll / FEED_ROW))
        me = act.get("me", "")
        for k, it in enumerate(items[first:first + per]):
            ry = top + k * FEED_ROW
            r = QRectF(x0, ry, fw, FEED_ROW - 5)
            new = self.is_unread(it)
            kc = QColor(KIND_COLORS.get(it["kind"], "#8B949E"))
            a = 1.0 if new else 0.78
            self._label_box(p, r, kc if new else QColor(255, 255, 255, 70), a, hover=hov is it)
            left, right = r.left() + 9, r.right() - 9
            if new:
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(NEW_BG)
                p.drawEllipse(QPointF(r.left() + 5, r.top() + r.height() / 2), 2.4, 2.4)
                left += 3
            av = QRectF(left, r.top() + (r.height() - 20) / 2, 20, 20)
            self.card.draw_avatar(p, av, it["login"] or "?", login_email(it["login"]))
            tx = av.right() + 8
            when_t = ago(it["ts"]).replace(" ago", "").replace("just now", "now")
            ww = fms.horizontalAdvance(when_t)
            p.setFont(self.f_feed_s)
            p.setPen(QColor("#FFD33D") if new else FAINT)
            p.drawText(QRectF(right - ww - 1, r.top() + 2, ww + 2, 17), vc, when_t)
            who = "you" if it["login"] and it["login"] == me else (it["login"] or "someone")
            verb = f" {VERBS.get(it['kind'], it['kind'])} "
            pr_t = f"#{it['pr']}"
            avail = right - ww - 8 - tx
            p.setFont(self.f_feed_b)
            p.setPen(qc(TEXT, a))
            nw = min(fmb.horizontalAdvance(who), avail * 0.45)
            p.drawText(QRectF(tx, r.top() + 2, nw + 2, 17), vc, fmb.elidedText(who, Qt.TextElideMode.ElideRight, nw))
            x = tx + nw
            p.setFont(self.f_feed)
            p.setPen(kc.lighter(120) if it["kind"] in KIND_COLORS else MUTED)
            vw = min(fm.horizontalAdvance(verb), max(0.0, avail - (x - tx) - fmb.horizontalAdvance(pr_t)))
            p.drawText(QRectF(x, r.top() + 2, vw + 2, 17), vc, fm.elidedText(verb, Qt.TextElideMode.ElideRight, vw))
            x += vw
            p.setFont(self.f_feed_b)
            p.setPen(qc(TEXT, a))
            p.drawText(QRectF(x, r.top() + 2, fmb.horizontalAdvance(pr_t) + 2, 17), vc, pr_t)
            snippet = it["lines"][0] if it["lines"] else (it["path"] or it["title"])
            if it["path"] and it["lines"]:
                snippet = f"{it['path'].rsplit('/', 1)[-1]}: {snippet}"
            sr = right - (18 if it.get("body") else 0)
            p.setFont(self.f_feed_s)
            p.setPen(QColor(236, 239, 246, 165 if new else 120))
            p.drawText(QRectF(tx, r.top() + 17, sr - tx, 16), vc,
                       fms.elidedText(snippet, Qt.TextElideMode.ElideRight, sr - tx))
            if it.get("body"):
                ir = QRectF(right - 12, r.top() + 19, 12, 12)
                on = bool(self.hover and self.hover[0] == "actcopy" and self.hover[1] is it)
                self._copy_icon(p, ir, self.copied.get(it["id"], 0) > time.time() - 1.6, on)
                hr = ir.adjusted(-5, -4, 5, 4)
                self.feed_hits.append((hr, ("actcopy", it, hr)))
            self.feed_hits.append((r, ("act", it, r)))
        if self.feed_max > 0:                          # "more below/above": small dots under the last label
            hidden = len(items) - per
            pos = first / max(1, hidden)
            span = (per * FEED_ROW - 5)
            bar_h = max(14.0, span * per / len(items))
            by = top + (span - bar_h) * pos
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(255, 255, 255, 70))
            p.drawRoundedRect(QRectF(x1 + 3, by, 2.5, bar_h), 1.2, 1.2)
        p.restore()

    def _pr_target(self, obj):
        """(segment id, sha) in the graph for a PR item: the commit it is about, else the PR branch's tip."""
        g = self.g
        n = obj.get("pr") or obj.get("number")
        head = obj.get("head", "")
        seg = None
        b = g.branches.get(head)
        if b and b.sha in g.commits:
            seg = g.commits[b.sha].seg
        if seg is None:
            for sg in g.segments:
                if sg.pr == n or (head and (sg.ref == head or sg.name == head)):
                    seg = sg.id
                    break
        sha = obj.get("sha", "")
        if sha in g.commits and (seg is None or obj.get("kind") == "merged"):
            seg = g.commits[sha].seg if seg is None else seg
        if seg is None:
            return None
        if sha not in g.commits:
            sha = g.segments[seg].commits[-1]
        return seg, sha

    def _sha_pt(self, sha):
        pt = self._node_pt(sha)
        if pt is None and sha in self.pill_of:
            pill = self.pill_of[sha]
            pt = QPointF(self.cx(pill.x), self.ly(self.g.segments[pill.seg].lane))
        return pt

    def _paint_pr_target(self, p):
        """Quiet link from a hovered PR item to the graph: the other lanes dim (focus), the branch gets a
        faint halo and the commit it is about one thin ring that slowly breathes."""
        seg_id, sha = self.hover_target
        seg = self.g.segments[seg_id]
        color = self.colors.get(seg_id, QColor(MAIN_COLOR))
        t = time.time() - self.hover_t0
        fade = min(1.0, t / 0.25)
        line, seen = [], set()
        for pt in (self._sha_pt(s) for s in seg.commits):
            if pt is not None and (round(pt.x()), round(pt.y())) not in seen:
                seen.add((round(pt.x()), round(pt.y())))
                line.append(pt)
        if len(line) > 1:
            path = QPainterPath(line[0])
            for pt in line[1:]:
                path.lineTo(pt)
            p.setPen(QPen(qc(color, 0.16 * fade), 8, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawPath(path)
        pt = self._sha_pt(sha)
        if pt is not None:
            k = (math.sin(t * 2 * math.pi / 2.2) + 1) / 2          # 0..1, one breath every 2.2 s
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(QPen(qc(color.lighter(130), (0.15 + 0.25 * (1 - k)) * fade), 1.2))
            p.drawEllipse(pt, R + 5 + 3 * k, R + 5 + 3 * k)
            p.setPen(QPen(qc(QColor(255, 255, 255), 0.85 * fade), 1.5))
            p.drawEllipse(pt, R + 2.5, R + 2.5)

    def _activity_rows(self, hit):
        kind = hit[0]
        if kind == "actcopy":
            it = hit[1]
            n = len(it["body"].splitlines())
            return [("chips", [("COPY", INK, QColor(MAIN_COLOR))], ""),
                    ("text", f"Copy {it['login']}'s whole message ({n} line{'s' if n != 1 else ''}, as written)", None),
                    ("hint", "click: copy to the clipboard")], QColor(MAIN_COLOR)
        if kind == "act":
            it = hit[1]
            col = QColor(KIND_COLORS.get(it["kind"], "#8B949E"))
            label = {"comment": "COMMENT", "reply": "REPLY", "inline": "CODE COMMENT", "CHANGES_REQUESTED": "CHANGES REQUESTED",
                     "APPROVED": "APPROVED", "COMMENTED": "REVIEW", "opened": "PR OPENED", "merged": "MERGED",
                     "closed": "CLOSED", "DISMISSED": "DISMISSED"}.get(it["kind"], it["kind"].upper())
            chips = [(label, INK, col), (f"PR #{it['pr']}", TEXT, QColor(255, 255, 255, 36))]
            if self.is_unread(it):
                chips.insert(0, ("NEW", INK, NEW_BG))
            rows = [("chips", chips, ago(it["ts"])), ("title", it["title"]),
                    ("who", [(it["login"] or "?", login_email(it["login"]))],
                     f"{it['login'] or 'someone'}  ·  {when(int(it['ts']))}", None)]
            if it["path"]:
                rows.append(("text", it["path"], MUTED))
            if it["lines"]:
                rows.append(("body", "\n".join(it["lines"])))
            rows.append(("hint", "click: open on GitHub (marks it read)"))
            return rows, col
        if kind == "actpr":
            pr = hit[1]
            text, col = self._decision(pr)
            n = pr["number"]
            mine = [it for it in self.activity["items"] if it["pr"] == n]
            rows = [("chips", [(f"PR #{n} OPEN", INK, QColor(PR_COLORS["OPEN"]))], pr["head"]), ("title", pr["title"]),
                    ("who", [(pr["author"], login_email(pr["author"]))], f"opened by {pr['author']}", MUTED),
                    ("text", text, QColor(col))]
            if pr["reviews"]:
                rows.append(("list", [f"{w}: {s.replace('_', ' ').lower()}" for w, s in pr["reviews"].items()]))
            if mine:
                last = mine[0]
                rows.append(("text", f"last: {last['login']} {VERBS.get(last['kind'], last['kind'])} it, {ago(last['ts'])}", MUTED))
            rows.append(("hint", "click: open the PR"))
            return rows, QColor(col)
        if kind == "acthead":
            unread = hit[1]
            if not unread:
                return [("chips", [("PR ACTIVITY", INK, QColor(MAIN_COLOR))], ""),
                        ("text", "Nothing new from others. Reviews, comments and replies show here.", MUTED)], QColor(MAIN_COLOR)
            items = [f"{it['login']} {VERBS.get(it['kind'], it['kind'])} #{it['pr']} · {ago(it['ts'])}" for it in unread[:8]]
            return [("chips", [(f"{len(unread)} NEW", INK, NEW_BG)], ""), ("list", items),
                    ("hint", "click: mark all as read")], NEW_BG
        return None, None

    def _shadow_text(self, p, rect, flags, text, color):
        p.setPen(QColor(0, 0, 0, 140))
        p.drawText(rect.translated(0, 1), flags, text)
        p.setPen(color)
        p.drawText(rect, flags, text)

    def _status_text(self) -> str:
        if self.syncing and not self.last_sync:
            return "syncing…"
        if self.err:
            when_txt = f" · last sync {dt.datetime.fromtimestamp(self.last_sync):%H:%M}" if self.last_sync else ""
            return f"offline{when_txt}"
        if not self.last_sync:
            return "loading…"
        return f"synced {ago(self.last_sync)}"

    def _pill(self, p, r, alpha=1.0):
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(0, 0, 0, int(60 * alpha)))
        p.drawRoundedRect(r.adjusted(-1, 0, 1, 2), r.height() / 2 + 1, r.height() / 2 + 1)
        p.setBrush(QColor(15, 18, 26, int(222 * alpha)))
        p.setPen(QPen(QColor(255, 255, 255, int(30 * alpha)), 1))
        p.drawRoundedRect(r, r.height() / 2, r.height() / 2)

    def paint_header(self, p: QPainter):
        w = self.width()
        cy = HEADER / 2 + 2
        self.header_hits = []
        fm_t, fm_m = QFontMetricsF(self.f_title), QFontMetricsF(self.f_meta)
        title = self.cfg["title"]
        meta = ""
        new = []
        if self.raw:
            nb = len(self.raw[1])
            open_prs = sum(1 for pr in self.prs.values() if pr["state"] == "OPEN")
            meta = f"{nb} branches"
            if open_prs:
                meta += f"  ·  {open_prs} open PR" + ("s" if open_prs > 1 else "")
            new = [n for n in self.raw[1] if self.is_new(n)]
        tw = fm_t.horizontalAdvance(title)
        mw = fm_m.horizontalAdvance(meta) if meta else 0
        pill = QRectF(PAD - 4, cy - 12, 10 + 22 + tw + (12 + mw if meta else 0) + 12, 24)
        self._pill(p, pill)

        # glyph
        gx = pill.left() + 11
        p.setPen(QPen(QColor(MAIN_COLOR), 2.2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        p.drawLine(QPointF(gx, cy + 4), QPointF(gx + 15, cy + 4))
        p.setPen(QPen(QColor(PALETTE[0]), 2.2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawPath(edge_path(gx + 1, cy + 4, gx + 15, cy - 4, True))
        for (x, y, c) in ((gx, cy + 4, MAIN_COLOR), (gx + 15, cy + 4, MAIN_COLOR), (gx + 15, cy - 4, PALETTE[0])):
            p.setPen(QPen(INK, 1.3))
            p.setBrush(QColor(c))
            p.drawEllipse(QPointF(x, y), 3.1, 3.1)

        x = gx + 24
        p.setFont(self.f_title)
        p.setPen(TEXT)
        r = QRectF(x, cy - 11, tw + 2, 22)
        p.drawText(r, int(Qt.AlignmentFlag.AlignVCenter.value), title)
        self.header_hits.append((r, ("title", None, r)))
        x += tw + 12
        if meta:
            p.setFont(self.f_meta)
            p.setPen(MUTED)
            p.drawText(QRectF(x, cy - 10, mw + 2, 20), int(Qt.AlignmentFlag.AlignVCenter.value), meta)
        x = pill.right() + 6
        if new:
            text = (f"{len(new)} new branch" + ("es" if len(new) > 1 else "")).upper()
            p.setFont(self.f_chip)
            cw = QFontMetricsF(self.f_chip).horizontalAdvance(text) + 18
            cr = QRectF(x, cy - 10, cw, 20)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(0, 0, 0, 60))
            p.drawRoundedRect(cr.adjusted(-1, 0, 1, 2), 11, 11)
            p.setBrush(NEW_BG)
            p.drawRoundedRect(cr, 10, 10)
            p.setPen(INK)
            p.drawText(cr, int(Qt.AlignmentFlag.AlignCenter.value), text)
            self.header_hits.append((cr, ("newchip", new, cr)))

        status = self._status_text()
        p.setFont(self.f_meta)
        sw = fm_m.horizontalAdvance(status)
        sp = QRectF(w - PAD + 4 - (sw + 32), cy - 11, sw + 32, 22)
        self._pill(p, sp)
        color = QColor("#FFB454") if self.err else (QColor(MAIN_COLOR).lighter(125) if self.syncing else MUTED)
        p.setPen(color)
        p.drawText(QRectF(sp.left() + 20, sp.top(), sw + 2, sp.height()), int(Qt.AlignmentFlag.AlignVCenter.value), status)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor("#FFB454") if self.err else QColor(MAIN_COLOR))
        p.drawEllipse(QPointF(sp.left() + 11, cy), 3.2, 3.2)
        self.header_hits.append((sp, ("status", None, sp)))

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        bg = self.state["background"]
        src = self.backdrop.source(window_rect(int(self.winId()))) if bg == "frosted" else None
        glass = bg in ("glass", "frosted")            # frosted before its first grab: the dark glass
        a = max(0.62 if glass else 0.0, 0.42 * self.reveal)
        if src is not None:
            self.paint_frosted(p, src)
        elif a > 0.01:
            r = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
            p.setPen(QPen(QColor(255, 255, 255, int(40 * max(a, 0.3))), 1))
            p.setBrush(QColor(12, 15, 22, int(255 * a)))
            p.drawRoundedRect(r, 14, 14)
        elif not self.state["locked"]:
            # fully transparent pixels let the mouse through: an invisible strip keeps the borders grabbable
            ring = QPainterPath()
            ring.addRoundedRect(QRectF(self.rect()), 14, 14)
            inner = QPainterPath()
            inner.addRoundedRect(QRectF(self.rect()).adjusted(EDGE, EDGE, -EDGE, -EDGE), 8, 8)
            p.fillPath(ring.subtracted(inner), QColor(0, 0, 0, 2))
        self.paint_header(p)
        self.paint_feed(p)
        if self.layer_dirty or self.layer is None or self.layer.size() != self.size() * self.devicePixelRatioF():
            self.render_layer()
        p.drawImage(0, 0, self.layer)

        if self.g:
            p.translate(-self.scroll, -self.yoff)
            p.setClipRect(QRectF(PAD + self.scroll, self.yoff, self.view_w() - 2 * PAD, self.height()))
            # hover ring
            if self.hover and self.hover[0] == "commit":
                pt = self._node_pt(self.hover[1])
                if pt is not None:
                    p.setPen(QPen(QColor(255, 255, 255, 230), 2))
                    p.setBrush(Qt.BrushStyle.NoBrush)
                    p.drawEllipse(pt, R + 4.5, R + 4.5)
            elif self.hover and self.hover[0] == "pill":
                p.setPen(QPen(QColor(255, 255, 255, 200), 1.5))
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.drawRoundedRect(self.hover[2].adjusted(-3, -3, 3, 3), 10, 10)
            elif self.hover and self.hover[0] == "label":
                p.setPen(QPen(QColor(255, 255, 255, 200), 1.4))
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.drawRoundedRect(self.hover[3].adjusted(-2, -2, 2, 2), 11, 11)
            if self.hover_target:
                self._paint_pr_target(p)
            # pulses for brand-new branches
            now = time.time()
            for sha, t0 in self.pulses.items():
                pt = self._node_pt(sha)
                if pt is None:
                    continue
                k = ((now - t0) % 1.6) / 1.6
                p.setPen(QPen(qc(NEW_BG, 1 - k), 2))
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.drawEllipse(pt, R + 4 + 14 * k, R + 4 + 14 * k)
            p.setClipping(False)
            p.translate(self.scroll, self.yoff)

        if self.reveal > 0.05 and not self.state["locked"]:  # resize grips: right and bottom edges
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(255, 255, 255, int(110 * self.reveal)))
            x, y = self.width() - 5, self.height() - 5
            for d in (-8, 0, 8):
                p.drawEllipse(QPointF(x, self.height() / 2 + d), 1.4, 1.4)
                p.drawEllipse(QPointF(self.width() / 2 + d, y), 1.4, 1.4)

    def paint_frosted(self, p: QPainter, src: QRectF):
        """Frosted glass, cached: it is redrawn only when the widget moves, resizes, the desktop changes or
        the top-bar tint animates, not for every repaint (pulses repaint 30 times a second)."""
        dpr = self.devicePixelRatioF()
        key = (src.getRect(), self.width(), self.height(), dpr, round(self.grip, 2), self.backdrop.sig)
        if key != self._frost_key:
            img = QImage(round(self.width() * dpr), round(self.height() * dpr),
                         QImage.Format.Format_ARGB32_Premultiplied)
            img.setDevicePixelRatio(dpr)
            img.fill(0)
            q = QPainter(img)
            q.setRenderHint(QPainter.RenderHint.Antialiasing)
            self._draw_frosted(q, src)
            q.end()
            self._frost_img, self._frost_key = img, key
        p.drawImage(0, 0, self._frost_img)

    def _draw_frosted(self, p: QPainter, src: QRectF):
        """Frosted glass: the blurred desktop behind it with a little more colour, a dark tint that deepens
        while the mouse is on the top bar, fine grain, light from the top left and a hairline edge."""
        r = QRectF(self.rect())
        w, h = r.width(), r.height()
        shape = QPainterPath()
        shape.addRoundedRect(r.adjusted(0.5, 0.5, -0.5, -0.5), 16, 16)
        Mode = QPainter.CompositionMode
        p.save()
        p.setClipPath(shape)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        img = self.backdrop.img
        p.drawImage(r, img, src)
        p.setCompositionMode(Mode.CompositionMode_SoftLight)     # vibrancy: richer colour and contrast
        p.setOpacity(0.5)
        p.drawImage(r, img, src)
        p.setOpacity(1.0)
        p.setCompositionMode(Mode.CompositionMode_SourceOver)
        t = 0.24 + 0.18 * self.grip                     # tint, for the text; deeper with the mouse on the top bar
        tint = QLinearGradient(0, 0, 0, h)
        tint.setColorAt(0, QColor(14, 17, 26, int(255 * t)))
        tint.setColorAt(1, QColor(8, 10, 16, int(255 * min(1.0, t + 0.12))))
        p.fillRect(r, QBrush(tint))
        glow = QRadialGradient(QPointF(w * 0.12, -h * 0.25), max(w * 0.45, 160))
        glow.setColorAt(0, QColor(255, 255, 255, 26))
        glow.setColorAt(1, QColor(255, 255, 255, 0))
        p.fillRect(r, QBrush(glow))
        sheen = QLinearGradient(0, 0, 0, min(h, 110))
        sheen.setColorAt(0, QColor(255, 255, 255, 24))
        sheen.setColorAt(0.4, QColor(255, 255, 255, 6))
        sheen.setColorAt(1, QColor(255, 255, 255, 0))
        p.fillRect(QRectF(0, 0, w, min(h, 110)), QBrush(sheen))
        p.setCompositionMode(Mode.CompositionMode_Overlay)        # grain
        p.setOpacity(0.12)
        p.drawTiledPixmap(r, self.noise_pm)
        p.restore()
        edge = QLinearGradient(0, 0, 0, h)
        edge.setColorAt(0, QColor(255, 255, 255, 78))
        edge.setColorAt(0.45, QColor(255, 255, 255, 22))
        edge.setColorAt(1, QColor(255, 255, 255, 36))
        p.setPen(QPen(QBrush(edge), 1))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawPath(shape)

    def _node_pt(self, sha):
        if sha in self.g.commits and self.g.commits[sha].x >= 0:
            c = self.g.commits[sha]
            return QPointF(self.cx(c.x), self.ly(self.g.segments[c.seg].lane))
        return None

    # ---------------------------------------------------------- interaction
    def hit_test(self, pos: QPointF):
        if pos.y() < HEADER + 2:
            for r, hit in self.header_hits:
                if r.adjusted(-3, -3, 3, 3).contains(pos):
                    return hit
            return None
        fw = self.feed_w()
        if fw and pos.x() > self.width() - PAD + 4 - fw:
            for r, hit in self.feed_hits:
                if r.contains(pos):
                    return hit
            return None
        if not self.g or pos.x() < PAD or pos.x() > self.view_w() - PAD:
            return None
        if pos.y() > self.height() - AXIS - 4:
            return None
        cpos = QPointF(pos.x() + self.scroll, pos.y() + self.yoff)
        for lab in self.labels:
            for name, r in lab["parts"]:
                if r.adjusted(-2, -2, 2, 2).contains(cpos):
                    return ("label", lab["sha"], name, r, lab["seg"])
        best, bd = None, 10.5
        for nd in self.nodes:
            if nd["kind"] == "pill":
                if nd["rect"].adjusted(-3, -4, 3, 4).contains(cpos):
                    return ("pill", nd["pill"], nd["rect"], nd["seg"])
                continue
            d = math.hypot(nd["pt"].x() - cpos.x(), nd["pt"].y() - cpos.y())
            if d < bd:
                best, bd = nd, d
        if best:
            return ("commit", best["sha"], best["seg"])
        return None

    def _anchor(self, hit) -> QRect:
        if hit[0] == "commit":
            pt = self._node_pt(hit[1])
            r = QRectF(pt.x() - self.scroll - 8, pt.y() - self.yoff - 8, 16, 16)
        elif hit[0] == "pill":
            r = hit[2].translated(-self.scroll, -self.yoff)
        elif hit[0] == "label":
            r = hit[3].translated(-self.scroll, -self.yoff)
            r = QRectF(r.left() + 8, r.top(), 16, r.height())
        else:
            r = QRectF(hit[2])
        tl = self.mapToGlobal(r.topLeft().toPoint())
        return QRect(tl.x(), tl.y(), int(r.width()), int(r.height()))

    def _seg_title(self, seg) -> str:
        if seg.kind == "merged":
            via = f" via PR #{seg.pr}" if seg.pr else ""
            return f"{seg.name}  (merged{via}, branch deleted)"
        return seg.name

    def avatar_image(self, email: str):
        key = avatar_key(email)
        img = self.avatar_imgs.get(key)
        if img is None:
            img = False
            path = os.path.join(AVATARS, key + ".img")
            if os.path.exists(path):
                with open(path, "rb") as f:
                    q = QImage.fromData(f.read())
                if not q.isNull():
                    img = q.scaled(64, 64, Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                                   Qt.TransformationMode.SmoothTransformation)
            self.avatar_imgs[key] = img
        return img or None

    def card_rows(self, hit):
        if hit[0] in ("act", "actpr", "acthead"):
            return self._activity_rows(hit)
        g = self.g
        slug = self.cfg["github_slug"]
        if hit[0] == "commit":
            c = g.commits[hit[1]]
            seg = g.segments[c.seg]
            color = self.colors[c.seg]
            chips = [(seg.name, INK, color)]
            if len(c.parents) > 1:
                name, pr = gg.parse_merge(c.subject)
                chips.append((f"MERGE #{pr}" if pr else "MERGE", TEXT, QColor(255, 255, 255, 36)))
            rows = [("chips", chips, c.sha[:7]), ("title", c.subject),
                    ("who", [(c.author, c.email)], f"{c.author}  ·  {when(c.atime)}", None)]
            extra = ago(c.atime)
            if abs(c.ctime - c.atime) > 600:
                extra += f"  ·  committed {when_short(c.ctime)}"
            rows.append(("text", extra, MUTED))
            if seg.kind == "merged":
                rows.append(("text", "branch deleted after merging" + (f" (PR #{seg.pr})" if seg.pr else ""), MUTED))
            here = [n for n in g.tips.get(c.sha, []) if n != seg.name]
            if here:
                rows.append(("text", "tip of " + ", ".join(here), MUTED))
            rows.append(("hint", "click: open on GitHub   ·   right-click: copy SHA / title"))
            return rows, color
        if hit[0] == "pill":
            pill = hit[1]
            seg = g.segments[pill.seg]
            color = self.colors[pill.seg]
            cs = [g.commits[s] for s in pill.shas]
            items = [c.subject for c in reversed(cs[-6:])]
            if len(cs) > 6:
                items.append(f"+ {len(cs) - 6} older")
            people = sorted({c.author: c.email for c in cs}.items())
            return [("chips", [(seg.name, INK, color)], f"{len(cs)} commits"),
                    ("text", f"{when_short(cs[0].atime)}  →  {when_short(cs[-1].atime)}", None),
                    ("who", people, ", ".join(a for a, _ in people), MUTED),
                    ("list", items),
                    ("hint", "click to expand these commits")], color
        if hit[0] == "label":
            name = hit[2]
            b = g.branches.get(name)
            c = g.commits.get(hit[1])
            color = self.colors[hit[4]]
            chips = []
            if self.is_new(name):
                chips.append(("NEW", INK, NEW_BG))
            pr = self.prs.get(name) if name != g.main else None
            if pr:
                state = "DRAFT" if pr.get("isDraft") and pr["state"] == "OPEN" else pr["state"]
                chips.append((f"PR #{pr['number']} {state}", INK, QColor(PR_COLORS.get(state, "#8B949E"))))
            if not chips:
                chips.append(("DEFAULT" if name == g.main else "BRANCH", INK, color))
            rows = [("chips", chips, hit[1][:7]), ("title", name)]
            if c:
                rows.append(("text", f"last commit {when(c.atime)}  ·  {ago(c.atime)}", None))
                rows.append(("who", [(c.author, c.email)], f"{c.author}: {c.subject}", MUTED))
            if b and name != g.main:
                if b.ahead == 0:
                    rows.append(("text", f"fully merged into {g.main}" + (f"  ·  {b.behind} behind" if b.behind else ""), MUTED))
                else:
                    rows.append(("text", f"{b.ahead} ahead  ·  {b.behind} behind {g.main}", MUTED))
            if pr:
                rows.append(("text", f"PR → {pr['baseRefName']}: {pr['title']}", MUTED))
            seen = self.state["known"].get(name, 0)
            if seen:
                rows.append(("text", f"appeared {when(int(seen))}", QColor("#FFD33D")))
            hint = "click: open PR" if pr else "click: open branch"
            rows.append(("hint", hint + " on GitHub   ·   shift-click: compare with " + g.main))
            return rows, color
        if hit[0] == "status":
            rows = [("chips", [("SYNC", INK, QColor(MAIN_COLOR) if not self.err else QColor("#FFB454"))], ""),
                    ("title", f"github.com/{slug}")]
            if self.last_sync:
                rows.append(("text", f"last fetch {dt.datetime.fromtimestamp(self.last_sync):%H:%M:%S}, every {self.cfg['poll_seconds']} s", None))
            if self.err:
                rows.append(("text", self.err, QColor("#FFB454")))
            if self.g:
                rows.append(("text", f"{len(self.g.commits)} commits · {len(self.g.branches)} branches · {len(self.prs)} PRs known", MUTED))
            rows.append(("hint", "click: fetch now"))
            return rows, QColor(MAIN_COLOR)
        if hit[0] == "newchip":
            rows = [("chips", [("NEW BRANCHES", INK, NEW_BG)], ""), ("list", hit[1]),
                    ("hint", "click: jump to the newest one")]
            return rows, NEW_BG
        if hit[0] == "title":
            return [("chips", [("REPO", INK, QColor(MAIN_COLOR))], ""), ("title", f"github.com/{slug}"),
                    ("hint", "click: open the repo   ·   right-click: options")], QColor(MAIN_COLOR)
        return None, None

    def set_hover(self, hit):
        same = (hit is None and self.hover is None) or (
            hit is not None and self.hover is not None and hit[:2] == self.hover[:2])
        if same:
            return
        self.hover = hit
        focus = hit[-1] if hit and hit[0] in ("commit", "pill", "label") else None
        self.hover_target = None
        if hit and hit[0] in ("act", "actpr", "actcopy") and self.g:
            self.hover_target = self._pr_target(hit[1])
            if self.hover_target:
                focus = self.hover_target[0]
                self.hover_t0 = time.time()
                self.pulse_timer.start()
        if focus != self.focus_seg:
            self.focus_seg = focus
            self.layer_dirty = True
        if hit:
            rows, color = self.card_rows(hit)
            if rows:
                self.card.show_rows(rows, self._anchor(hit), color)
        else:
            self.card.hide_soon()
        self.update()

    def edges_at(self, pos) -> int:
        """Which borders (E_* flags) the point is on; corners give two."""
        if self.state["locked"]:
            return 0
        x, y, w, h = pos.x(), pos.y(), self.width(), self.height()
        e = (E_L if x <= EDGE else E_R if x >= w - EDGE else 0) | (E_T if y <= EDGE else E_B if y >= h - EDGE else 0)
        if e in (E_L, E_R) and (y <= CORNER or y >= h - CORNER):
            e |= E_T if y <= CORNER else E_B
        elif e in (E_T, E_B) and (x <= CORNER or x >= w - CORNER):
            e |= E_L if x <= CORNER else E_R
        return e

    @staticmethod
    def edge_cursor(e: int):
        if e in (E_L | E_T, E_R | E_B):
            return Qt.CursorShape.SizeFDiagCursor
        if e in (E_R | E_T, E_L | E_B):
            return Qt.CursorShape.SizeBDiagCursor
        return Qt.CursorShape.SizeHorCursor if e & (E_L | E_R) else Qt.CursorShape.SizeVerCursor

    def _drag_resize(self, gpos):
        start, geo = self._resize_start
        dx, dy = gpos.x() - start.x(), gpos.y() - start.y()
        l, t = float(geo.left()), float(geo.top())
        r, b = l + geo.width(), t + geo.height()
        e, min_h = self._resize_edges, self.min_height()
        if e & E_L:
            l = min(l + dx, r - MIN_W)
        if e & E_R:
            r = max(r + dx, l + MIN_W)
        if e & E_T:
            t = min(t + dy, b - min_h)
        if e & E_B:
            b = max(b + dy, t + min_h)
        if e & (E_T | E_B):
            self.state["height"] = int(round(b - t))
        self.setGeometry(int(round(l)), int(round(t)), int(round(r - l)), int(round(b - t)))
        if e & (E_T | E_B):
            self.fit(False, force=True)

    def set_auto_height(self, auto: bool):
        self.state["height"] = None if auto else self.height()
        self._save()
        self.fit(True, force=True)

    def mouseMoveEvent(self, e):
        pos = e.position()
        if self._resize_edges:
            self._drag_resize(e.globalPosition())
            return
        if self._press is not None and e.buttons() & Qt.MouseButton.LeftButton:
            if (pos - self._press[0]).manhattanLength() > 5 and not self.state["locked"]:
                self._press = None
                self.set_hover(None)
                self.card.hide()
                self.windowHandle().startSystemMove()
            return
        hit = self.hit_test(pos)
        edges = self.edges_at(pos)
        on_bar = pos.y() < HEADER + 2 and not self.state["locked"]   # the top bar: the handle to move it
        self._set_grip(1.0 if on_bar else 0.0)
        if edges:
            self.setCursor(self.edge_cursor(edges))
        elif hit and hit[0] in ("commit", "pill", "label", "title", "status", "newchip"):
            self.setCursor(Qt.CursorShape.PointingHandCursor)
        elif on_bar:
            self.setCursor(Qt.CursorShape.SizeAllCursor)
        else:
            self.unsetCursor()
        self.set_hover(hit)

    def mousePressEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton:
            edges = self.edges_at(e.position())
            if edges:
                self._resize_edges = edges
                self._resize_start = (e.globalPosition(), self.geometry())
                self.set_hover(None)
                self.card.hide()
                return
            self._press = (e.position(), self.hit_test(e.position()))
        self.idle_return.start()

    def mouseReleaseEvent(self, e):
        if self._resize_edges:
            self._resize_edges = 0
            self.state["width"] = self.width()
            self._remember_place()            # kept in data/state.json: same size and spot after a reboot
            self.fit(True, force=True)
            return
        if e.button() == Qt.MouseButton.LeftButton and self._press is not None:
            hit = self._press[1]
            self._press = None
            if hit:
                self.click(hit, e.modifiers())

    def mouseDoubleClickEvent(self, e):
        if self.edges_at(e.position()) & (E_T | E_B):   # double-click the top/bottom border: auto height again
            self.set_auto_height(True)
            return
        if not self.hit_test(e.position()):
            self.scroll_to(self.max_scroll)

    def click(self, hit, mods):
        slug = self.cfg["github_slug"]
        base = f"https://github.com/{slug}"
        kind = hit[0]
        if kind == "commit":
            open_url(f"{base}/commit/{hit[1]}")
        elif kind == "pill":
            self.nocollapse.update(hit[1].shas)
            self.card.hide()
            self.hover = None
            self.rebuild()
        elif kind == "label":
            name = hit[2]
            pr = self.prs.get(name)
            if mods & Qt.KeyboardModifier.ShiftModifier:
                open_url(f"{base}/compare/{self.g.main}...{name}")
            elif pr and name != self.g.main:
                open_url(pr["url"])
            else:
                open_url(f"{base}/tree/{name}")
        elif kind == "title":
            open_url(base)
        elif kind == "status":
            self.refresh(True, True)
        elif kind == "act":
            it = hit[1]
            read = self.state.setdefault("activity_read", [])
            if it["id"] not in read:
                read.append(it["id"])
                del read[:-300]
                self._save()
            open_url(it["url"])
            self.update()
        elif kind == "actpr":
            open_url(hit[1]["url"])
        elif kind == "actcopy":
            self.copy_item(hit[1])
        elif kind == "acthead":
            self.mark_activity_read()
        elif kind == "newchip":
            names = hit[1]
            newest = max(names, key=lambda n: self.state["known"].get(n, 0))
            pt = self._node_pt(self.g.branches[newest].sha) if newest in self.g.branches else None
            if pt is not None:
                self.scroll_to(pt.x() - self.view_w() / 2)

    def wheelEvent(self, e):
        d = e.angleDelta()
        delta = d.y() if abs(d.y()) >= abs(d.x()) else -d.x()
        if not delta:
            return
        self.card.hide()
        self.set_hover(None)
        fw = self.feed_w()
        if fw and e.position().x() > self.width() - PAD + 4 - fw:
            self.feed_scroll = max(0.0, min(self.feed_max, self.feed_scroll - delta / 120 * FEED_ROW))
            self.update()
            return
        if e.modifiers() & Qt.KeyboardModifier.ShiftModifier and self.vshift_max > 0:
            cur = self.yoff - (self.lane_max - self.vmax) * LANE
            self.vshift = max(0.0, min(self.vshift_max, cur - delta / 120 * LANE))
            self.fit(False, force=True)
            return
        base = self.scroll_anim.endValue() if self.scroll_anim.state() == QVariantAnimation.State.Running else self.scroll
        self.scroll_to(float(base) - delta / 120 * COL * 3)

    def scroll_to(self, target, animate=True):
        target = max(0.0, min(float(target), self.max_scroll))
        self.pinned = target >= self.max_scroll - 1
        self.scroll_anim.stop()
        if self.g and hasattr(self, "vmin"):
            self.fit(True, union_with=self.visible_lanes(target))
        if animate:
            self.scroll_anim.setStartValue(float(self.scroll))
            self.scroll_anim.setEndValue(target)
            self.scroll_anim.start()
        else:
            self._on_scroll_value(target)
            self.fit(True)
        if not self.pinned:
            self.idle_return.start()

    def _on_scroll_value(self, v):
        self.scroll = float(v)
        self.layer_dirty = True
        self.update()

    def _return_to_newest(self):
        if self.underMouse():
            self.idle_return.start()
        elif not self.pinned:
            self.scroll_to(self.max_scroll)

    def _on_reveal_value(self, v):
        self.reveal = float(v)
        self.update()

    def _reveal(self, target):
        self.reveal_anim.stop()
        self.reveal_anim.setStartValue(self.reveal)
        self.reveal_anim.setEndValue(float(target))
        self.reveal_anim.start()

    def _on_grip_value(self, v):
        self.grip = float(v)
        self.update()

    def _set_grip(self, target: float):
        if target == self._grip_target:
            return
        self._grip_target = target
        self.grip_anim.stop()
        self.grip_anim.setStartValue(self.grip)
        self.grip_anim.setEndValue(float(target))
        self.grip_anim.start()

    def enterEvent(self, e):
        self._reveal(1.0)

    def leaveEvent(self, e):
        self._reveal(0.0)
        self._set_grip(0.0)
        self.set_hover(None)
        self.unsetCursor()

    def resizeEvent(self, e):
        self._update_scroll_range(keep_pinned=True)
        self.layer_dirty = True

    def _pulse_tick(self):
        now = time.time()
        self.pulses = {s: t for s, t in self.pulses.items() if now - t < 8}
        if not self.pulses and not self.hover_target:
            self.pulse_timer.stop()
        self.update()

    def _tray_activated(self, reason):
        if reason == QSystemTrayIcon.ActivationReason.Trigger:
            self.peek()
            self.refresh(True)

    def toggle_visible(self):
        if self.isVisible():
            self.hide()
            self.card.hide()
        else:
            self.show()
            self.apply_layer()

    # ---------------------------------------------------------- menus
    def _style_menu(self, m: QMenu):
        m.setWindowFlags(m.windowFlags() | Qt.WindowType.FramelessWindowHint | Qt.WindowType.NoDropShadowWindowHint)
        m.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)

    def _check(self, m, text, checked, fn):
        a = m.addAction(text)
        a.setCheckable(True)
        a.setChecked(checked)
        a.triggered.connect(lambda _=False: fn())
        return a

    def _toggle(self, key):
        self.state[key] = not self.state[key]
        self._save()
        if key == "feed":
            self._update_scroll_range(keep_pinned=True)
            self.layer_dirty = True
        if key == "autostart":
            set_autostart(self.state[key])
        self.update()

    def _set(self, key, value):
        self.state[key] = value
        self._save()
        if key == "background":
            self.refresh_backdrop()
        self.update()

    def fill_menu(self, m: QMenu, hit):
        m.clear()
        base = f"https://github.com/{self.cfg['github_slug']}"
        clip = QGuiApplication.clipboard()
        if hit and hit[0] == "commit":
            c = self.g.commits[hit[1]]
            m.addAction("Open commit on GitHub").triggered.connect(lambda _=False: open_url(f"{base}/commit/{c.sha}"))
            m.addAction(f"Copy SHA  ({c.sha[:7]})").triggered.connect(lambda _=False: clip.setText(c.sha))
            m.addAction("Copy title").triggered.connect(lambda _=False: clip.setText(c.subject))
            m.addSeparator()
        elif hit and hit[0] == "label":
            name = hit[2]
            m.addAction(f"Open {name}").triggered.connect(lambda _=False: open_url(f"{base}/tree/{name}"))
            if name != self.g.main:
                m.addAction(f"Compare with {self.g.main}").triggered.connect(
                    lambda _=False: open_url(f"{base}/compare/{self.g.main}...{name}"))
            pr = self.prs.get(name)
            if pr and name != self.g.main:
                m.addAction(f"Open PR #{pr['number']}").triggered.connect(lambda _=False: open_url(pr["url"]))
            m.addAction("Copy branch name").triggered.connect(lambda _=False: clip.setText(name))
            m.addSeparator()
        if hit is None:
            m.addAction(f"Peek above windows   {HOTKEY_TEXT}").triggered.connect(lambda _=False: self.peek())
        m.addAction("Refresh now").triggered.connect(lambda _=False: self.refresh(True, True))
        m.addAction("Jump to newest").triggered.connect(lambda _=False: self.scroll_to(self.max_scroll))
        m.addAction(f"Open {self.cfg['title']} on GitHub").triggered.connect(lambda _=False: open_url(base))
        m.addAction("Change repository…").triggered.connect(lambda _=False: self.change_repo())
        if self.nocollapse:
            def collapse():
                self.nocollapse.clear()
                self.rebuild()
            m.addAction("Collapse expanded commits").triggered.connect(lambda _=False: collapse())
        m.addSeparator()
        bg = m.addMenu("Background")
        self._style_menu(bg)
        for key, text in (("transparent", "Transparent (panel on hover)"), ("glass", "Dark glass panel"),
                          ("frosted", "Frosted glass (blurred desktop)")):
            self._check(bg, text, self.state["background"] == key, lambda k=key: self._set("background", k))
        lay = m.addMenu("Window layer")
        self._style_menu(lay)
        for key, text in (("desktop", "On the desktop (behind windows)"), ("top", "Always on top"),
                          ("normal", "Normal window")):
            self._check(lay, text, self.state["layer"] == key, lambda k=key: self.set_layer(k))
        self._check(m, "Lock position and size", self.state["locked"], lambda: self._toggle("locked"))
        self._check(m, "Fit height to the branches", not self.state.get("height"),
                    lambda: self.set_auto_height(bool(self.state.get("height"))))
        m.addSeparator()
        self._check(m, "Notify on new branches", self.state["notify_branches"], lambda: self._toggle("notify_branches"))
        self._check(m, "Pop up when a branch appears", self.state["peek_on_new"], lambda: self._toggle("peek_on_new"))
        self._check(m, "Notify on new commits", self.state["notify_commits"], lambda: self._toggle("notify_commits"))
        self._check(m, "Notify on PR reviews and comments", self.state["notify_comments"],
                    lambda: self._toggle("notify_comments"))
        self._check(m, "Show PR activity column", self.state["feed"], lambda: self._toggle("feed"))
        if self.unread_items():
            m.addAction("Mark PR activity as read").triggered.connect(lambda _=False: self.mark_activity_read())
        self._check(m, "Start with Windows", self.state["autostart"], lambda: self._toggle("autostart"))
        m.addSeparator()
        m.addAction("Hide widget" if self.isVisible() else "Show widget").triggered.connect(
            lambda _=False: self.toggle_visible())
        m.addAction("Quit").triggered.connect(lambda _=False: self.quit())

    def contextMenuEvent(self, e):
        hit = self.hit_test(QPointF(e.pos()))
        self.card.hide()
        m = QMenu(self)
        self._style_menu(m)
        self.fill_menu(m, hit)
        m.exec(e.globalPos())

    def quit(self):
        if self._hotkey_hwnd:
            user32.UnregisterHotKey(self._hotkey_hwnd, HOTKEY_ID)
        save_json(STATE_PATH, self.state)
        self.tray.hide()
        self.card.hide()
        QApplication.quit()


# ---------------------------------------------------------------- startup

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"


def set_hotkey(cfg: dict) -> None:
    global HOTKEY_VK, HOTKEY_TEXT
    key = str(cfg.get("hotkey") or "W").strip().upper()[:1]
    if key.isascii() and key.isalnum():
        HOTKEY_VK, HOTKEY_TEXT = ord(key), f"Ctrl+Alt+{key}"


def set_autostart(on: bool):
    import winreg
    pyw = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
    cmd = f'"{pyw}" "{os.path.abspath(__file__)}"' + (f" --instance {INSTANCE}" if INSTANCE else "")
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as k:
            for old in LEGACY_APP_IDS:
                try:
                    winreg.DeleteValue(k, old)
                except FileNotFoundError:
                    pass
            if on:
                winreg.SetValueEx(k, APP_ID, 0, winreg.REG_SZ, cmd)
            else:
                try:
                    winreg.DeleteValue(k, APP_ID)
                except FileNotFoundError:
                    pass
    except OSError as e:
        log(f"autostart: {e}")


def send_command(cmd: str) -> bool:
    from PySide6.QtCore import QCoreApplication
    _app = QCoreApplication.instance() or QCoreApplication(sys.argv[:1])  # noqa: F841
    sock = QLocalSocket()
    sock.connectToServer(APP_ID)
    if not sock.waitForConnected(1500):
        return False
    sock.write((cmd + "\n").encode())
    sock.waitForBytesWritten(1500)
    sock.disconnectFromServer()
    return True


def set_repo(spec: str) -> None:
    raw = load_json(CONFIG_PATH, DEFAULT_CONFIG)
    raw.update(repo=spec.strip(), repo_url="", github_slug="", title="")
    save_json(CONFIG_PATH, raw)


def ask_repo(current: str = "") -> str:
    from PySide6.QtWidgets import QInputDialog
    text, ok = QInputDialog.getText(
        None, APP_NAME, "Which GitHub repository should the widget follow?\n"
                        "owner/name, or any clone URL:", text=current)
    return text.strip() if ok else ""


def main():
    os.makedirs(DATA, exist_ok=True)
    args, rest = [], sys.argv[1:]
    while rest:                                  # --instance was read at import time
        x = rest.pop(0)
        if x == "--instance":
            rest = rest[1:]
        elif not x.startswith("--instance="):
            args.append(x)
    if len(args) >= 2 and args[0] == "--repo":   # set the repo, then start (or tell the running copy)
        set_repo(args[1])
        args = args[2:]
        restart = True
    else:
        restart = False
    cmd = args[0] if args else ""
    mutex = kernel32.CreateMutexW(None, False, f"Local\\{APP_ID}")
    running = kernel32.GetLastError() == 183
    if cmd == "ensure":
        # used by the logon task: start it unless it already runs or "Start with Windows" is off
        if running or not load_json(STATE_PATH, DEFAULT_STATE)["autostart"]:
            return
        cmd = ""
    if running or cmd in ("peek", "refresh", "quit", "selftest", "place"):
        # already running (or a command for the running one): pass it on, never start a second copy
        ok = send_command("reload" if restart else (cmd or "peek"))
        if cmd or restart:
            print("sent" if ok else "widget not running")
        return
    with open(PID_PATH, "w") as f:
        f.write(str(os.getpid()))
    sys.excepthook = lambda t, v, tb: log("".join(traceback.format_exception(t, v, tb)))

    if not os.path.exists(CONFIG_PATH):
        save_json(CONFIG_PATH, DEFAULT_CONFIG)
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_ID)
    except Exception:
        pass

    app = QApplication(sys.argv[:1])
    app.setApplicationName(APP_NAME)
    app.setQuitOnLastWindowClosed(False)
    app.setStyleSheet(MENU_QSS)

    cfg = load_json(CONFIG_PATH, DEFAULT_CONFIG)
    if not resolve_repo(cfg):          # first run: ask once, keep it in config.json
        spec = ask_repo()
        if not spec:
            return
        set_repo(spec)
        cfg = load_json(CONFIG_PATH, DEFAULT_CONFIG)
        resolve_repo(cfg)
    set_hotkey(cfg)
    state = load_json(STATE_PATH, DEFAULT_STATE)
    if state["repo"] and state["repo"] != cfg["repo_url"]:
        state.update(known={}, colors={})   # another repo: its branches are not "new"
    state["repo"] = cfg["repo_url"]
    w = Widget(cfg, state)
    app.setWindowIcon(w._icon())
    QLocalServer.removeServer(APP_ID)
    server = QLocalServer(app)

    def on_conn():
        sock = server.nextPendingConnection()

        def on_ready():
            cmd = bytes(sock.readAll().data()).decode("utf-8", "replace")
            # Run it from the event loop, not inside the socket's signal: a command that pumps events
            # (selftest) let the socket be deleted under its own readyRead, and the heap broke (2026-12-17).
            QTimer.singleShot(0, lambda: w.handle_command(cmd))

        sock.readyRead.connect(on_ready)
        sock.disconnected.connect(sock.deleteLater)

    server.newConnection.connect(on_conn)
    if not server.listen(APP_ID):
        log(f"ipc listen failed: {server.errorString()}")
    w.show()
    w.apply_layer()
    if state["autostart"]:
        set_autostart(True)
    w.refresh(fetch=False, prs=False)   # local copy right away
    QTimer.singleShot(400, lambda: w.refresh(True, True))
    w.poll.start()
    w.tick.start()
    log(f"started pid {os.getpid()}")
    code = app.exec()
    kernel32.CloseHandle(mutex)
    sys.exit(code)


if __name__ == "__main__":
    main()
