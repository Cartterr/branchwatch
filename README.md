<div align="center">

<img src="docs/logo.png" width="88" alt="Branchwatch logo">

# Branchwatch

**Your GitHub repo's live branch graph, right on your Windows desktop.**<br>
Transparent and light on resources. It tells you as soon as someone pushes a new branch.

[![Windows 10 | 11](https://img.shields.io/badge/Windows-10%20%7C%2011-0078D6?logo=windows11&logoColor=white)](#-install)
[![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-3776AB?logo=python&logoColor=white)](#-install)
[![Qt for Python](https://img.shields.io/badge/Qt-PySide6-41CD52?logo=qt&logoColor=white)](https://doc.qt.io/qtforpython-6/)
[![Idle CPU](https://img.shields.io/badge/idle%20CPU-~0.2%25-2EA043)](#-performance)
[![License: MIT](https://img.shields.io/badge/License-MIT-F2CC60)](LICENSE)

<br>

<img src="docs/hero.png" alt="Branchwatch on a dark wallpaper: main in green, feature branches on their own lanes with rounded merge curves, PR numbers on the labels and a yellow NEW chip on a branch created today" width="100%">

</div>

<br>

The graph reads like a metro map. `main` runs through the middle in green and every branch gets its own coloured lane. Forks and merges are drawn as smooth curves, and the newest commits sit on the right. Branchwatch checks the repo every minute. When a branch appears, you get a Windows notification and the widget pops up above your windows for a few seconds, then goes back behind them.

<div align="center">
  <img src="docs/demo.gif" alt="Animated demo: hovering a collapsed +3 pill lists the commits inside it, then hovering commits along two branches shows each commit's title, author, date and time" width="86%">
  <br><sub>Hover a <code>+N</code> pill to see the commits it hides. Hover a commit for its title, author, date and time.</sub>
</div>

## ✨ Features

| Feature | What you get |
| --- | --- |
| 🌿 **Live branch graph** | Metro-style lanes, rounded fork and merge curves, PR numbers and states on the branch labels. Commits from the last 24 h glow. |
| 🔔 **New-branch alerts** | Windows notification, a pulse on the new tip and a `NEW` chip for 24 h. The widget also pops above your windows for about 12 s, without taking focus. |
| 💬 **PR activity column** | On the right, under the sync status: each open PR's review state (changes requested, approved, waiting), then the latest reviews, comments, code comments and replies with who wrote them and when. New ones from other people get a dot, a `N NEW` chip and a toast; hover for the full comment, click to open it on GitHub. Needs `gh`. |
| 🖱️ **Hover for details** | **Commits:** title, author with their GitHub profile picture, date and time, how long ago, SHA. **`+N` pills:** the commits inside and who wrote them. **Branch labels:** last commit, ahead/behind `main` and the PR. |
| 🪟 **Made for the desktop** | Transparent background that stays readable on light and dark wallpapers. Sits behind your windows; press **Ctrl+Alt+W** to bring it to the front. |
| 🧠 **Readable history** | Long linear runs collapse into `+N` pills (click to expand). Branches that were merged and deleted keep their names, read from the merge commits. Each branch keeps its colour. |
| 🪶 **Lightweight** | Commits-only clone (a fetch moves a few KB), repaints only when something changes, about 0.2 % of one CPU core when idle. |

<table>
  <tr>
    <td width="50%"><img src="docs/hover.png" alt="Hover card for a commit: branch name, short SHA, commit title, the author with a small round avatar, date and time, and how long ago"></td>
    <td width="50%"><img src="docs/pill.png" alt="Hover card for a +3 pill: the time range, the authors and the three commit titles inside it"></td>
  </tr>
  <tr>
    <td align="center"><sub>Commit card</sub></td>
    <td align="center"><sub>Collapsed commits, one hover away</sub></td>
  </tr>
  <tr>
    <td width="50%"><img src="docs/light.png" alt="The transparent widget on a light pastel wallpaper"></td>
    <td width="50%"><img src="docs/glass.png" alt="The widget with the dark glass background on a light wallpaper"></td>
  </tr>
  <tr>
    <td align="center"><sub>Transparent, on a light wallpaper</sub></td>
    <td align="center"><sub>Dark glass background</sub></td>
  </tr>
</table>

## 🚀 Install

You need **Windows 10 or 11**, **[Python 3.10+](https://www.python.org/downloads/)** and **[Git](https://git-scm.com/download/win)**.
The **[GitHub CLI](https://cli.github.com/)** (`gh`) is optional: it adds the PR chips and signs you in to private repos.

```powershell
git clone https://github.com/Cartterr/branchwatch.git
cd branchwatch
python -m venv .venv
.venv\Scripts\pip install -r requirements.txt
.\Start-Branchwatch.cmd
```

On first start it asks which repository to follow (`owner/name` or any clone URL). It then adds itself to **Start with Windows**; you can turn that off in its menu.

<details>
<summary><b>Private repositories</b></summary>

<br>

Branchwatch uses your normal git credentials. The easiest way is to let `gh` handle them:

```powershell
gh auth login
gh auth setup-git
```

</details>

## 🖱️ Using it

| Do this | What happens |
| --- | --- |
| **Hover** a commit, pill or label | A card with the details (see above) |
| **Click** a commit | Opens the commit on GitHub |
| **Click** a label | Opens its pull request, or the branch if it has none |
| **Shift + click** a label | Compares the branch with `main` on GitHub |
| **Click** a `+N` pill | Expands the commits inside it |
| **Mouse wheel** | Scrolls back in time; it slides back to the newest commits after 90 s |
| **Double-click** empty space | Jumps to the newest commits |
| **Drag** the widget | Moves it; the spot is kept for each set of monitors (see below) |
| **Drag any edge or corner** | Resizes it, wider or taller; the size and position survive restarts and reboots |
| **Shift + wheel** | Scrolls up and down when you made the widget shorter than its branches |
| **Double-click** the top or bottom edge | Goes back to fitting the height to the branches on screen |
| **Ctrl + Alt + W**, or click the tray icon | Brings the widget to the front for a few seconds |
| **Right-click** | Copy SHA, title or branch name, and all the options below |

**Options** (right-click or tray menu): transparent, dark glass or frosted glass background · window layer (on the desktop, always on top, or a normal window) · lock position and size · fit the height to the branches · notifications for new branches and for new commits · pop up on new branches · start with Windows · change repository.

## ⚙️ Configuration

Settings live in `config.json` next to the script (created on first start, see [`config.example.json`](config.example.json)):

| Key | Default | Meaning |
| --- | --- | --- |
| `activity_days` | `21` | How far back the PR activity column looks |
| `repo` | | GitHub `owner/name`, or any git clone URL (links and PR chips need GitHub) |
| `title` | repo name | Title in the header |
| `poll_seconds` | `60` | How often to `git fetch` |
| `pr_poll_seconds` | `300` | How often to refresh pull requests (needs `gh`) |
| `max_commits` | `600` | How much history to draw |
| `new_badge_hours` | `24` | How long a new branch keeps its `NEW` chip |
| `recent_glow_hours` | `24` | Commits newer than this glow |
| `return_to_newest_seconds` | `90` | When to slide back after you scroll into the past |
| `trunk_branches` | `main, master, develop, trunk, release/*` | Long-lived branches (glob patterns) that keep their commits ahead of feature branches |
| `hotkey` | `W` | Letter or digit for the Ctrl+Alt hotkey that brings the widget to the front |

Window position and size, options, known branches and branch colours are kept in `data/state.json`; the log is `data/widget.log`.

**Frosted glass.** Background → "Frosted glass (blurred desktop)" puts the wallpaper behind the widget under a
light blur, with a soft tint, fine grain and a faint light along the top edge. The glass gets darker only while
the mouse is on the top bar (the handle to drag it by, with a move cursor), not when you hover the graph. The
blur comes from the desktop itself (wallpaper and icons, rendered without any windows), grabbed again when the
wallpaper or the monitors change and every 3 minutes; it costs about 0.1 s each time the desktop really changed.
`blur_px` in `state.json` sets the strength (default 10).

**Several monitors.** The widget remembers where you dragged it for each set of connected monitors, by monitor
(maker, model and serial, so it doesn't matter that Windows renumbers `DISPLAYn`). A second screen that shows up a
few seconds after logon, or drops out while it sleeps, no longer pulls the widget to the main screen for good:
once the monitors settle it goes back to your spot on that screen. Only your own drags and resizes change the
spot. `branchwatch.pyw place` puts it back by hand.

### More than one repository

Each extra widget is an instance with its own folder `instances/NAME/` (`config.json`, `state.json`, clone and log), its own hotkey and its own "Start with Windows" entry:

```powershell
.venv\Scripts\pythonw.exe branchwatch.pyw --instance second --repo owner/other
```

Give it a free hotkey letter in `instances/second/config.json`. Every command below also takes `--instance NAME`.

### Command line

```powershell
.venv\Scripts\pythonw.exe branchwatch.pyw --repo owner/name
```

| Argument | What it does |
| --- | --- |
| `--repo owner/name` | Follow another repository (also works while the widget is running) |
| `peek` | Bring the widget to the front for a few seconds |
| `refresh` | Fetch right now |
| `quit` | Close the widget |
| `ensure` | Start it unless it already runs or "Start with Windows" is off (for a logon task) |
| `--instance NAME` | Act on that instance instead of the first widget |

Running `Start-Branchwatch.cmd` again while the widget is open just brings it to the front: only one copy of each instance ever runs.

## 🔍 How it works

```mermaid
flowchart LR
    GH[("GitHub")] -- "git fetch<br/>every 60 s" --> R["data/repo.git<br/>commits only"]
    GH -. "gh pr list<br/>every 5 min" .-> P["PRs and<br/>avatars"]
    R --> L["gitgraph.py<br/>layout"]
    P --> L
    L --> W["branchwatch.pyw<br/>widget, tray, alerts"]
```

- **Data.** A bare, treeless clone (`git clone --bare --filter=tree:0`) holds only commits, so `git log` never needs file contents and a fetch is tiny.
- **Layout** (`gitgraph.py`, no Qt). Columns follow `git log --date-order`. Each branch owns its first-parent chain, and trunk branches claim theirs first. Branches that were merged and deleted come back from the merge commits (`Merge pull request #12 from owner/branch`, `Merge branch 'x'`). Lanes are handed out newest first around `main`, runs of 3 or more plain commits fold into pills, and colours are chosen so that neighbouring lanes never match.
- **Avatars.** Each author's GitHub profile picture is looked up once (through `gh`, or the public API without it) and cached in `data/avatars`. Authors whose email isn't on a GitHub account get a coloured initials badge.
- **Drawing** (`branchwatch.pyw`). Qt for Python (PySide6-Essentials) paints with `QPainter` into a cached image, so hover effects don't recompute the graph. A few Win32 calls (`ctypes`) keep the window on the desktop layer, stop it from taking focus and register the hotkey.

## ⚡ Performance

Measured on a laptop following a real repo with 220 commits and 18 branches:

| Measure | Result |
| --- | --- |
| CPU when idle | **0.17 %** of one core (75 s sample, including one fetch) |
| Memory | **50 MB** private, about 100 MB working set |
| Network | a few KB per fetch; the first clone of that repo was about 250 KB |
| GPU | none of its own: Windows composites it like any other window |

## 🗂️ Project layout

```text
branchwatch.pyw          the widget (UI, tray, notifications, hotkey)
gitgraph.py              git reading and graph layout, no Qt
Start-Branchwatch.cmd    starts it without a console window
config.example.json      sample settings
tools/demo_repo.py       builds a fake repo (acme/orbit) for screenshots
tools/screenshots.py     renders every image in docs/ offscreen from that repo
```

To regenerate the screenshots: `.venv\Scripts\python tools\screenshots.py` (the GIF also needs `ffmpeg` on PATH).

## 🧹 Uninstall

Right-click the widget, untick **Start with Windows**, choose **Quit**, then delete the folder.

## 📄 License

[MIT](LICENSE)
