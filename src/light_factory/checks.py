"""The rules for a change that an agent wrote. No AI is involved here.

A change that breaks a rule goes back to the worker. A change that keeps them all can still wait for
the owner: because of its files, which .github/CODEOWNERS decides, or because of its packages, which
`owner_packages` in the settings decides.
"""

from __future__ import annotations

import contextlib
import json
import re
import subprocess
import textwrap
import tomllib
from collections import defaultdict

from shared import github, lockfiles
from shared.settings import SETTINGS, FactoryError

# Where package.json and pyproject.toml list packages, and where pyproject.toml only limits their
# versions. The rest of those files are settings, such as the oldest Python that a project accepts.
PACKAGES = (
    "dependencies devDependencies optionalDependencies peerDependencies project.dependencies "
    "dependency-groups"
).split()
LIMITS = "tool.uv.constraint-dependencies"
# npm can have something else in this place: "npm:other@1.0.0" is another package, and "-" is none.
VERSION = r"(?! *-)[\w.*^~<>=| -]*"
# Characters that a page does not show, so two names can look the same. Many emoji end with
# U+FE0F, so that one is fine after anything that is not plain ASCII.
HIDDEN = re.compile(
    "[\x00-\x08\x0b-\x1f\x7f-\x9f\xad\u034f\u061c\u115f\u1160\u17b4\u17b5\u180b-\u180f"
    "\u200b-\u200f\u2028-\u202e\u2060-\u206f\u3164\ufe00-\ufe0e\ufeff\uffa0\ufff0-\ufffb"
    "\udc80-\udcff\U0001bca0-\U0001bca3\U0001d173-\U0001d17a\U000e0000-\U000e0fff]"
    "|(?<![^\x00-\x7f])\ufe0f"
)


def shortened(lines: list[str], most: int) -> list[str]:
    """The first lines, and how many there are besides them."""
    more = len(lines) - most
    return [*lines[:most], f"and {more} more"] if more > 0 else lines


class Problem(Exception):
    """Something the worker has to fix: a line that says what, and often a longer text for it."""


def check_change(base: str, commit: str) -> tuple[list[str], list[str]]:
    """Refuse what a reader cannot see in the change, and check the lockfiles for them.

    Return what changes in the lockfiles, and any reasons why the owner has to decide.
    """
    # Only into Git's store, so nothing the agent wrote is on disk where it could run.
    github.run("git", "fetch", "--depth=1", "origin", base, commit)
    refused, owner = check_files(base, commit)
    moves, waiting = [], []
    for path in lockfiles.LOCKS:
        old, new = (github.run("git", "show", f"{at}:{path}") + "\n" for at in (base, commit))
        if old != new:
            try:
                found = check_lockfile(path, old, new)
            except FactoryError as error:
                refused.append(str(error))
                continue
            for collected, more in zip((refused, moves, waiting), found, strict=True):
                collected += more
    if refused:
        raise Problem(f"A program refuses this change: {'; '.join(shortened(refused, 30))}.")
    packages = defaultdict(list)
    for why, package in dict.fromkeys(waiting):  # The two Python lockfiles have some in common.
        packages[why].append(f"`{package}`")
    owner += [f"{why}: {', '.join(shortened(names, 20))}" for why, names in packages.items()]
    return list(dict.fromkeys(moves)), owner


def check_files(base: str, commit: str) -> tuple[list[str], list[str]]:
    """Return what is refused, and why the owner has to decide."""
    refused, owner = [], []
    diff = ("git", "diff", "--no-renames")
    patch = subprocess.run([*diff, "--binary", base, commit], capture_output=True, check=True)
    for line in patch.stdout.decode(errors="surrogateescape").split("\n"):
        if line == "GIT binary patch":
            refused.append("it has a binary file")
        elif line.startswith("+") and (hidden := HIDDEN.search(line)):
            refused.append(f"it adds a hidden character: {ascii(line[: hidden.end()][-60:])}")

    # Git prints each file as ":<old mode> <new mode> ...", then its path.
    files = github.run(*diff, "--raw", "-z", base, commit).split("\0")
    for entry, path in zip(files[::2], files[1::2], strict=False):
        if HIDDEN.search(path) or not path.isprintable():
            refused.append(f"{ascii(path)} has a hidden character in its name")
        if entry.split()[1] not in ("100644", "100755", "000000"):  # 000000 is a deleted file
            refused.append(f"{path} is a link, not a file")
        if lockfiles.steers(path):
            refused.append(f"{path} steers CI, agents or Git, so a person has to change it")
        # CODEOWNERS leaves some of these files open, because a new version is no reason to wait.
        if path.endswith(("package.json", "pyproject.toml", lockfiles.NPM_MANIFEST)):
            try:
                if "000000" in entry or settings(path, base) != settings(path, commit):
                    owner.append(f"`{path}` changes more than package versions")
            except ValueError as error:
                refused.append(f"{path} cannot be read: {error}")
    return refused, owner


def settings(path: str, at: str) -> object:
    """What a version file says besides package versions: which packages, scripts and so on."""
    text = github.run("git", "show", f"{at}:{path}") + "\n"
    if path == lockfiles.NPM_MANIFEST:
        floor = rf" +[^:\n]+: [\"']?{VERSION}[\"']?"
        return re.sub(rf"(?m)^overrides:\n(?:(?:{floor}| *#.*| *)\n)*", "", text)
    data = json.loads(text) if path.endswith(".json") else tomllib.loads(text)
    take(data, LIMITS)
    return data, {place: without_versions(take(data, place)) for place in PACKAGES}


def take(table: dict, place: str) -> object:
    """Take a value out, and also a table that has nothing else in it."""
    name, _, inner = place.partition(".")
    if not inner:
        return table.pop(name, None)
    found = take(table.get(name, {}), inner)
    if table.get(name) == {}:
        del table[name]
    return found


def without_versions(listed: object) -> object:
    """Which packages a file lists, and in which list. Production does not install all of them."""
    if isinstance(listed, dict):  # npm's lists, and the groups in pyproject.toml
        return {name: without_versions(asked) for name, asked in listed.items()}
    if isinstance(listed, list):  # "name[extra]>=1,<2; marker"
        parts = (str(asked).partition(";") for asked in listed)
        return sorted((re.split("[<>=!~]", name)[0].strip(), marker) for name, _, marker in parts)
    return None if re.fullmatch(VERSION, str(listed)) else listed


def check_lockfile(
    path: str, old: str, new: str
) -> tuple[list[str], list[str], list[tuple[str, str]]]:
    """Return what is refused, what changes, and why the owner has to decide about which package.

    This compares each changed package with npm or PyPI, so it shows that a release is real, but not
    that we need it.
    """
    npm, moves, waiting = path == lockfiles.NPM_LOCK, [], []
    check = lockfiles.check_npm if npm else lockfiles.check_uv
    refused = lockfiles.too_new(check(old, new, routine=False), lockfiles.MIN_AGE_DAYS)
    before, after = (lockfiles.locked(path, text) for text in (old, new))
    changed, tested, repointed = before ^ after, before | after, {}
    if npm:
        tested = lockfiles.npm_tested(old) | lockfiles.npm_tested(new)
        repointed = lockfiles.npm_repointed(old, new)
        refused += lockfiles.npm_misplaced(old, new)
    for package in sorted({name for name, _ in changed} | repointed.keys()):
        was, now = (sorted(v for name, v in known if name == package) for known in (before, after))
        if was != now:
            moves.append(f"{package} {', '.join(was) or 'new'} → {', '.join(now) or 'removed'}")
        moves += repointed.get(package, [])
        if reason := lockfiles.held(package):
            refused.append(f"{package} is {reason}")
        if not was:
            waiting.append(("it adds packages", package))
        elif any(re.search(pattern, package) for pattern in SETTINGS.agents.owner_packages):
            waiting.append(("it changes packages that always wait for you", package))
        elif any(name == package for name, _ in changed - tested):
            waiting.append(("it changes packages that no tested app uses", package))
    if not npm:
        had, needs = python_needs(old), python_needs(new)
        for package in sorted(had.keys() & needs.keys()):
            gone, added = had[package] - needs[package], needs[package] - had[package]
            moves += [f"{package} no longer needs {need}" for need in sorted(gone)]
            moves += [f"{package} now needs {need}" for need in sorted(added)]
            # Tests cannot notice that a package is missing if only an extra asks for it.
            left_out = {n.split()[0] for n in gone} - {n.split()[0] for n in needs[package]}
            if left_out and all(package != name for name, _ in changed):
                waiting.append(("it leaves out what a package needs", package))
    return refused, moves, waiting


def python_needs(text: str) -> dict[str, set[str]]:
    """What each package in uv.lock needs, and under which condition or for which extra or group.

    This decides what gets installed. uv trusts it, and nothing here compares it with PyPI.
    """
    found = defaultdict(set)
    for package in tomllib.loads(text)["package"]:
        mine = found[package["name"]]  # stays empty for a package that needs nothing
        lists = [("", package.get("dependencies", []))]
        for kind in ("optional-dependencies", "dev-dependencies"):
            lists += package.get(kind, {}).items()
        for part, needs in lists:
            for need in needs:
                extras = "".join(f"[{extra}]" for extra in need.get("extra", []))
                line = f"{need['name']}{extras} {need.get('version', '')}".strip()
                line += f" if {need['marker']}" if "marker" in need else ""
                line += f" for {part}" if part else ""
                mine.add(ascii(line)[1:-1])  # A condition can hold any text.
    return found


def check_code_scan(repo: str, commit: str) -> list[str]:
    """Show the worker what CodeQL found, if the repository uses it and its check failed.

    Return a reason for the owner to decide if there is no result, which the worker cannot change.
    """
    scan = github.code_scan(repo, commit)
    if scan is None:
        return []
    result, found = scan
    if not result or result["conclusion"] not in ("success", "neutral", "skipped", "failure"):
        return ["CodeQL did not finish, so nobody scanned the code for security bugs"]
    if result["conclusion"] != "failure":
        return []
    listed = "\n\n".join(
        f"{one['path']}, line {one['start_line']}: {one['title'] or ''}\n{one['message']}"
        for one in found
    )
    raise Problem(
        "CodeQL finds a security bug in the change.",
        f"What it found:\n\n{textwrap.indent(listed[:12_000] or 'It lists nothing.', '> ')}\n\n"
        "If a finding is wrong, do not work around it: change nothing, and say why it is wrong.",
    )


def check_tests(repo: str, commit: str) -> None:
    """Wait for the tests on the pull request, and show the worker why each failed job failed."""
    done = github.finished_tests(repo, commit)
    if not done:
        raise FactoryError("the tests did not finish")
    if done["conclusion"] == "success":
        return
    log, jobs, ends = "", defaultdict(list), []
    with contextlib.suppress(FactoryError):  # a run that was cancelled has no log
        log = github.run("gh", "run", "view", str(done["id"]), "--repo", repo, "--log-failed")
    # Each line starts with the names of its job and its step.
    for job, line in re.findall(r"^(.*?)\t.*?\t(.*)", log, re.MULTILINE):
        jobs[job].append(line)
    for job, lines in jobs.items():
        # `gh` often prints the whole job. Its clean-up and the database's log follow the error.
        last = max((n for n, line in enumerate(lines, 1) if "##[error]" in line), default=None)
        end = "\n".join(lines[:last][-150:])[-12_000:]
        ends.append(textwrap.indent(f"{job}\n{end}", "> "))
    text = "The end of each failed job's log, up to its last error:\n\n" + "\n\n".join(ends)
    raise Problem("The tests on the pull request fail.", text)
