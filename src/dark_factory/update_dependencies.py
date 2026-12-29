"""Fix routine Dependabot alerts and land them on main without a person.

../triggers/dependencies.py sorts the alerts and writes the plan. Then the workflow runs two commands,
each in a job with only the access it needs:

  resolve  raises version floors and regenerates the lockfiles, one package at a time
  land     checks the result again, opens a pull request, and merges it when Tests pass

Only the standard library is used, so nothing the factory updates runs inside `land`.
docs/dependency_factory.md has the rules and the reasons for them.
"""

from __future__ import annotations

import argparse
import contextlib
import json
import os
import sys
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parents[1]))  # for the other folders

from shared import github, lockfiles, needs_help
from shared.settings import FactoryError
from triggers import dependencies

RULES = (
    "https://github.com/EmilioEsposito/software-factory/blob/main/docs/dependency_factory.md"
    "#what-it-lands"
)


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
        name, before = dependencies.unit_id(unit), lockfiles.read_files()
        try:
            write_files(lockfiles.raise_floors(unit, before))
            regenerate(unit, min_age_days)
            reasons = problems([unit], before, lockfiles.read_files(), min_age_days)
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
    return [
        dependencies.unit_id(unit)
        for unit in plan["routine"]
        if dependencies.unit_id(unit) in names
    ]


def start_run(repo: str, packages: list[str], min_age_days: int) -> None:
    inputs = {
        "packages": " ".join(packages),
        "one_at_a_time": "true",
        "min_age_days": min_age_days,
    }
    fields = [part for key, value in inputs.items() for part in ("-f", f"{key}={value}")]
    github.run("gh", "workflow", "run", github.UPDATES, "--repo", repo, "--ref", "main", *fields)


def land(plan: dict, update: Path, repo: str, run_id: str, min_age_days: int) -> str:
    """Merge the update once Tests pass. Returns the line to report, or raises to ask for help."""
    worker, reviewer = os.environ["WORKER_TOKEN"], os.environ["REVIEWER_TOKEN"]
    if not (worker and reviewer):
        raise FactoryError("one of the bots could not sign in to GitHub")
    if not (update / "result.json").exists():
        raise FactoryError("the resolve job did not finish")
    accepted = set(json.loads((update / "result.json").read_text())["accepted"])
    units = [unit for unit in plan["routine"] if dependencies.unit_id(unit) in accepted]
    if not units:
        return "Nothing to land."

    # Package managers ran in the resolve job. Take only lockfiles from it, write the floors
    # again here, and repeat every check before anything can reach main.
    before, offered = lockfiles.read_files(), lockfiles.read_files(update)
    after = {**before, **{path: offered[path] for path in lockfiles.LOCKS}}
    for unit in units:
        after.update(lockfiles.raise_floors(unit, after))
    if any(after[path] != offered[path] for path in lockfiles.MANIFESTS):
        raise FactoryError("the resolve job changed more than the version floors")
    if reasons := problems(units, before, after, min_age_days):
        raise FactoryError("; ".join(reasons))
    write_files(after)

    names = [dependencies.unit_id(unit) for unit in units]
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
            if asked := github.ask_agent(repo, [dependencies.agent_task(units[0]["alerts"], why)]):
                failed = f"Tests failed with the {names[0]} update in {pull}. The agent has it now."
                return f"{failed}\n\n{github.linked(github.RUN, asked[1])}"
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


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("command", choices=["resolve", "land"])
    parser.add_argument("--work", type=Path, required=True, help="folder shared by the commands")
    parser.add_argument("--min-age-days", type=int, default=lockfiles.MIN_AGE_DAYS)
    args = parser.parse_args()
    repo = os.environ["GITHUB_REPOSITORY"]
    plan_file = args.work / "plan.json"
    plan = json.loads(plan_file.read_text())
    update = args.work / "update"
    if args.command == "resolve":
        result = resolve(plan, args.min_age_days)
        for path, text in lockfiles.read_files().items():
            (update / path).parent.mkdir(parents=True, exist_ok=True)
            (update / path).write_text(text)
        (update / "result.json").write_text(json.dumps(result))
        refused = [f"- {r['package']}: {r['reason']}" for r in result["refused"]]
        github.report("### Not updated this time\n" + ("\n".join(refused) or "None."))
        return 0

    run_id = os.environ["GITHUB_RUN_ID"]
    # The resolve job could have replaced this artifact, so match it to the plan job's output.
    if dependencies.digest(plan_file) != os.environ["PLAN_SHA256"]:
        github.tell("The update stopped", "The plan changed after it was made.", needs_help.LOOK)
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
    names = stuck(plan, update)
    more = [f"Could not update {', '.join(names)}."] * bool(names)
    more += [needs_help.LOOK] * bool(failed or names)
    if failed:
        github.tell("The update stopped", failed, *more)
    else:
        github.tell(github.headline(said), said, *more)
    if names:
        needs_help.updates_stopped(repo, f"could not update {', '.join(names)}")
    elif not failed and "later" not in plan and said.startswith("Merged"):
        # A run that tries each package alone says nothing about the others.
        needs_help.settle(repo, needs_help.UPDATES)
    return 0  # The issue says what failed. A failed run on main could stop a deploy.


if __name__ == "__main__":
    sys.exit(main())
