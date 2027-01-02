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
import re
import sys
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parents[1]))  # for the other folders

from shared import github, lockfiles, needs_help
from shared.settings import FactoryError


class NotRoutine(FactoryError):
    """The script cannot land the fix, but an agent can work on it."""


class OwnerOnly(FactoryError):
    """There is a fix, but neither the script nor an agent may make it."""


class Malware(OwnerOnly):
    """The package itself is hostile. An update is not enough, because it may have read keys."""


MAJOR = "needs a major upgrade"
MALWARE = "malware"  # GitHub's word for it. Every other alert is "general".


def unit_id(unit: dict) -> str:
    """`npm:vite`. A name alone is not enough, because npm and PyPI share some names."""
    return f"{unit['ecosystem']}:{unit['package']}"


# --- Sort the alerts ---------------------------------------------------------


def open_alerts(repo: str) -> list[dict]:
    query = """.[] | {
      number, kind: .security_advisory.classification,
      severity: .security_advisory.severity, path: .dependency.manifest_path,
      ecosystem: .dependency.package.ecosystem, package: .dependency.package.name,
      range: .security_vulnerability.vulnerable_version_range,
      fix: .security_vulnerability.first_patched_version.identifier}"""
    url = f"repos/{repo}/dependabot/alerts?state=open&per_page=100"
    rows = github.run("gh", "api", "--paginate", url, "-q", query).splitlines()
    return [json.loads(row) for row in rows]


def route(alert: dict, files: dict[str, str], tested: set, include_untested: bool) -> list[str]:
    """Return the release lines to fix, or raise with the reason a person is needed."""
    if alert["kind"] == MALWARE:
        if gone(alert, files):
            return []
        raise Malware(f"GitHub reports malware in it, in {alert['path']}")
    if alert["path"] not in lockfiles.LOCKS:
        raise uncovered(alert)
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
            raise NotRoutine("only an app that CI does not test uses it")
    if any(
        lockfiles.line(ecosystem, v) != lockfiles.line(ecosystem, alert["fix"]) for v in versions
    ):
        raise NotRoutine(f"{MAJOR}, {', '.join(versions)} to {alert['fix']}")
    return sorted({lockfiles.line(ecosystem, v) for v in versions})


def gone(alert: dict, files: dict[str, str]) -> bool:
    """Whether main no longer has this malware. In doubt it does, so that the owner hears of it."""
    try:
        return alert["path"] in lockfiles.LOCKS and not lockfiles.vulnerable(alert, files)
    except FactoryError:  # such as a range that the script cannot read
        return False


def uncovered(alert: dict) -> FactoryError:
    """Who gets an alert for a file that the script does not know, such as a package-lock.json."""
    if not alert["fix"]:
        return FactoryError("no fixed release yet")
    if reason := lockfiles.held(alert["package"]):
        return FactoryError(reason)
    # An agent's task quotes these. Each part of the range on its own, so that all of it is read.
    lockfiles.version(alert["fix"])
    for clause in alert["range"].split(","):
        lockfiles.in_range("0", clause)
    if not re.fullmatch(r"[\w.@/-]+", alert["package"]):
        return FactoryError("its name is not understood")
    if lockfiles.steers(alert["path"]):
        return OwnerOnly(f"{alert['path']} is in a folder that only a person may change")
    return NotRoutine(f"the script does not update {alert['path']}")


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
            lane = agent if isinstance(error, NotRoutine) else person
            owner = {"owner": True} if isinstance(error, OwnerOnly) else {}
            if isinstance(error, Malware):
                owner["malware"] = True
            lane.append({**alert, "reason": str(error), **owner})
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


def leave_to_agent(plan: dict, had: set[str]) -> None:
    """Skip an update that failed the tests, so that the agent got it. They would only fail again."""
    for unit in list(plan["routine"]):
        if agent_task(unit["alerts"], "")[0] in had:
            plan["routine"].remove(unit)
            plan["agent"] += [{**a, "reason": "the agents have it"} for a in unit["alerts"]]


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
        "in the pyproject.toml beside each uv.lock for Python. In any other file, raise the "
        "version there, and let the package manager write the lockfile beside it, if there is one."
    )


def agent_tasks(alerts: list[dict]) -> list[tuple[str, str]]:
    """One task for each package that the script cannot update, the most severe first."""
    packages = defaultdict(list)
    for alert in sorted(
        alerts, key=lambda a: ("critical", "high", "medium", "low").index(a["severity"])
    ):
        packages[alert["ecosystem"], alert["package"]].append(alert)
    major = "That is a new major version, so read what it changed."
    other = "The script that lands routine updates cannot do this one: {}."
    tasks = []
    for found in packages.values():
        reasons = list(dict.fromkeys(alert["reason"] for alert in found))
        new = any(reason.startswith(MAJOR) for reason in reasons)
        tasks.append(agent_task(found, major if new else other.format("; ".join(reasons))))
    return tasks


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
    for title, lane in (("For the agents", "agent"), ("Not for the factory", "person")):
        reasons = dict.fromkeys(f"- {a['package']}: {a['reason']}" for a in plan[lane])
        github.report(f"### {title}\n" + ("\n".join(reasons) or "None."))


def tell_plan(plan: dict, asked: tuple[str, str] | None) -> None:
    """What the last job says, unless a later one lands an update."""
    waits = [
        f"{a['package']}: {MAJOR if a['reason'].startswith(MAJOR) else a['reason']}"
        for lane in ("agent", "person")
        for a in plan[lane]
    ]
    story = ["Not updated by this run:\n" + "\n".join(dict.fromkeys(waits))] if waits else []
    if bad := dict.fromkeys(a["package"] for a in plan["person"] if a.get("malware")):
        github.tell(f"Malware in {', '.join(bad)}", needs_help.LOOK, *story)
    elif plan["routine"]:
        names = ", ".join(unit_id(unit) for unit in plan["routine"])
        github.tell("The update did not finish", f"It was about {names}.", *story)
    elif asked:
        title, link = asked
        github.tell(f"Started the agent: {title}", github.linked(github.RUN, link), *story)
    else:
        github.tell("Nothing to update", *story)


def tell_owner(repo: str, plan: dict) -> None:
    """Ask for what only the owner can do, or close each issue once nothing of it is left."""
    waits = [a for a in plan["person"] if a.get("owner")]
    for name, ask, malware in (
        (needs_help.MALWARE, needs_help.malware_found, True),
        (needs_help.BY_HAND, needs_help.owner_updates, False),
    ):
        mine = [a for a in waits if a.get("malware", False) == malware]
        if left := dict.fromkeys(f"{a['package']}: {a['reason']}" for a in mine):
            ask(repo, "; ".join(left))
        else:
            needs_help.settle(repo, name)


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
    elif plan["routine"] and os.environ.get("AGENT_IS_ON") == "true":
        leave_to_agent(plan, github.agents_now(repo)[0])
    if args.one_at_a_time:
        plan["later"] = [unit_id(unit) for unit in plan["routine"][1:]]
        plan["routine"] = plan["routine"][:1]
    plan_file.write_text(json.dumps(plan, indent=1))
    report_plan(plan)
    # In a run with nothing routine, one of the other updates goes to the agent.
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
        if not args.packages:
            tell_owner(repo, plan)
    return 0


if __name__ == "__main__":
    sys.exit(main())
