"""Render the README images offscreen from the fake demo repo (no real data, no real screen).

    .venv\\Scripts\\python tools\\screenshots.py

Writes docs/hero.png, hover.png, light.png, pill.png, glass.png, logo.png and, when ffmpeg is
on PATH, docs/demo.gif (the hover card walking along the branches).
"""
from __future__ import annotations

import importlib.machinery
import os
import shutil
import subprocess
import sys
import tempfile
import time

os.environ["QT_QPA_PLATFORM"] = "offscreen"
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DOCS = os.path.join(ROOT, "docs")
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
bw = importlib.machinery.SourceFileLoader("branchwatch", os.path.join(ROOT, "branchwatch.pyw")).load_module()
gg = bw.gg
import demo_repo  # noqa: E402
from PySide6.QtCore import QPointF, QRectF, Qt  # noqa: E402
from PySide6.QtGui import (QColor, QFontDatabase, QImage, QLinearGradient, QPainter, QPainterPath,  # noqa: E402
                           QRadialGradient)
from PySide6.QtWidgets import QApplication  # noqa: E402

SCALE = 2.0
NOW = time.time()
NEW_BRANCH = "fix/crash-on-resume"


def pr(n, state, head, title, who, draft=False, base="main"):
    return {"number": n, "state": state, "isDraft": draft, "headRefName": head, "baseRefName": base,
            "title": title, "author": {"login": who}, "url": f"https://github.com/acme/orbit/pull/{n}",
            "createdAt": "2026-01-01T00:00:00Z"}


PRS = {p["headRefName"]: p for p in (
    pr(3, "MERGED", "feature/auth", "Sign-in with expiring tokens", "priya"),
    pr(6, "MERGED", "feature/onboarding", "Onboarding flow", "ines"),
    pr(7, "MERGED", "fix/login-timeout", "Longer login timeout", "sam"),
    pr(15, "MERGED", "feature/search", "Search as you type", "priya"),
    pr(17, "MERGED", "fix/memory-leak", "Release image caches", "sam"),
    pr(18, "OPEN", "feature/dark-mode", "Dark mode", "ines"),
    pr(19, "OPEN", "feature/offline-sync", "Offline sync", "leo", draft=True),
    pr(21, "OPEN", NEW_BRANCH, "Fix crash on resume", "sam"),
)}


# ---------------------------------------------------------------- wallpapers (drawn, no image files)

def wallpaper(p: QPainter, rect: QRectF, kind: str):
    if kind == "dark":
        base, blobs = ("#0b1020", "#1a1440"), [((0.15, 0.2), 0.7, "#3b2a8c", 150), ((0.85, 0.85), 0.8, "#0f5c74", 150),
                                               ((0.7, 0.1), 0.5, "#7a2f6b", 90)]
    else:
        base, blobs = ("#eef2f9", "#f9efe6"), [((0.1, 0.9), 0.8, "#b9d3ff", 200), ((0.9, 0.1), 0.7, "#ffd9bf", 200),
                                               ((0.55, 0.55), 0.5, "#e3d5ff", 150)]
    g = QLinearGradient(rect.topLeft(), rect.bottomRight())
    g.setColorAt(0, QColor(base[0]))
    g.setColorAt(1, QColor(base[1]))
    p.fillRect(rect, g)
    for (fx, fy), fr, color, alpha in blobs:
        c = QPointF(rect.left() + fx * rect.width(), rect.top() + fy * rect.height())
        rg = QRadialGradient(c, fr * max(rect.width(), rect.height()))
        col = QColor(color)
        col.setAlpha(alpha)
        rg.setColorAt(0, col)
        col.setAlpha(0)
        rg.setColorAt(1, col)
        p.fillRect(rect, rg)


# ---------------------------------------------------------------- widget setup

def make_widget(raw, background="transparent", width=820):
    cfg = dict(bw.DEFAULT_CONFIG, repo="acme/orbit")
    bw.resolve_repo(cfg)
    state = dict(bw.DEFAULT_STATE, known={n: 0 for n in raw[1]}, colors={}, background=background, width=width)
    state["known"][NEW_BRANCH] = NOW - 3 * 3600
    w = bw.Widget(cfg, state)
    w.raw, w.prs, w.last_sync, w.last_pr = raw, PRS, NOW - 40, NOW - 40
    w.resize(width, w.height())
    w.rebuild()
    w._update_scroll_range(keep_pinned=True)
    w.fit(False)
    w.show()
    QApplication.processEvents()
    return w


def grab(widget) -> QImage:
    widget.devicePixelRatioF = lambda: SCALE
    widget.layer_dirty = True
    im = QImage(int(widget.width() * SCALE), int(widget.height() * SCALE), QImage.Format.Format_ARGB32_Premultiplied)
    im.setDevicePixelRatio(SCALE)
    im.fill(Qt.GlobalColor.transparent)
    widget.render(im)
    im.setDevicePixelRatio(1)
    return im


def hover_commit(w, sha):
    w.reveal = 1.0
    w.set_hover(("commit", sha, w.g.commits[sha].seg))


def compose(w, wall: str, out: str, hover=None, pad=56, min_h=0, rounded=True):
    """The widget (and its hover card, placed like on a real screen edge) over a drawn wallpaper."""
    if hover:
        w.reveal = 1.0
        w.set_hover(hover)
    img = grab(w)
    card = grab(w.card) if (hover and w.card.isVisible()) else None
    P = int(pad * SCALE)
    cw, ch = img.width() + 2 * P, img.height() + 2 * P
    cx = cy = 0
    if card is not None:
        sh = bw.Card.SH * SCALE
        anchor = w._anchor(hover)
        cx = P + (anchor.center().x() - 30 - bw.Card.SH - w.x()) * SCALE
        cy = P + (anchor.bottom() + 8 - bw.Card.SH - w.y()) * SCALE
        cx = max(P - sh, min(cx, P + img.width() - card.width() + sh))   # stay inside like at a screen edge
        ch = max(ch, int(cy + card.height() + P - sh))
    ch = max(ch, min_h)
    canvas = QImage(cw, ch, QImage.Format.Format_ARGB32_Premultiplied)
    canvas.fill(Qt.GlobalColor.transparent)
    p = QPainter(canvas)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    if rounded:
        clip = QPainterPath()
        clip.addRoundedRect(QRectF(canvas.rect()), 14 * SCALE, 14 * SCALE)
        p.setClipPath(clip)
    wallpaper(p, QRectF(canvas.rect()), wall)
    p.drawImage(P, P, img)
    if card is not None:
        p.drawImage(int(cx), int(cy), card)
    p.end()
    canvas.save(out)
    print("saved", os.path.relpath(out, ROOT), canvas.width(), "x", canvas.height())
    if hover:
        w.set_hover(None)
        w.card.hide()
        w.reveal = 0.0
    return canvas.height()


def logo(out: str, w):
    w._icon(256).pixmap(256, 256).save(out)
    print("saved", os.path.relpath(out, ROOT))


def gif(w, out: str):
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        print("no ffmpeg: skipped", out)
        return
    tmp = tempfile.mkdtemp(prefix="bw-gif-")
    path = []
    for name in ("feature/dark-mode", NEW_BRANCH):
        seg = next(s for s in w.g.segments if s.ref == name)
        path += [sha for sha in seg.commits if w.g.commits[sha].x >= 0][-3:]
    frames = [None] + [("commit", sha, w.g.commits[sha].seg) for sha in path]
    pills = [nd for nd in w.nodes if nd["kind"] == "pill"]
    if pills:
        nd = pills[-1]
        frames.insert(1, ("pill", nd["pill"], nd["rect"], nd["seg"]))
    names = [os.path.join(tmp, f"f{i:02}.png") for i in range(len(frames))]
    h = max(compose(w, "dark", f, hover=hv, pad=24, rounded=False) for f, hv in zip(names, frames))
    for f, hv in zip(names, frames):
        compose(w, "dark", f, hover=hv, pad=24, min_h=h, rounded=False)
    vf = "scale=iw/2:-1:flags=lanczos,split[a][b];[a]palettegen=stats_mode=diff[p];[b][p]paletteuse=dither=bayer:bayer_scale=4"
    subprocess.run([ffmpeg, "-y", "-loglevel", "error", "-framerate", "0.75", "-i", os.path.join(tmp, "f%02d.png"),
                    "-vf", vf, "-loop", "0", out], check=True)
    shutil.rmtree(tmp, ignore_errors=True)
    print("saved", os.path.relpath(out, ROOT), f"{len(frames)} frames")


def main():
    app = QApplication(sys.argv[:1])
    for f in ("SegUIVar.ttf", "segoeui.ttf", "segoeuib.ttf", "seguisb.ttf"):
        path = os.path.join(r"C:\Windows\Fonts", f)
        if os.path.exists(path):
            QFontDatabase.addApplicationFont(path)
    app.setStyleSheet(bw.MENU_QSS)
    os.makedirs(DOCS, exist_ok=True)
    tmp = tempfile.mkdtemp(prefix="bw-demo-")
    raw = gg.read_repo(demo_repo.main(tmp), 600)

    w = make_widget(raw, width=980)
    tip = raw[1][NEW_BRANCH].sha
    compose(w, "dark", os.path.join(DOCS, "hero.png"))
    compose(w, "dark", os.path.join(DOCS, "hover.png"), hover=("commit", tip, w.g.commits[tip].seg))
    compose(w, "light", os.path.join(DOCS, "light.png"))
    pills = [nd for nd in w.nodes if nd["kind"] == "pill"]
    if pills:
        nd = pills[-1]
        compose(w, "light", os.path.join(DOCS, "pill.png"), hover=("pill", nd["pill"], nd["rect"], nd["seg"]))
    logo(os.path.join(DOCS, "logo.png"), w)
    w.hide()
    g = make_widget(raw, width=820)
    gif(g, os.path.join(DOCS, "demo.gif"))
    g.hide()
    glass = make_widget(raw, background="glass", width=980)
    compose(glass, "light", os.path.join(DOCS, "glass.png"))
    shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    main()
