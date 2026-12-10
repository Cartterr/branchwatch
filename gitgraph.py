"""Git data + layout for Branchwatch (no Qt in here).

Reads a commits-only bare clone (`git clone --bare --filter=tree:0`), so a fetch
moves a few KB and `git log` never needs trees or blobs.

Layout: time flows left to right (git --date-order, oldest at x=0). Each commit
belongs to one "segment" (a branch's first-parent chain). The main branch sits on
lane 0; the other segments get lanes above (+) and below (-) by interval
allocation. Long linear runs with nothing attached collapse into one pill.
"""
from __future__ import annotations

import os
import re
import shutil
import stat
import subprocess
from collections import defaultdict
from dataclasses import dataclass, field

US, RS = "\x1f", "\x1e"
NO_WINDOW = 0x08000000 if os.name == "nt" else 0


def git(repo: str, *args: str, timeout: int = 60) -> str:
    env = dict(os.environ, GIT_TERMINAL_PROMPT="0", GCM_INTERACTIVE="never")
    out = subprocess.run(
        ["git", "-C", repo, *args],
        capture_output=True, timeout=timeout, env=env, creationflags=NO_WINDOW,
    )
    if out.returncode != 0:
        raise RuntimeError(out.stderr.decode("utf-8", "replace").strip() or f"git {args[0]} failed")
    return out.stdout.decode("utf-8", "replace")


def ensure_clone(repo: str, url: str) -> None:
    """Make `repo` a commits-only bare clone of `url` (re-clone if it points somewhere else)."""
    if os.path.isdir(os.path.join(repo, "objects")):
        try:
            current = git(repo, "config", "--get", "remote.origin.url").strip()
        except RuntimeError:
            current = url
        if current == url:
            return
        shutil.rmtree(repo, onerror=lambda fn, path, _: (os.chmod(path, stat.S_IWRITE), fn(path)))
    os.makedirs(os.path.dirname(repo), exist_ok=True)
    env = dict(os.environ, GIT_TERMINAL_PROMPT="0", GCM_INTERACTIVE="never")
    subprocess.run(["git", "clone", "--bare", "--filter=tree:0", "-q", url, repo],
                   check=True, capture_output=True, env=env, creationflags=NO_WINDOW, timeout=300)
    git(repo, "config", "remote.origin.fetch", "+refs/heads/*:refs/heads/*")


def fetch(repo: str) -> None:
    git(repo, "fetch", "--prune", "--quiet", "origin", timeout=90)


# ----------------------------------------------------------------------------- data

@dataclass
class Commit:
    sha: str
    parents: list[str]
    author: str
    email: str
    atime: int          # author date (what people mean by "when")
    ctime: int          # committer date
    subject: str
    x: int = -1         # column (-1 = hidden inside a pill)
    seg: int = -1
    children: list[tuple[str, int]] = field(default_factory=list)  # (child sha, parent index)


@dataclass
class Branch:
    name: str
    sha: str
    ctime: int
    ahead: int = 0
    behind: int = 0


@dataclass
class Segment:
    id: int
    name: str
    kind: str                     # "main" | "branch" | "merged"
    commits: list[str] = field(default_factory=list)   # oldest -> newest
    base: str | None = None       # fork parent on another segment
    ref: str | None = None        # live branch name, if any
    pr: int | None = None         # PR number that merged it, if known
    merged_into: str | None = None
    lane: int = 0
    color: int = 0
    start: int = 0
    end: int = 0


@dataclass
class Pill:
    x: int
    seg: int
    shas: list[str]               # oldest -> newest


@dataclass
class Graph:
    commits: dict[str, Commit]
    order: list[str]              # oldest -> newest (date order)
    segments: list[Segment]
    branches: dict[str, Branch]
    tips: dict[str, list[str]]    # sha -> branch names pointing at it
    pills: list[Pill]
    columns: list                 # x -> Commit | Pill
    main: str
    lanes: tuple[int, int]        # (min lane, max lane)
    truncated: bool
    flags: list = field(default_factory=list)   # (tip sha, lane) for mid-lane branch tips
    colors: dict = field(default_factory=dict)  # segment name -> colour index (0 = main)


def read_repo(repo: str, max_commits: int = 600) -> tuple[list[Commit], dict[str, Branch], str]:
    raw = git(repo, "for-each-ref", "refs/heads",
              f"--format=%(refname:short){US}%(objectname){US}%(committerdate:unix)")
    branches: dict[str, Branch] = {}
    for line in raw.splitlines():
        name, sha, ct = line.split(US)
        branches[name] = Branch(name, sha, int(ct or 0))
    try:
        main = git(repo, "symbolic-ref", "--short", "HEAD").strip()
    except RuntimeError:
        main = "main"
    if main not in branches:
        main = "main" if "main" in branches else ("master" if "master" in branches else next(iter(branches), "main"))

    log = git(repo, "log", "--branches", "--date-order", f"-n{max_commits}",
              f"--format=%H{US}%P{US}%an{US}%ae{US}%at{US}%ct{US}%s{RS}")
    commits = []
    for rec in log.split(RS):
        rec = rec.strip("\n")
        if not rec:
            continue
        sha, parents, an, ae, at, ct, subj = rec.split(US, 6)
        commits.append(Commit(sha, parents.split(), an, ae, int(at), int(ct), subj))
    commits.reverse()  # oldest -> newest

    # ahead / behind main for every branch (cheap: commit graph only)
    for b in branches.values():
        if b.name == main:
            continue
        try:
            left, right = git(repo, "rev-list", "--left-right", "--count", f"{main}...{b.name}").split()
            b.behind, b.ahead = int(left), int(right)
        except (RuntimeError, ValueError):
            pass
    return commits, branches, main


MERGE_PATTERNS = [
    re.compile(r"Merge pull request #(?P<pr>\d+) from [^/\s]+/(?P<name>\S+)"),
    re.compile(r"Merge (?:remote-tracking )?branch '(?:origin/)?(?P<name>[^']+)'"),
    re.compile(r"Merge (?P<name>[\w./-]+) into "),
]


def parse_merge(subject: str) -> tuple[str | None, int | None]:
    for pat in MERGE_PATTERNS:
        m = pat.search(subject)
        if m:
            pr = m.groupdict().get("pr")
            return m.group("name"), int(pr) if pr else None
    return None, None


def build(commits: list[Commit], branches: dict[str, Branch], main: str,
          collapse_min: int = 3, label_cols=lambda names: 0, nocollapse=frozenset(),
          trunks=("main", "master", "develop", "trunk", "release/*"), truncated: bool = False,
          colors: dict | None = None, ncolors: int = 8) -> Graph:
    import fnmatch
    by = {c.sha: c for c in commits}
    for c in commits:
        for i, p in enumerate(c.parents):
            if p in by:
                by[p].children.append((c.sha, i))

    tips: dict[str, list[str]] = defaultdict(list)
    for b in sorted(branches.values(), key=lambda b: (b.name != main, b.name)):
        if b.sha in by:
            tips[b.sha].append(b.name)

    segments: list[Segment] = []

    def chain(sha):
        out = []
        while sha in by and by[sha].seg < 0:
            out.append(sha)
            ps = by[sha].parents
            sha = ps[0] if ps else None
        return out, sha

    def claim(start, seg: Segment):
        shas, stop = chain(start)
        for s in shas:
            by[s].seg = seg.id
        seg.commits = list(reversed(shas))
        seg.base = stop if stop in by else None
        segments.append(seg)

    if main in branches and branches[main].sha in by:
        claim(branches[main].sha, Segment(0, main, "main", ref=main))

    # live branches, greedily: integration-like names first, then the chain that absorbed
    # the most merges (it is the one others were merged into), then the longest chain
    def priority(n):
        shas = chain(branches[n].sha)[0]
        trunk = any(fnmatch.fnmatch(n, t) for t in trunks)
        merges = sum(1 for s in shas if len(by[s].parents) > 1)
        return (trunk, merges, len(shas), branches[n].ctime)

    pending = {n for n, b in branches.items() if n != main and b.sha in by}
    while pending:
        best = max(pending, key=priority)
        pending.discard(best)
        if by[branches[best].sha].seg >= 0:
            continue  # tip sits on another segment (fully merged / same commit)
        claim(branches[best].sha, Segment(len(segments), best, "branch", ref=best))

    # deleted branches that reach us through merge commits
    changed = True
    while changed:
        changed = False
        for c in reversed(commits):
            if c.seg < 0:
                continue
            for p in c.parents[1:]:
                if p in by and by[p].seg < 0:
                    name, pr = parse_merge(c.subject)
                    claim(p, Segment(len(segments), name or "merged branch", "merged", pr=pr, merged_into=c.sha))
                    changed = True
    for c in commits:  # anything left (should not happen): own segment each
        if c.seg < 0:
            claim(c.sha, Segment(len(segments), "?", "merged"))

    # PR numbers / merge targets for live segments, from the merge commits
    for c in commits:
        for p in c.parents[1:]:
            if p in by:
                seg = segments[by[p].seg]
                name, pr = parse_merge(c.subject)
                if seg.commits and seg.commits[-1] == p and seg.merged_into is None:
                    seg.merged_into = c.sha
                    if pr and seg.pr is None:
                        seg.pr = pr

    # ---- columns, with long plain runs collapsed into pills
    def plain(c: Commit, prev: Commit | None, nxt: Commit | None) -> bool:
        if c.sha in tips or c.sha in nocollapse or prev is None or nxt is None:
            return False
        if len(c.parents) != 1 or c.parents[0] != prev.sha or prev.seg != c.seg:
            return False
        return len(c.children) == 1 and c.children[0][0] == nxt.sha and nxt.seg == c.seg

    columns: list = []
    pills: list[Pill] = []
    i, n = 0, len(commits)
    while i < n:
        j = i
        while j < n and plain(commits[j], commits[j - 1] if j else None, commits[j + 1] if j + 1 < n else None):
            j += 1
        if j - i >= collapse_min:
            pill = Pill(len(columns), commits[i].seg, [c.sha for c in commits[i:j]])
            pills.append(pill)
            columns.append(pill)
            i = j
            continue
        if j > i:
            for c in commits[i:j]:
                c.x = len(columns)
                columns.append(c)
            i = j
            continue
        commits[i].x = len(columns)
        columns.append(commits[i])
        i += 1

    pill_of = {s: p for p in pills for s in p.shas}

    def xof(sha):
        if sha in pill_of:
            return pill_of[sha].x
        return by[sha].x

    # ---- spans
    for seg in segments:
        first = xof(seg.commits[0])
        seg.start = xof(seg.base) if seg.base else first - 1
        seg.end = xof(seg.commits[-1])
        for s in seg.commits:
            for child, idx in by[s].children:
                if idx > 0:  # merge edge travels on the parent's lane
                    seg.end = max(seg.end, xof(child))
        if seg.commits[-1] in tips:
            seg.end = max(seg.end, xof(seg.commits[-1]) + label_cols(tips[seg.commits[-1]]))

    # ---- lanes: main = 0, others closest free lane on the side of their base
    occupied: dict[int, list[tuple[int, int]]] = defaultdict(list)
    if segments and segments[0].kind == "main":
        occupied[0].append((-10**9, 10**9))
    # newest work first, so recent branches hug main and old history takes the outer lanes;
    # a branch waits until the branch it forked from has its lane (keeps nesting on one side)
    remaining = [s for s in segments if s.kind != "main" or s.id != 0]
    done = {0} if segments and segments[0].kind == "main" else set()
    order = []
    while remaining:
        ready = [s for s in remaining if s.base is None or by[s.base].seg in done] or remaining
        nxt = max(ready, key=lambda s: (s.end, s.start))
        remaining.remove(nxt)
        order.append(nxt)
        done.add(nxt.id)
    assigned: set[int] = set(done - {s.id for s in order})
    for seg in order:
        base_seg = by[seg.base].seg if seg.base else 0
        base_lane = segments[base_seg].lane if base_seg in assigned or base_seg == 0 else 0
        assigned.add(seg.id)
        side = 1 if base_lane >= 0 else -1
        cands = [l for k in range(1, 40) for l in (k, -k)]
        cands.sort(key=lambda l: ((l > 0) != (side > 0) if base_lane else 0,
                                  abs(l - base_lane), -l if side > 0 else l))
        for lane in cands:
            if all(seg.end + 1 < a or seg.start - 1 > b for a, b in occupied[lane]):
                seg.lane = lane
                occupied[lane].append((seg.start, seg.end))
                break

    # branches whose tip sits in the middle of another lane get a flag label on the
    # nearest free lane (away from main first), joined to the commit by a short stem
    flags: list[tuple[str, int]] = []
    for sha, names_at in sorted(tips.items(), key=lambda kv: -by[kv[0]].x):  # newest first, like the lanes
        seg = segments[by[sha].seg]
        if seg.commits[-1] == sha or by[sha].x < 0:
            continue
        x0 = by[sha].x
        x1 = x0 + label_cols(names_at)
        home = seg.lane
        away = 1 if home >= 0 else -1
        cands = sorted((l for k in range(1, 40) for l in (home + k, home - k)),
                       key=lambda l: (abs(l - home), 0 if (l - home) * away > 0 else 1))
        for lane in cands:
            if all(x1 + 1 < a or x0 - 1 > b for a, b in occupied[lane]):
                occupied[lane].append((x0, x1))
                flags.append((sha, lane))
                break

    # colours: one per branch name, kept forever once given (`colors` comes back from the
    # caller); a new name gets a colour no neighbour uses (same lane, or near lanes and close in
    # time). main = 0, the rest 1..ncolors.
    colors = dict(colors or {})
    if segments and segments[0].kind == "main":
        colors[segments[0].name] = 0
    done_segs = [segments[0]] if segments and segments[0].kind == "main" else []
    for seg in order:
        if seg.name not in colors:
            near = [o for o in done_segs if o.lane == seg.lane or (
                abs(o.lane - seg.lane) <= 2 and o.start - 8 <= seg.end and seg.start - 8 <= o.end)]
            taken = {colors.get(o.name) for o in near}
            use = {k: sum(1 for v in colors.values() if v == k) for k in range(1, ncolors + 1)}
            free = [k for k in range(1, ncolors + 1) if k not in taken]
            colors[seg.name] = min(free or use, key=lambda k: (use[k], k))
        seg.color = colors[seg.name]
        done_segs.append(seg)
    for seg in segments:
        seg.color = colors.setdefault(seg.name, 1)
    lanes = [s.lane for s in segments] + [l for _, l in flags] or [0]

    return Graph(by, [c.sha for c in commits], segments, branches, dict(tips), pills, columns,
                 main, (min(lanes), max(lanes)), truncated=truncated, flags=flags,
                 colors={s.name: colors[s.name] for s in segments})


if __name__ == "__main__":
    import sys
    repo = sys.argv[1]
    cs, bs, main = read_repo(repo)
    g = build(cs, bs, main, label_cols=lambda names: len(" · ".join(names)) * 7 // 26 + 2)
    print("commits", len(cs), "columns", len(g.columns), "pills", len(g.pills), "lanes", g.lanes)
    for s in g.segments:
        print(f"{s.id:3} lane {s.lane:+3} c{s.color} x[{s.start:3},{s.end:3}] {s.kind:6} n={len(s.commits):3} "
              f"pr={s.pr} {s.name}")
    for sha, lane in g.flags:
        print("flag", sha[:7], "lane", lane, "x", g.commits[sha].x, g.tips[sha])
