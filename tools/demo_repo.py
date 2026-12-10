"""Build a small fake repository ("acme/orbit") for the README screenshots.

    python tools/demo_repo.py <out-dir>

Creates <out-dir>/orbit.git: about five weeks of empty commits by made-up people, with
feature branches merged through pull requests (branch deleted afterwards, like GitHub
does), two open PRs, a release branch and one branch created a few hours ago.
Dates are relative to now, so the screenshots always look fresh.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import time

PEOPLE = {
    "maya": ("Maya Chen", "maya@example.com"),
    "leo": ("Leo Duarte", "leo@example.com"),
    "priya": ("Priya Nair", "priya@example.com"),
    "sam": ("Sam Okafor", "sam@example.com"),
    "ines": ("Inés Vidal", "ines@example.com"),
}

# (hours ago, action, branch, author, text)
#   commit: a commit on <branch>        branch: create <branch> from <text>
#   merge:  merge <text> into <branch> as a GitHub PR merge commit, then delete <text>
H = 24
STORY = [
    (34 * H, "commit", "main", "maya", "Initial commit"),
    (33 * H, "commit", "main", "maya", "Add project scaffolding"),
    (33 * H - 5, "commit", "main", "leo", "Set up CI workflow"),
    (32 * H, "commit", "main", "maya", "Add README and license"),
    (31 * H, "branch", "feature/auth", "", "main"),
    (31 * H - 2, "commit", "feature/auth", "priya", "Add login screen"),
    (30 * H, "commit", "feature/auth", "priya", "Wire the auth API"),
    (29 * H, "commit", "feature/auth", "priya", "Handle expired tokens"),
    (28 * H, "merge", "main", "maya", "feature/auth#3"),
    (27 * H, "commit", "main", "leo", "Bump dependencies"),
    (26 * H, "commit", "main", "sam", "Fix flaky upload test"),
    (25 * H, "branch", "feature/onboarding", "", "main"),
    (25 * H - 3, "commit", "feature/onboarding", "ines", "Sketch the onboarding flow"),
    (24 * H, "branch", "fix/login-timeout", "", "main"),
    (24 * H - 2, "commit", "fix/login-timeout", "sam", "Raise the login timeout to 30 s"),
    (23 * H, "commit", "feature/onboarding", "ines", "Add welcome screens"),
    (23 * H - 4, "commit", "fix/login-timeout", "sam", "Retry once on a slow network"),
    (22 * H, "merge", "main", "leo", "fix/login-timeout#7"),
    (21 * H, "commit", "feature/onboarding", "ines", "Skip onboarding for returning users"),
    (20 * H, "commit", "feature/onboarding", "maya", "Polish onboarding copy"),
    (19 * H, "merge", "main", "maya", "feature/onboarding#6"),
    (18 * H, "branch", "release/1.0", "", "main"),
    (18 * H - 2, "commit", "release/1.0", "leo", "Prepare the 1.0 release"),
    (17 * H, "commit", "release/1.0", "leo", "Update the changelog"),
    (16 * H, "commit", "main", "sam", "Refactor the settings store"),
    (15 * H, "commit", "main", "priya", "Add a telemetry opt-out"),
    (15 * H - 3, "branch", "feature/offline-sync", "", "main"),
    (15 * H - 5, "commit", "feature/offline-sync", "leo", "Queue writes while offline"),
    (14 * H, "branch", "feature/search", "", "main"),
    (14 * H - 1, "commit", "feature/search", "priya", "Add a search index"),
    (13 * H, "commit", "feature/offline-sync", "leo", "Persist the queue to disk"),
    (13 * H - 6, "commit", "feature/search", "priya", "Search as you type"),
    (12 * H, "commit", "feature/search", "ines", "Highlight matches"),
    (11 * H, "merge", "main", "maya", "feature/search#15"),
    (10 * H, "commit", "feature/offline-sync", "leo", "Replay the queue on reconnect"),
    (10 * H - 1, "commit", "feature/offline-sync", "leo", "Batch queued writes"),
    (10 * H - 2, "commit", "feature/offline-sync", "leo", "Compress sync payloads"),
    (10 * H - 3, "commit", "feature/offline-sync", "priya", "Handle 409 responses"),
    (10 * H - 4, "commit", "feature/offline-sync", "leo", "Add sync integration tests"),
    (9 * H, "branch", "feature/dark-mode", "", "main"),
    (9 * H - 2, "commit", "feature/dark-mode", "ines", "Add theme tokens"),
    (8 * H, "commit", "feature/offline-sync", "leo", "Resolve write conflicts"),
    (8 * H - 4, "commit", "main", "sam", "Improve startup time"),
    (7 * H, "commit", "feature/dark-mode", "ines", "Dark palette for all screens"),
    (6 * H, "branch", "docs/api-guide", "", "main"),
    (6 * H - 1, "commit", "docs/api-guide", "maya", "Start the API guide"),
    (6 * H - 5, "commit", "feature/offline-sync", "leo", "Show the sync status"),
    (5 * H, "branch", "fix/memory-leak", "", "main"),
    (5 * H - 2, "commit", "fix/memory-leak", "sam", "Release image caches on close"),
    (5 * H - 6, "commit", "docs/api-guide", "maya", "Document the sync endpoints"),
    (4 * H, "commit", "fix/memory-leak", "sam", "Add a leak regression test"),
    (4 * H - 3, "commit", "feature/dark-mode", "ines", "Follow the system theme"),
    (3 * H, "merge", "main", "leo", "fix/memory-leak#17"),
    (3 * H - 4, "commit", "feature/offline-sync", "leo", "Retry with backoff"),
    (2 * H, "commit", "main", "priya", "Update translations"),
    (2 * H - 3, "commit", "feature/dark-mode", "ines", "Fix contrast on charts"),
    (1 * H + 6, "commit", "feature/offline-sync", "leo", "Sync settings too"),
    (1 * H, "commit", "main", "maya", "Tidy up logging"),
    (5, "branch", "fix/crash-on-resume", "", "main"),
    (4, "commit", "fix/crash-on-resume", "sam", "Guard against a null session on resume"),
    (2, "commit", "fix/crash-on-resume", "sam", "Add a resume smoke test"),
]


def run(cwd, *args, env=None):
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, env=env)


def main(out: str) -> str:
    bare = os.path.join(out, "orbit.git")
    if os.path.exists(bare):
        shutil.rmtree(bare)
    os.makedirs(out, exist_ok=True)
    now = int(time.time())
    work = tempfile.mkdtemp(prefix="orbit-")
    run(work, "init", "-q", "-b", "main")
    run(work, "config", "commit.gpgsign", "false")
    current = "main"

    def env_for(who, hours):
        name, mail = PEOPLE[who]
        stamp = f"{now - int(hours * 3600)} +0000"
        return dict(os.environ, GIT_AUTHOR_NAME=name, GIT_AUTHOR_EMAIL=mail, GIT_COMMITTER_NAME=name,
                    GIT_COMMITTER_EMAIL=mail, GIT_AUTHOR_DATE=stamp, GIT_COMMITTER_DATE=stamp)

    for hours, action, branch, who, text in STORY:
        if action == "branch":
            run(work, "branch", branch, text)
            continue
        if branch != current:
            run(work, "checkout", "-q", branch)
            current = branch
        if action == "commit":
            run(work, "commit", "-q", "--allow-empty", "-m", text, env=env_for(who, hours))
        else:  # merge
            head, number = text.split("#")
            run(work, "merge", "-q", "--no-ff", "-m", f"Merge pull request #{number} from acme/{head}", head,
                env=env_for(who, hours))
            run(work, "branch", "-q", "-D", head)
    run(work, "checkout", "-q", "main")
    subprocess.run(["git", "clone", "-q", "--bare", work, bare], check=True, capture_output=True)
    shutil.rmtree(work, ignore_errors=True)
    return bare


if __name__ == "__main__":
    print(main(sys.argv[1] if len(sys.argv) > 1 else os.path.join(os.path.dirname(__file__), "..", "data", "demo")))
