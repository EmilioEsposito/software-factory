"""Fix routine Dependabot alerts and land them on main without a person.

The workflow runs three commands, each in a job with only the access it needs:

  plan     reads the open alerts and sorts them: routine, for the agent, or for a person
  resolve  raises version floors and regenerates the lockfiles, one package at a time
  land     checks the result again, opens a pull request, and merges it when Tests pass

Only the standard library is used, so nothing the factory updates runs inside `plan` or
`land`. docs/dependency_factory.md has the rules and the reasons for them.
"""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import json
import os
import sys
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parents[1]))  # for the other folders

from shared import github, lockfiles, needs_help
from shared.settings import FactoryError

RULES = (
    "https://github.com/EmilioEsposito/software-factory/blob/main/docs/dependency_factory.md"
    "#what-it-lands"
)


class MajorUpgrade(FactoryError):
    """The fix is in another major version, so code may have to change with it."""


def unit_id(unit: dict) -> str:
    """`npm:vite`. A name alone is not enough, because npm and PyPI share some names."""
    return f"{unit['ecosystem']}:{unit['package']}"


# --- Plan --------------------------------------------------------------------


def open_alerts(repo: str) -> list[dict]:
    query = """.[] | {
      number, severity: .security_advisory.severity, path: .dependency.manifest_path,
      ecosystem: .dependency.package.ecosystem, package: .dependency.package.name,
      range: .security_vulnerability.vulnerable_version_range,
      fix: .security_vulnerability.first_patched_version.identifier}"""
    url = f"repos/{repo}/dependabot/alerts?state=open&per_page=100"
    rows = github.run("gh", "api", "--paginate", url, "-q", query).splitlines()
    return [json.loads(row) for row in rows]


def route(alert: dict, files: dict[str, str], tested: set, include_untested: bool) -> list[str]:
    """Return the release lines to fix, or raise with the reason a person is needed."""
    if alert["path"] not in lockfiles.LOCKS:
        raise FactoryError(f"{alert['path']} is not a lockfile the factory updates")
    versions = lockfiles.vulnerable(alert, files)
    if not versions:
        return []  # Already fixed on main. GitHub closes the alert when it rescans.
    if not alert["fix"]:
        raise FactoryError("no fixed release yet")
    ecosystem = alert["ecosystem"]
    lockfiles.version(alert["fix"])
    if reason := lockfiles.held(alert["package"]):
        raise FactoryError(reason)
    if ecosystem == "npm" and not include_untested:
        if any((alert["package"], v) not in tested for v in versions):
            raise FactoryError("only an app that CI does not test uses it")
    if any(
        lockfiles.line(ecosystem, v) != lockfiles.line(ecosystem, alert["fix"]) for v in versions
    ):
        raise MajorUpgrade(f"needs a major upgrade, {', '.join(versions)} to {alert['fix']}")
    return sorted({lockfiles.line(ecosystem, v) for v in versions})


def make_plan(alerts: list[dict], files: dict[str, str], include_untested: bool = False) -> dict:
    tested = lockfiles.npm_tested(files[lockfiles.NPM_LOCK])
    units: dict[tuple[str, str], dict] = {}
    agent: list[dict] = []
    person: list[dict] = []
    for alert in sorted(alerts, key=lambda a: (a["ecosystem"], a["package"], a["number"])):
        if alert["ecosystem"] == "pip":
            alert = {**alert, "package": lockfiles.lock_name(alert["package"])}
        try:
            lines = route(alert, files, tested, include_untested)
        except FactoryError as error:
            lane = agent if isinstance(error, MajorUpgrade) else person
            lane.append({**alert, "reason": str(error)})
            continue
        if not lines:
            continue
        name = alert["package"]
        unit = units.setdefault(
            (alert["ecosystem"], name),
            {"ecosystem": alert["ecosystem"], "package": name, "alerts": [], "targets": []},
        )
        unit["alerts"].append(alert)
        for release_line in lines:
            for target in unit["targets"]:
                if (target["path"], target["line"]) == (alert["path"], release_line):
                    target["fix"] = max(target["fix"], alert["fix"], key=lockfiles.version)
                    break
            else:
                unit["targets"].append(
                    {"path": alert["path"], "line": release_line, "fix": alert["fix"]}
                )
    return {"routine": list(units.values()), "agent": agent, "person": person}


# --- The agent ---------------------------------------------------------------


def agent_task(alerts: list[dict], why: str) -> tuple[str, str]:
    """A title and a task for the agent, from the alerts for one package.

    The agents cannot open the alerts, so the task lists their facts. It leaves out their text,
    because strangers write that. A range cannot carry any: `in_range` has read each one to its
    end, and it accepts only comparison signs and plain numbers.
    """
    package, fix = (
        alerts[0]["package"],
        max((alert["fix"] for alert in alerts), key=lockfiles.version),
    )
    listed = "\n".join(
        f"- Alert {alert['number']} ({alert['severity']}) for {alert['path']}: "
        f"affects `{alert['range']}`, first fixed in {alert['fix']}"
        for alert in alerts
    )
    return f"Upgrade `{package}` to {fix}", (
        f"Dependabot reports a vulnerable `{package}`. These facts are copied from its alerts:\n\n"
        f"{listed}\n\n"
        f"The first release with every fix is {fix}. {why}\n\n"
        f"Move it to {fix} or later everywhere in those lockfiles, together with any package "
        "that holds it back, and change the code that the new version breaks. The version "
        "floors are `overrides` in pnpm-workspace.yaml for npm, and `constraint-dependencies` "
        "in the pyproject.toml beside each uv.lock for Python."
    )


def agent_tasks(alerts: list[dict]) -> list[tuple[str, str]]:
    """One task for each package that needs a major upgrade, the most severe first."""
    packages = defaultdict(list)
    for alert in sorted(
        alerts, key=lambda a: ("critical", "high", "medium", "low").index(a["severity"])
    ):
        packages[alert["ecosystem"], alert["package"]].append(alert)
    why = "That is a new major version, so read what it changed."
    return [agent_task(found, why) for found in packages.values()]


# --- Resolve -----------------------------------------------------------------


def problems(
    units: list[dict], before: dict[str, str], after: dict[str, str], min_age_days: int
) -> list[str]:
    """Reasons that a set of regenerated lockfiles must not land."""
    found = []
    for path in lockfiles.LOCKS:
        if before[path] == after[path]:
            continue
        ecosystem, check = (
            ("npm", lockfiles.check_npm)
            if path == lockfiles.NPM_LOCK
            else ("pip", lockfiles.check_uv)
        )
        published = check(before[path], after[path])
        old, new = lockfiles.locked(path, before[path]), lockfiles.locked(path, after[path])
        lines: dict = defaultdict(lambda: defaultdict(lambda: (set(), set())))
        for index, packages in enumerate((old, new)):
            for name, release in packages:
                lines[name][lockfiles.line(ecosystem, release)][index].add(release)
        known = {name for name, _ in old}
        for name in sorted({name for name, _ in new ^ old}):
            if reason := lockfiles.held(name):
                found.append(f"{path} moves {name}, which is {reason}")
            for release_line, (was, now) in lines[name].items():
                if now and name not in known:
                    found.append(f"{path} adds a new dependency, {name} {', '.join(now)}")
                elif now and not was:
                    found.append(f"{path} moves {name} to a new major version, {release_line}")
                elif now and any(
                    pick(map(lockfiles.order, now)) < pick(map(lockfiles.order, was))
                    for pick in (min, max)
                ):
                    found.append(f"{path} moves {name} back to an older version")
        found += lockfiles.too_new(published, min_age_days)
    for unit in units:
        for alert in unit["alerts"]:
            if left := lockfiles.vulnerable(alert, after):
                found.append(f"{alert['path']} still locks {unit['package']} {', '.join(left)}")
    return found


def read_files(root: Path = Path()) -> dict[str, str]:
    return {path: (root / path).read_text() for path in [*lockfiles.LOCKS, *lockfiles.MANIFESTS]}


def write_files(files: dict[str, str]) -> None:
    for path, text in files.items():
        Path(path).write_text(text)


def regenerate(unit: dict, min_age_days: int) -> None:
    if unit["ecosystem"] == "npm":
        age = str(min_age_days * 24 * 60)
        github.run(
            *("pnpm", "install", "--lockfile-only", "--ignore-scripts"),
            env={"PNPM_CONFIG_MINIMUM_RELEASE_AGE": age, "CI": "1"},
        )
        return
    for target in unit["targets"]:
        # The first fixed release is the smallest change and the one that has aged longest.
        pin = f"{unit['package']}=={target['fix']}"
        github.run("uv", "lock", "--upgrade-package", pin, cwd=Path(target["path"]).parent)


def resolve(plan: dict, min_age_days: int) -> dict:
    """Update one package at a time, so a package that cannot move never blocks the rest."""
    result: dict = {"accepted": [], "refused": []}
    for unit in plan["routine"]:
        name, before = unit_id(unit), read_files()
        try:
            write_files(lockfiles.raise_floors(unit, before))
            regenerate(unit, min_age_days)
            reasons = problems([unit], before, read_files(), min_age_days)
        except Exception as error:  # Registry data can be in any form.
            reasons = [str(error) or type(error).__name__]
        if reasons:
            write_files(before)
            waiting = all(
                reason.endswith("days old") or "NO_MATURE_MATCHING_VERSION" in reason
                for reason in reasons
            )
            result["refused"].append(
                {"package": name, "reason": "; ".join(reasons), "waiting": waiting}
            )
        else:
            result["accepted"].append(name)
        print(f"{name}: {'; '.join(reasons) or 'updated'}", flush=True)
    return result


# --- Land --------------------------------------------------------------------


def changes(units: list[dict], before: dict[str, str], after: dict[str, str]) -> str:
    rows = []
    for unit in units:
        moved = {}
        for path in dict.fromkeys(target["path"] for target in unit["targets"]):
            old, new = (
                {v for n, v in lockfiles.locked(path, files[path]) if n == unit["package"]}
                for files in (before, after)
            )
            moved[f"{', '.join(sorted(old - new))} to {', '.join(sorted(new - old))}"] = None
        numbers = ", ".join(str(alert["number"]) for alert in unit["alerts"])
        rows.append(f"- `{unit['package']}`: {'; '.join(moved)} (Dependabot alerts {numbers})")
    return "\n".join(rows)


def stuck(plan: dict, update: Path) -> list[str]:
    """Packages the resolve job refused for a reason that waiting will not fix."""
    try:
        refused = json.loads((update / "result.json").read_text())["refused"]
    except (OSError, ValueError):
        return []
    names = {entry["package"] for entry in refused if not entry["waiting"]}
    return [unit_id(unit) for unit in plan["routine"] if unit_id(unit) in names]


def start_run(repo: str, packages: list[str], min_age_days: int) -> None:
    inputs = {
        "packages": " ".join(packages),
        "one_at_a_time": "true",
        "min_age_days": min_age_days,
    }
    fields = [part for key, value in inputs.items() for part in ("-f", f"{key}={value}")]
    github.run(
        "gh", "workflow", "run", "dependency_factory.yml", "--repo", repo, "--ref", "main", *fields
    )


def land(plan: dict, update: Path, repo: str, run_id: str, min_age_days: int) -> str:
    """Merge the update once Tests pass. Returns the line to report, or raises to ask for help."""
    worker, reviewer = os.environ["WORKER_TOKEN"], os.environ["REVIEWER_TOKEN"]
    if not (worker and reviewer):
        raise FactoryError("one of the bots could not sign in to GitHub")
    if not (update / "result.json").exists():
        raise FactoryError("the resolve job did not finish")
    accepted = set(json.loads((update / "result.json").read_text())["accepted"])
    units = [unit for unit in plan["routine"] if unit_id(unit) in accepted]
    if not units:
        return "Nothing to land."

    # Package managers ran in the resolve job. Take only lockfiles from it, write the floors
    # again here, and repeat every check before anything can reach main.
    before, offered = read_files(), read_files(update)
    after = {**before, **{path: offered[path] for path in lockfiles.LOCKS}}
    for unit in units:
        after.update(lockfiles.raise_floors(unit, after))
    if any(after[path] != offered[path] for path in lockfiles.MANIFESTS):
        raise FactoryError("the resolve job changed more than the version floors")
    if reasons := problems(units, before, after, min_age_days):
        raise FactoryError("; ".join(reasons))
    write_files(after)

    names = [unit_id(unit) for unit in units]
    count = sum(len(unit["alerts"]) for unit in units)
    # Backticks, because GitHub reads a scoped name such as @hono/x as a person to notify.
    listed = [f"`{unit['package']}`" for unit in units[:3]]
    listed += [f"{len(units) - 3} more"] if len(units) > 3 else []
    subject = f"Fix {count} dependency alert{'s' if count > 1 else ''}: {', '.join(listed)}"
    server = os.environ.get("GITHUB_SERVER_URL", "https://github.com")
    body = f"{changes(units, before, after)}\n\n{server}/{repo}/actions/runs/{run_id}"
    moved = "main moved during this run. The next run starts from the new main."
    base = github.run("git", "rev-parse", "HEAD")
    if github.main_commit() != base:
        return moved
    github.run("git", "add", "--", *lockfiles.LOCKS, *lockfiles.MANIFESTS)
    github.run("git", "commit", "-m", subject, "-m", body)
    sha = github.run("git", "rev-parse", "HEAD")
    branch = f"dependency-factory/{run_id}"
    github.run("git", "push", "origin", f"{sha}:refs/heads/{branch}")
    try:
        to_main = ("--repo", repo, "--base", "main", "--head", branch)
        pull = github.as_bot(
            worker, "gh", "pr", "create", *to_main, "--title", subject, "--body", body
        )
        tests = github.finished_tests(repo, sha)
        if not tests or tests["conclusion"] != "success":
            if len(names) > 1:
                start_run(repo, names, min_age_days)
                return f"Tests failed for the group in {pull}. Trying each package alone."
            why = "The update alone fails the tests, so code has to change with it."
            if github.ask_agent(repo, [agent_task(units[0]["alerts"], why)]):
                return f"Tests failed with the {names[0]} update in {pull}. The agent has it now."
            raise FactoryError(f"tests failed with the {names[0]} update")
        # `main` needs an approval from somebody who did not push the change.
        reviews = f"repos/{repo}/pulls/{pull.rsplit('/', 1)[1]}/reviews"
        passed = (
            f"No AI model read this. The update follows [the rules]({RULES}) and passed the tests."
        )
        approval = ("-f", "event=APPROVE", "-f", f"commit_id={sha}", "-f", f"body={passed}")
        github.as_bot(reviewer, "gh", "api", reviews, *approval)
        # Git can combine two new lockfiles into one that no package manager would write.
        if lockfiles.changed(base, github.main_commit()):
            return moved
        try:
            landed = github.merge(repo, pull, sha, subject, body, reviewer)
        except FactoryError:
            if github.main_commit() != base:
                return moved
            raise
    finally:
        # Deleting the branch closes a pull request that did not merge. A leftover branch is
        # harmless, so a failure here must not hide what happened above.
        with contextlib.suppress(FactoryError):
            github.run("git", "push", "origin", "--delete", f"refs/heads/{branch}")
    github.watch_main(repo, pull, landed)
    return f"{github.landed(pull)}\n\n{changes(units, before, after)}"


# --- The commands ------------------------------------------------------------


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def report_plan(plan: dict) -> None:
    routine = [
        f"- {unit_id(unit)}: {len(unit['alerts'])} alert(s), fixed in "
        + ", ".join(dict.fromkeys(target["fix"] for target in unit["targets"]))
        for unit in plan["routine"]
    ]
    github.report("### Routine\n" + ("\n".join(routine) or "None."))
    for title, lane in (("Needs a major upgrade", "agent"), ("Needs a person", "person")):
        reasons = dict.fromkeys(f"- {a['package']}: {a['reason']}" for a in plan[lane])
        github.report(f"### {title}\n" + ("\n".join(reasons) or "None."))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("command", choices=["plan", "resolve", "land"])
    parser.add_argument("--work", type=Path, required=True, help="folder shared by the commands")
    parser.add_argument("--packages", default="", help="only these, separated by spaces")
    parser.add_argument("--one-at-a-time", action="store_true", help="only the first package")
    parser.add_argument("--include-untested", action="store_true", help="for a person's own run")
    parser.add_argument("--min-age-days", type=int, default=lockfiles.MIN_AGE_DAYS)
    args = parser.parse_args()
    repo = os.environ["GITHUB_REPOSITORY"]
    plan_file = args.work / "plan.json"
    args.work.mkdir(parents=True, exist_ok=True)

    if args.command == "plan":
        plan = make_plan(open_alerts(repo), read_files(), args.include_untested)
        if typed := args.packages.split():
            # On npm, `web.tool` and `web-tool` are two packages. On PyPI they are one.
            wanted = {"npm": {*typed}, "pip": {lockfiles.lock_name(name) for name in typed}}
            plan["routine"] = [
                unit
                for unit in plan["routine"]
                if wanted[unit["ecosystem"]] & {unit_id(unit), unit["package"]}
            ]
        if args.one_at_a_time:
            plan["later"] = [unit_id(unit) for unit in plan["routine"][1:]]
            plan["routine"] = plan["routine"][:1]
        plan_file.write_text(json.dumps(plan, indent=1))
        report_plan(plan)
        # On a day with nothing routine, one of the major upgrades goes to the agent.
        if not plan["routine"] and not args.packages:
            if title := github.ask_agent(repo, agent_tasks(plan["agent"])):
                github.report(f"Asked the agent for: {title}")
        if path := os.environ.get("GITHUB_OUTPUT"):
            with open(path, "a") as output:
                output.write(f"routine={len(plan['routine'])}\n")
                output.write(f"commit={github.run('git', 'rev-parse', 'HEAD')}\n")
                output.write(f"plan_sha256={digest(plan_file)}\n")
        return 0

    plan = json.loads(plan_file.read_text())
    update = args.work / "update"
    if args.command == "resolve":
        result = resolve(plan, args.min_age_days)
        for path, text in read_files().items():
            (update / path).parent.mkdir(parents=True, exist_ok=True)
            (update / path).write_text(text)
        (update / "result.json").write_text(json.dumps(result))
        refused = [f"- {r['package']}: {r['reason']}" for r in result["refused"]]
        github.report("### Not updated this time\n" + ("\n".join(refused) or "None."))
        return 0

    run_id = os.environ["GITHUB_RUN_ID"]
    # The resolve job could have replaced this artifact, so match it to the plan job's output.
    if digest(plan_file) != os.environ["PLAN_SHA256"]:
        needs_help.updates_stopped(repo, "the plan changed after it was made")
        return 1
    failed = ""
    try:
        said = land(plan, update, repo, run_id, args.min_age_days)
        github.report(said)
    except Exception as error:  # Nobody watches these runs, so any failure must be reported.
        failed = github.explain(error)
        github.report(f"**Stopped:** {failed}")
        needs_help.updates_stopped(repo, failed)
    finally:
        if later := plan.get("later"):
            start_run(repo, later, args.min_age_days)
    if names := stuck(plan, update):
        needs_help.updates_stopped(repo, f"could not update {', '.join(names)}")
    elif not failed and "later" not in plan and said.startswith("Merged"):
        # A run that tries each package alone says nothing about the others.
        needs_help.settle(repo, needs_help.UPDATES)
    return 0  # The issue says what failed. A failed run on main could stop a deploy.


if __name__ == "__main__":
    sys.exit(main())
