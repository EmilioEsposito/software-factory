"""Read, change and check the lockfiles: pnpm-lock.yaml and each uv.lock.

Only the standard library is used, so nothing that the factory updates can run in a job that merges.
"""

from __future__ import annotations

import functools
import json
import re
import sys
import time
import tomllib
import urllib.parse
import urllib.request
from collections import defaultdict
from datetime import UTC, datetime, timedelta
from pathlib import Path

from shared import github
from shared.settings import SETTINGS, FactoryError

# Each uv.lock, and the pyproject.toml beside it
UV_PROJECTS = {
    str(Path(folder, "uv.lock")): str(Path(folder, "pyproject.toml"))
    for folder in SETTINGS.updates.python
}
NPM_LOCK = "pnpm-lock.yaml"
NPM_MANIFEST = "pnpm-workspace.yaml"
# The parts of pnpm-lock.yaml that an update may change.
NPM_CHANGING = ("overrides:", "importers:", "packages:", "snapshots:")

# Every line that pnpm writes in these sections, by indentation. Nothing else is accepted, so
# reading the file line by line gives the same answer as pnpm's own YAML parser.
_NAME = r"(?:'[^'\"\\:\s]+'|[\w.^~][\w./@()+=^~-]*)"
_NPM = r"(?:@[a-z0-9~-][a-z0-9._~-]*/)?[A-Za-z0-9~-][A-Za-z0-9._~-]*"  # an npm package name
_PACKAGE = rf"(?:'{_NPM}'|(?!-){_NPM})"
_TOKEN = r"(?:'[^'\"\\\s]+'|[\w.^~][\w./@()+=^~:-]*)"  # a version, or a `link:` path
_RANGE = r"(?:'[^'\"\\]+'|[\w.^~][\w./@()+=^~:<>|* -]*)"
_MAP = r"\{(?:[^{}'\"#]|'[^'\"]*')*\}"
_LIST = r"\[(?:[^\[\]'\"#]|'[^'\"]*')*\]"
# A message in quotes, or without, or `|` with the message on the more indented lines below it.
_TEXT = r"(?:'(?:[^']|'')*'|\"(?:[^\"\\]|\\.)*\"|\|2?[+-]?|[^\s\-?:,\[\]{}#&*!|=>'\"%@`].*)"
NPM_LINES = {
    "overrides:": {2: rf"{_RANGE}: {_TOKEN}"},
    "importers:": {
        2: rf"{_NAME}:",
        4: r"(?:dependencies|devDependencies|optionalDependencies):",
        6: rf"{_PACKAGE}:",
        8: rf"specifier: {_RANGE}|version: {_TOKEN}",
    },
    "packages:": {
        2: rf"{_NAME}:",
        4: rf"(?:resolution|engines): {_MAP}|(?:cpu|os|libc): {_LIST}|hasBin: true"
        rf"|deprecated: {_TEXT}|(?:peerDependencies|peerDependenciesMeta|bundledDependencies):",
        6: rf"{_PACKAGE}: {_RANGE}|{_PACKAGE}:|- {_PACKAGE}",
        8: r"optional: true",
    },
    "snapshots:": {
        2: rf"{_NAME}:(?: \{{\}})?",
        4: r"(?:dependencies|optionalDependencies|transitivePeerDependencies):|optional: true",
        6: rf"{_PACKAGE}: {_NAME}|- {_PACKAGE}",
    },
}

PYPI = {"registry": "https://pypi.org/simple"}
UV_FILE = {"url", "hash", "size", "upload-time"}
UV_FIELDS = {
    *("name", "version", "source", "resolution-markers", "sdist", "wheels"),
    *("dependencies", "optional-dependencies"),
}
NAMES = {
    "npm": _NPM,
    "pip": r"[A-Za-z0-9]([A-Za-z0-9._-]*[A-Za-z0-9])?",
}

LOCKS = [*UV_PROJECTS, NPM_LOCK]
MANIFESTS = [*UV_PROJECTS.values(), NPM_MANIFEST]

# These steer CI, other coding agents or Git, so a small edit can matter more than it looks. A
# .gitattributes file, for example, can keep other files out of the diff.
STEERING = set(
    ".github .claude .codex .agents .vscode .mcp.json agents.md claude.md codeowners "
    ".gitattributes .gitmodules".split()
)


def steers(path: str) -> bool:
    """Whether only a person may change this file."""
    return not STEERING.isdisjoint(path.lower().split("/"))


def read_files(root: Path = Path()) -> dict[str, str]:
    return {path: (root / path).read_text() for path in [*LOCKS, *MANIFESTS]}


# Characters that pnpm writes as an escape, because some readers take them for a line break.
CONTROL = re.compile("[\x00-\x09\x0b-\x1f\x7f-\xa0\u2028\u2029\ufeff]")
MIN_AGE_DAYS = 3


def changed(base: str, commit: str) -> set[str]:
    """The lockfiles that differ between two commits of the repository on GitHub."""
    github.run("git", "fetch", "--depth=1", "origin", base, commit)
    diff = ("git", "diff", "--no-renames", "--name-only")
    return set(github.run(*diff, base, commit, "--", *LOCKS).splitlines())


# --- Versions ----------------------------------------------------------------


def version(text: str) -> tuple[int, ...]:
    """Parse a plain numeric version. Anything else needs a person."""
    if not re.fullmatch(r"[0-9]+(\.[0-9]+)*", text):
        raise FactoryError(f"version {text} is not a plain number")
    parts = [int(part) for part in text.split(".")]
    while len(parts) > 1 and parts[-1] == 0:
        parts.pop()
    return tuple(parts)


def in_range(text: str, spec: str) -> bool:
    """Match GitHub's advisory ranges, for example `>= 7.0.0, < 7.3.8`."""
    found = version(text)
    for clause in spec.split(","):
        match = re.fullmatch(r"\s*(>=|<=|>|<|=)\s*(\S+)\s*", clause)
        if not match:
            raise FactoryError(f"range {spec!r} is not understood")
        limit = version(match[2])
        if not {
            ">=": found >= limit,
            "<=": found <= limit,
            ">": found > limit,
            "<": found < limit,
            "=": found == limit,
        }[match[1]]:
            return False
    return True


def npm_accepts(spec: str, release: str) -> bool:
    """Whether an npm range, such as `^1.2.3 || >=4 <6`, includes a version."""
    if not re.fullmatch(r"\d+\.\d+\.\d+", release):
        # Only a range that names a prerelease of the same version accepts one.
        same = rf"([~^=]|>=)?({re.escape(release.split('-')[0])}-[\w.-]+)"
        named = filter(None, (re.fullmatch(same, choice.strip()) for choice in spec.split("||")))
        return any(
            release == match[2]
            or (match[1] in ("~", "^", ">=") and order(release) > order(match[2]))
            for match in named
        )
    found = tuple(map(int, release.split(".")))
    for choice in spec.replace("~>", "~").split("||"):
        choice = re.sub(r"(\S+)\s+-\s+(\S+)", r">=\1 <=\2", choice)
        clauses = re.sub(r"([<>=~^])\s+", r"\1", choice).split() or ["*"]
        if all(_clause_accepts(clause, found) for clause in clauses):
            return True
    return False


def _clause_accepts(clause: str, found: tuple[int, ...]) -> bool:
    """One part of an npm range, such as `>=4` or `^1.2`. A missing number means any."""
    forms = (
        r"\d+\.\d+\.\d+(-[\w.-]+)?(?:\+[\w.-]+)?"  # 1.2.3 and 1.2.3-rc.1
        r"|\d+\.\d+(?:\.[xX*])?"  # 1.2 and 1.2.x
        r"|(?:\d+|[xX*])(?:\.[xX*]){0,2}"  # 1, 1.x and *
    )
    match = re.fullmatch(rf"([~^]|[<>]?=?)v?({forms})", clause)
    if not match:
        return False
    sign, prerelease = match[1], match[3]
    given = [int(n) for n in re.match(r"[\d.]*", match[2])[0].split(".") if n]
    if not given:
        return sign not in ("<", ">")

    def after(place: int) -> tuple[int, ...]:
        return (*given[:place], given[place] + 1, 0, 0)[:3]

    last = len(given) - 1
    low = (*given, 0, 0)[:3]
    end = low if prerelease else after(last)
    if sign == "~":
        end = after(min(1, last))
    elif sign == "^":
        end = after(next((place for place, n in enumerate(given) if n), last))
    if sign.startswith(">"):
        return found >= (low if sign == ">=" else end)
    if sign.startswith("<"):
        return found < (end if sign == "<=" else low)
    return low <= found < end


def npm_overlap(one: str, other: str) -> bool:
    """Whether some version is in both npm ranges.

    The lowest one is where one of the ranges starts: zero, a version that the range names, or
    the next one after it.
    """
    starts = {(0, 0, 0)}
    for named in re.findall(r"(\d+)(?:\.(\d+))?(?:\.(\d+))?", f"{one} {other}"):
        major, minor, patch = (int(number or 0) for number in named)
        starts |= {(major, minor, patch), (major, minor, patch + 1)}
        starts |= {(major, minor + 1, 0), (major + 1, 0, 0)}
    return any(
        npm_accepts(one, release) and npm_accepts(other, release)
        for release in (".".join(map(str, start)) for start in starts)
    )


def line(ecosystem: str, text: str) -> str:
    """The release line a version belongs to; moving to another line is a major upgrade.

    npm overrides replace the range a consumer asked for, so they follow caret rules, where
    0.2 to 0.5 is breaking. uv never leaves the range a consumer declared, so for Python the
    first number is enough.
    """
    numbers = [int(part) for part in re.findall(r"\d+", text)[:2]] + [0, 0]
    if ecosystem == "npm" and numbers[0] == 0:
        return f"0.{numbers[1]}"
    return str(numbers[0])


def order(text: str) -> tuple:
    """A sort key that also places prereleases, such as 0.66b2, before their release."""
    match = re.match(r"[0-9]+(\.[0-9]+)*", text)
    if not match:
        raise FactoryError(f"version {text} is not understood")
    rest = text[match.end() :].lower()
    parts = re.findall(r"([a-z]*)[.-]?([0-9]*)", rest)
    suffix = tuple((word, int(number or 0)) for word, number in parts if word or number)
    return version(match[0]), not rest or rest.startswith((".post", "+")), suffix


# --- Lockfiles ---------------------------------------------------------------


def uv_packages(text: str) -> set[tuple[str, str]]:
    packages = tomllib.loads(text)["package"]
    return {(package["name"], package.get("version", "")) for package in packages}


def _split_key(key: str) -> tuple[str, str]:
    """`@scope/name@1.2.3(peer@4)` becomes (`@scope/name`, `1.2.3`)."""
    name, _, rest = key.split("(")[0].rpartition("@")
    return name, rest


def npm_sections(text: str) -> list[tuple[str, str]]:
    """Each line that starts in the first column, with the text below it."""
    above, *parts = re.split(r"^(\S.*)$", text, flags=re.M)
    if above or CONTROL.search(text):
        raise FactoryError(f"{NPM_LOCK} has text in an unknown form")
    sections = list(zip(parts[::2], parts[1::2], strict=True))
    for title, body in sections:
        deepest, message = 2, False
        for raw in filter(None, body.split("\n")) if title in NPM_LINES else ():
            indent = len(raw) - len(raw.lstrip(" "))
            if message and indent >= 6:
                continue
            message = raw.startswith("    deprecated: |")
            form = NPM_LINES[title].get(indent)
            if not form or indent > deepest or not re.fullmatch(form, raw[indent:]):
                raise FactoryError(f"{NPM_LOCK} has a line in an unknown form: {raw[:80]!r}")
            deepest = indent + 2
    return sections


def npm_entries(text: str) -> dict[str, str]:
    """Map each key under `packages:` to its fields."""
    entries: dict[str, str] = {}
    _, *parts = re.split(r"^  (\S.*):$", dict(npm_sections(text))["packages:"], flags=re.M)
    for key, fields in zip(parts[::2], parts[1::2], strict=True):
        key = key.strip("'")
        if key in entries:
            raise FactoryError(f"{NPM_LOCK} lists {key} twice")
        entries[key] = fields.strip("\n")
    return entries


def npm_packages(text: str) -> set[tuple[str, str]]:
    return {_split_key(key) for key in npm_entries(text)}


def npm_graph(text: str, title: str, field: str = "version") -> dict[str, dict[str, str]]:
    """Map each owner under `importers:` or `snapshots:` to its dependencies' snapshot keys.

    For an app, the field `specifier` gives the ranges that it asks for instead.
    """
    graph: dict[str, dict[str, str]] = {}
    owner = group = name = ""
    for raw in filter(None, dict(npm_sections(text))[title].split("\n")):
        indent = len(raw) - len(raw.lstrip(" "))
        key, _, value = raw.strip().removesuffix(" {}").partition(": ")
        key, value = key.removesuffix(":").strip("'"), value.strip("'")
        if key in {2: graph, 6: graph.get(owner, {})}.get(indent, ()):
            raise FactoryError(f"{NPM_LOCK} lists {key} twice")
        if indent == 2:
            owner, graph[key] = key, {}
        elif indent == 4:
            group = key
        elif indent == 6 and group != "transitivePeerDependencies":
            name, graph[owner][key] = key, value
        elif key == field:
            graph[owner][name] = value
    for owner, targets in graph.items():
        for name, value in list(targets.items()):
            if not value:
                raise FactoryError(f"{NPM_LOCK} has no {field} of {name} for {owner}")
            plain = "@" not in value.split("(")[0].lstrip("@") and not value.startswith("link:")
            if plain and field == "version":
                targets[name] = f"{name}@{value}"
    return graph


def npm_reachable(text: str, importer: str) -> set[tuple[str, str]]:
    """Every (name, version) installed for one workspace package."""
    graph = npm_graph(text, "snapshots:")
    roots = list(npm_graph(text, "importers:").get(importer, {}).values())
    if not roots:
        raise FactoryError(f"{importer} is not in {NPM_LOCK}")
    seen: set[str] = set()
    while roots:
        node = roots.pop()
        if node not in seen and not node.startswith("link:"):
            seen.add(node)
            roots.extend(graph[node].values())
    return {_split_key(node) for node in seen}


def npm_tested(text: str) -> set[tuple[str, str]]:
    """The same for all apps that CI builds and tests."""
    apps = SETTINGS.updates.tested_apps
    return {package for app in apps for package in npm_reachable(text, app)}


def npm_repointed(before: str, after: str) -> dict[str, list[str]]:
    """Packages that now load in another version somewhere, where both were locked already.

    No package changes then, so a list of the packages that move does not show it.
    """
    loaded: dict = defaultdict(lambda: (set(), set()))
    for index, text in enumerate((before, after)):
        for title in ("importers:", "snapshots:"):
            for owner, needs in npm_graph(text, title).items():
                for name, target in needs.items():
                    if not target.startswith("link:"):
                        # pnpm locks a package once for each set of peers. Take those together.
                        loaded[owner.split("(")[0], name][index].add(_split_key(target))
    known, found = npm_packages(before) & npm_packages(after), defaultdict(list)
    for owner, name in sorted(loaded):
        was, now = loaded[owner, name]
        if was and now and was != now and was ^ now <= known:
            new, old = (
                ", ".join(sorted(v if package == name else f"{package}@{v}" for package, v in keys))
                for keys in (now, was)
            )
            for package in {package for package, _ in was ^ now}:  # An alias can load another one.
                found[package].append(f"{owner} uses {name} {new} instead of {old}")
    return found


def locked(path: str, text: str) -> set[tuple[str, str]]:
    return npm_packages(text) if path == NPM_LOCK else uv_packages(text)


def lock_name(name: str) -> str:
    """A Python package's name as uv.lock has it. GitHub and people also write `PyJWT`."""
    return re.sub(r"[-_.]+", "-", name).lower()


def vulnerable(alert: dict, files: dict[str, str]) -> list[str]:
    packages = locked(alert["path"], files[alert["path"]])
    return sorted(v for n, v in packages if n == alert["package"] and in_range(v, alert["range"]))


# --- Version floors ----------------------------------------------------------


def set_constraint(text: str, name: str, fix: str) -> str:
    """Raise or add `name>=fix` in [tool.uv] constraint-dependencies."""
    entry = f'    "{name}>={fix}",\n'
    if "constraint-dependencies" not in text:  # The first one here
        head, table, rest = f"{text.rstrip()}\n".partition("\n[tool.uv]\n")
        return f"{head}{table or '\n[tool.uv]\n'}constraint-dependencies = [\n{entry}]\n{rest}"
    match = re.search(r"^constraint-dependencies = \[\n(.*?)^\]$", text, re.M | re.S)
    if not match:
        raise FactoryError("constraint-dependencies is not a list with one package on each line")
    body, count = re.subn(rf'^    "{re.escape(name)}>=[^"]*",\n', entry, match[1], flags=re.M)
    if not count:
        body = match[1] + entry
    return text[: match.start(1)] + body + text[match.end(1) :]


def set_override(text: str, name: str, release_line: str, fix: str) -> str:
    """Raise or add the pnpm override for one release line of a package."""
    head, marker, rest = text.partition("\noverrides:\n")
    if not marker:
        raise FactoryError("overrides was not found")
    # The section ends at the next line that starts in the first column.
    end = re.search(r"^\S", rest, re.M)
    body, tail = (rest[: end.start()], rest[end.start() :]) if end else (rest, "")
    quote = "'" if re.search(r"^  '", body, re.M) else '"'  # as in the rest of the file

    def written(selector: str) -> str:
        return f"  {quote}{name}@{selector}{quote}: {quote}^{fix}{quote}"

    def raised(match: re.Match) -> str:
        if line("npm", match["value"]) != release_line:
            return match[0]
        # Keep the selector's lower bound. Raise its upper bound only when the fix is above it.
        selector = match["selector"]
        upper = re.search(r"<(\d[\d.]*)$", selector)
        if upper and version(upper[1]) < version(fix):
            selector = selector[: upper.start(1)] + fix
        return written(selector)

    key = rf"""["']{re.escape(name)}@(?P<selector>[^"']+)["']"""
    pattern = rf"""^  {key}: ["']?(?P<value>[^"'\s]+)["']?$"""
    lines = {line("npm", m["value"]) for m in re.finditer(pattern, body, re.M)}
    if release_line in lines:
        body = re.sub(pattern, raised, body, flags=re.M)
    else:
        body = body.rstrip("\n") + f"\n{written(f'>={release_line} <{fix}')}\n"
        body += "\n" if tail else ""
    return head + marker + body + tail


def raise_floors(unit: dict, files: dict[str, str]) -> dict[str, str]:
    changed = {}
    if not re.fullmatch(NAMES[unit["ecosystem"]], unit["package"]):
        raise FactoryError(f"{unit['package']!r} is not a package name")
    for target in unit["targets"]:
        version(target["fix"])  # These values are written into a file, so check them first.
        if unit["ecosystem"] == "npm":
            text = changed.get(NPM_MANIFEST, files[NPM_MANIFEST])
            changed[NPM_MANIFEST] = set_override(
                text, unit["package"], target["line"], target["fix"]
            )
        else:
            manifest = UV_PROJECTS[target["path"]]
            changed[manifest] = set_constraint(files[manifest], unit["package"], target["fix"])
    return changed


# --- Checks ------------------------------------------------------------------


def held(name: str) -> str | None:
    for package, hold in SETTINGS.holds.items():
        active = hold.until > datetime.now(UTC).date()
        if active and lock_name(package) == lock_name(name):
            return f"on hold until {hold.until}: {hold.reason}"
    return None


@functools.cache
def fetch(url: str) -> dict:
    for attempt in range(3):
        try:
            with urllib.request.urlopen(url, timeout=30) as response:
                return json.load(response)
        except (OSError, ValueError) as error:
            reason = error
            time.sleep(2 * attempt)
    raise FactoryError(f"{url} could not be read: {reason}")


def npm_release(name: str, release: str) -> tuple[dict, str]:
    """The manifest and publish time from the npm registry."""
    data = fetch(f"https://registry.npmjs.org/{urllib.parse.quote(name, safe='@')}")
    try:
        return data["versions"][release], data["time"][release]
    except KeyError:
        raise FactoryError(f"{name} {release} is not in the npm registry") from None


def pypi_release(name: str, release: str) -> dict[tuple[str, str], str]:
    """Map each (url, hash) of a release to its upload time on PyPI."""
    data = fetch(f"https://pypi.org/pypi/{name}/{release}/json")
    return {
        (file["url"], f"sha256:{file['digests']['sha256']}"): file["upload_time_iso_8601"]
        for file in data["urls"]
    }


def installs_on_servers(file: str) -> bool:
    """Whether a file is a wheel for Linux on x86-64 and the Python version that runs this."""
    if not file.endswith(".whl"):
        return False
    python, abi, system = file.removesuffix(".whl").rsplit("-", 3)[1:]
    minors = range(sys.version_info.minor + 1)
    usable = {"py3", f"cp3{minors[-1]}", *(f"py3{minor}" for minor in minors)}
    if abi == "abi3":
        usable |= {f"cp3{minor}" for minor in minors}
    linux = "linux" in system and "x86_64" in system
    return not usable.isdisjoint(python.split(".")) and (system == "any" or linux)


def check_uv(before: str, after: str, routine: bool = True) -> dict[tuple[str, str], str]:
    """Match every changed package against PyPI. Return when each one was uploaded.

    The agent's changes are not routine. They may change our own projects and the settings. Tests
    compares those with pyproject.toml, through `uv sync --locked` and `uv pip check`.
    """
    old, new = tomllib.loads(before), tomllib.loads(after)
    for data in (old, new):
        # `uv sync --locked` checks the constraints. uv leaves the whole table out if it is empty,
        # as in a project that gets its first constraint with this change.
        data.setdefault("manifest", {}).pop("constraints", None)
    if routine and {**old, "package": 0} != {**new, "package": 0}:
        raise FactoryError("changes settings in uv.lock")
    # Without a wheel, uv builds a package from source with tools that no lockfile names. A
    # package that only Windows uses has no wheel for our servers, and they never install it.
    with_wheel = {
        package["name"]
        for package in old["package"]
        if any(installs_on_servers(file.get("url", "")) for file in package.get("wheels", []))
    }
    ours = [(p["name"], p["source"]) for p in old["package"] if p["source"] != PYPI]
    uploaded = {}
    for package in new["package"]:
        if package in old["package"]:
            continue
        name, release = package["name"], package.get("version", "")
        if not re.fullmatch(r"[\w.+!-]*", release):
            raise FactoryError(f"{name} has a version that is not one")
        if not routine and (name, package["source"]) in ours:
            continue
        files = [*package.get("wheels", []), *filter(None, [package.get("sdist")])]
        if package["source"] != PYPI or not files:
            raise FactoryError(f"{name} {release} does not come from PyPI")
        if not package.keys() <= UV_FIELDS or any(file.keys() - UV_FILE for file in files):
            raise FactoryError(f"{name} {release} is locked in an unknown form")
        published = pypi_release(name, release)
        locked_files = {(file.get("url"), file.get("hash")) for file in files}
        if not locked_files <= set(published):
            raise FactoryError(f"{name} {release} has a file that PyPI does not list for it")
        usable = {file for file in published if installs_on_servers(file[0])}
        if name in with_wheel and (not usable or usable - locked_files):
            raise FactoryError(f"{name} {release} is locked without a wheel for our servers")
        uploaded[name, release] = max(published[file] for file in locked_files)
    return uploaded


def npm_systems(body: str) -> dict[str, set[str]]:
    """The Node versions, systems and processors that a package's entry says it supports."""
    parts = re.compile(r"(?:'[^']*'|[^,'])+")
    return {
        field: {part.strip(" ") for part in parts.findall(values)}
        for field, values in re.findall(r"^    (engines|cpu|os|libc): .(.*).$", body, re.M)
    }


def npm_listed_systems(manifest: dict) -> dict[str, set[str]]:
    """The same from npm, with quotes where pnpm writes them, because quotes change the meaning."""

    def text(value: str) -> str:
        plain = r"(?![\d_]*\.?[\d_]*$)[\w^~.<](?:[\w.^~<>=|*+/ -]*[\w.^~<>=|*+/-])?"
        return value if re.fullmatch(plain, value) else f"'{value}'"

    listed = {field: set(map(text, manifest.get(field) or ())) for field in ("cpu", "os", "libc")}
    engines = manifest.get("engines") or {}
    listed["engines"] = {f"{text(n)}: {text(spec)}" for n, spec in engines.items() if spec != "*"}
    return listed


def npm_follows(target: str, then: str) -> bool:
    """Whether a dependency kept its version, or moved forward within its major version."""
    if target.startswith("link:") or then.startswith("link:"):
        return target == then
    (package, release), (old_package, old_release) = _split_key(target), _split_key(then)
    if package != old_package or line("npm", release) != line("npm", old_release):
        return False
    return release == old_release or order(release) > order(old_release)


def npm_needs(key: str) -> tuple[dict[str, list[str]], set[str], set[str]]:
    """What a release asks for on npm: ranges by name, peers, and the names it must have."""
    manifest, _ = npm_release(*_split_key(key))

    def field(name: str) -> dict:
        return manifest.get(name) or {}

    own, optional = field("dependencies"), field("optionalDependencies")
    ranges = {name: [f[name] for f in (own, optional) if name in f] for name in {**own, **optional}}
    about = field("peerDependenciesMeta")
    peers = {*field("peerDependencies"), *about} - ranges.keys()
    bundled = field("bundleDependencies") or field("bundledDependencies")
    may_lack = {*(own if bundled is True else bundled)}
    may_lack |= {name for name in about if about[name].get("optional")}
    return ranges, peers, {*ranges, *field("peerDependencies")} - may_lack


def npm_overrides(text: str) -> dict[str, list[tuple[str, str]]]:
    """For each package with overrides: the range that each one is for, and what replaces it."""
    overrides = defaultdict(list)
    for raw in filter(None, dict(npm_sections(text)).get("overrides:", "").split("\n")):
        selector, _, spec = raw.strip().rpartition(": ")
        found = re.fullmatch(rf"({_NPM})(?:@(.*))?", selector.strip("'"))
        # `a>b` is an override for one parent. It is not used here, so its package is refused.
        if found and not re.search(r"[^ |@]>", found[0]):
            overrides[found[1]].append((found[2] or "*", spec.strip("'")))
    return overrides


def npm_matches(name: str, spec: str, target: str, overrides: dict[str, list]) -> bool:
    """Whether a locked dependency is what a manifest asks for, or what an override asks for."""
    package, release = _split_key(target)
    if alias := re.fullmatch(rf"npm:({_NPM})(?:@(.*))?", spec):
        return package == alias[1] and npm_accepts(alias[2] or "*", release)
    # Like pnpm, use an override only when the range it is for overlaps the one asked for.
    replaced = [new for old, new in overrides[name] if npm_overlap(old, spec)]
    return package == name and any(npm_accepts(r, release) for r in (spec, *replaced))


def check_dependencies(before: str, after: str) -> None:
    """Walk both lockfiles side by side, from the apps down.

    A lockfile also decides which copy of a package loads where, so a real package in the
    wrong place could still move an app to another major version. Every dependency must keep
    its version or move forward within its major version. Where that cannot be compared,
    because the package that needs it is new or changed, it must be what npm lists.
    """
    old_apps, new_apps = (npm_graph(text, "importers:") for text in (before, after))
    names = [{app: needs.keys() for app, needs in g.items()} for g in (old_apps, new_apps)]
    if names[0] != names[1]:
        raise FactoryError(f"{NPM_LOCK} changes which packages the apps ask for")
    old = {**npm_graph(before, "snapshots:"), **old_apps}
    new = {**npm_graph(after, "snapshots:"), **new_apps}
    overrides = npm_overrides(after)
    pairs: list[tuple[str, str | None]] = [(app, app) for app in new_apps]
    seen = set()
    while pairs:
        now, was = pair = pairs.pop()
        if pair in seen or now.startswith("link:"):
            continue
        seen.add(pair)
        needs, had = new[now], old[was] if was else {}
        owner = now.split("(")[0]
        changed = was is None or owner != was.split("(")[0]
        if changed or needs.keys() != had.keys():
            ranges, peers, required = npm_needs(owner)
            if missing := required - needs.keys():
                raise FactoryError(f"{owner} is locked without {min(missing)}, which it needs")
        for name, target in needs.items():
            then, locked_as = had.get(name), target.split("(")[0]
            follows = then is not None and npm_follows(target, then)
            # Peers, and needs that pnpm adds to old packages itself, have no version on npm.
            if then and (not changed or name not in ranges):
                if not follows:
                    was_as = then.split("(")[0]
                    raise FactoryError(f"{owner} moves {name} from {was_as} to {locked_as}")
            elif not any(npm_matches(name, r, target, overrides) for r in ranges.get(name, ())):
                if name not in peers or _split_key(target)[0] != name:
                    raise FactoryError(
                        f"{owner} gets {locked_as} as {name}, which npm does not list"
                    )
            pairs.append((target, then if follows else target if target in old else None))


def npm_misplaced(before: str, after: str) -> list[str]:
    """Dependencies that are not what the app or the package they belong to asks for.

    An agent may move anything to another major version, so the walk above does not fit its changes.
    But a lockfile can also give a package a copy that it never asked for, or take one away, and
    then no version in the list of packages changes.
    """
    overrides, found = npm_overrides(after), []
    asked = npm_graph(after, "importers:", "specifier")
    for app, needs in npm_graph(after, "importers:").items():
        for name, target in needs.items():
            spec = asked[app][name]
            if not target.startswith("link:") and not npm_matches(name, spec, target, overrides):
                found.append(f"{app} asks for {name} {spec} and gets {target.split('(')[0]}")
    old = npm_graph(before, "snapshots:")
    for key, needs in npm_graph(after, "snapshots:").items():
        if old.get(key) == needs:
            continue
        owner = key.split("(")[0]
        ranges, _, required = npm_needs(owner)
        for name in sorted(required - needs.keys()):
            found.append(f"{owner} is locked without {name}, which it needs")
        for name, target in needs.items():
            # Peers, and needs that pnpm adds to a package itself, have no version on npm.
            fits = _split_key(target)[0] == name
            if name in ranges:
                fits = any(npm_matches(name, spec, target, overrides) for spec in ranges[name])
            if not fits:
                locked_as = target.split("(")[0]
                found.append(f"{owner} gets {locked_as} as {name}, which npm does not list")
    return list(dict.fromkeys(found))  # A package can be there twice, with other peers.


def check_npm(before: str, after: str, routine: bool = True) -> dict[tuple[str, str], str]:
    """Match every changed package against npm. Return when each one was published.

    The agent's changes are not routine: they may change what the apps ask for, and move a
    package to another major version.
    """
    old, new = npm_sections(before), npm_sections(after)
    if [title for title, _ in old] != [title for title, _ in new] or any(
        was != now
        for (title, was), (_, now) in zip(old, new, strict=True)
        if title not in NPM_CHANGING
    ):
        raise FactoryError(f"changes settings in {NPM_LOCK}")
    # pnpm joins a package's two entries, so a package must be in both sections or neither.
    snapshots = npm_graph(after, "snapshots:")
    if {key.split("(")[0] for key in snapshots} != set(npm_entries(after)):
        raise FactoryError(f"{NPM_LOCK} has packages and snapshots that do not match")
    # pnpm installs any folder that a `link:` names, so an app keeps only the links it had.
    had = npm_graph(before, "importers:")
    for owner, targets in [*npm_graph(after, "importers:").items(), *snapshots.items()]:
        needed = {
            target
            for name, target in targets.items()
            if not target.startswith("link:") or had.get(owner, {}).get(name) != target
        }
        if missing := needed - set(snapshots):
            raise FactoryError(f"{owner} depends on {min(missing)}, which is not locked")
    if routine:
        check_dependencies(before, after)
    entries, published = npm_entries(before), {}
    for key, body in npm_entries(after).items():
        if entries.get(key) == body:
            continue
        name, release = _split_key(key)
        found = re.match(r"    resolution: \{integrity: (sha512-[A-Za-z0-9+/]{86}==)\}(\n|$)", body)
        if key != f"{name}@{release}" or not found or body.count("\n    resolution:"):
            raise FactoryError(f"{key} is locked in an unknown form")
        manifest, when = npm_release(name, release)
        if found[1] != manifest["dist"].get("integrity"):
            raise FactoryError(f"{key} does not have the hash that npm lists for it")
        # pnpm skips an optional package that does not support this system, and then another copy
        # can load. It does not always write `libc`, and a missing line skips nothing.
        if not npm_systems(body).items() <= npm_listed_systems(manifest).items():
            raise FactoryError(f"{key} does not have the engines and systems that npm lists for it")
        published[name, release] = when
    return published


def too_new(published: dict[tuple[str, str], str], min_age_days: int) -> list[str]:
    cutoff = datetime.now(UTC) - timedelta(days=min_age_days)
    return [
        f"{name} {release} is less than {min_age_days} days old"
        for (name, release), when in sorted(published.items())
        if datetime.fromisoformat(when) > cutoff
    ]
