"""Sort the open Dependabot alerts: routine for the dark factory, or a task for the light one.

The rest needs a person, and the run's page says why. This writes the plan that
../dark_factory/update_dependencies.py follows, and starts at most one task for the agents.

Only the standard library is used. docs/dependency_factory.md has the rules and the reasons for
them.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parents[1]))  # for the other folders

from shared import github, lockfiles
from shared.settings import FactoryError


class MajorUpgrade(FactoryError):
    """The fix is in another major version, so code may have to change with it."""


def unit_id(unit: dict) -> str:
    """`npm:vite`. A name alone is not enough, because npm and PyPI share some names."""
    return f"{unit['ecosystem']}:{unit['package']}"


# --- Sort the alerts ---------------------------------------------------------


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


# --- The plan ----------------------------------------------------------------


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


def tell_plan(plan: dict, asked: tuple[str, str] | None) -> None:
    """What the last job says, unless a later one lands an update."""
    waits = [
        f"{a['package']}: {'needs a major upgrade' if lane == 'agent' else a['reason']}"
        for lane in ("agent", "person")
        for a in plan[lane]
    ]
    story = ["Not updated by this run:\n" + "\n".join(dict.fromkeys(waits))] if waits else []
    if plan["routine"]:
        names = ", ".join(unit_id(unit) for unit in plan["routine"])
        github.tell("The update did not finish", f"It was about {names}.", *story)
    elif asked:
        title, link = asked
        github.tell(f"Started the agent: {title}", github.linked(github.RUN, link), *story)
    else:
        github.tell("Nothing to update", *story)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--work", type=Path, required=True, help="folder for the plan")
    parser.add_argument("--packages", default="", help="only these, separated by spaces")
    parser.add_argument("--one-at-a-time", action="store_true", help="only the first package")
    parser.add_argument("--include-untested", action="store_true", help="for a person's own run")
    args = parser.parse_args()
    repo = os.environ["GITHUB_REPOSITORY"]
    plan_file = args.work / "plan.json"
    args.work.mkdir(parents=True, exist_ok=True)

    plan = make_plan(open_alerts(repo), lockfiles.read_files(), args.include_untested)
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
    asked = None
    if not plan["routine"] and not args.packages:
        if asked := github.ask_agent(repo, agent_tasks(plan["agent"])):
            github.report(f"Asked the agent for: {asked[0]}")
    if path := os.environ.get("GITHUB_OUTPUT"):
        with open(path, "a") as output:
            output.write(f"routine={len(plan['routine'])}\n")
            output.write(f"commit={github.run('git', 'rev-parse', 'HEAD')}\n")
            output.write(f"plan_sha256={digest(plan_file)}\n")
        tell_plan(plan, asked)
    return 0


if __name__ == "__main__":
    sys.exit(main())
