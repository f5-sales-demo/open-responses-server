"""Run a locked scanner and publish only complete, validated JSON reports."""

import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

from packaging.utils import canonicalize_name
from packaging.version import Version


def findings(items, *required_strings):
    if not isinstance(items, list) or any(
        not isinstance(item, dict)
        or any(not isinstance(item.get(key), str) or not item[key] for key in required_strings)
        for item in items
    ):
        raise ValueError("invalid findings list")
    return items


def check_bandit(report):
    if not isinstance(report, dict) or report.get("errors") != []:
        raise ValueError("invalid Bandit report or files skipped during scanning")
    metrics = report.get("metrics")
    totals = metrics.get("_totals") if isinstance(metrics, dict) else None
    if not isinstance(totals, dict) or not isinstance(totals.get("loc"), int) or totals["loc"] < 1:
        raise ValueError("Bandit reported no scanned source lines")
    return len(findings(report.get("results"), "test_id", "filename", "issue_text"))


def check_pylint(report, status):
    diagnostics = findings(report, "type", "message-id", "symbol", "message")
    flags = {"fatal": 1, "error": 2, "warning": 4, "refactor": 8, "convention": 16}
    expected_status = 0
    for item in diagnostics:
        code = item["message-id"]
        if code.startswith(("F", "E00", "W00", "R00")):
            raise ValueError(f"Pylint reported an analysis or configuration error ({code})")
        if item["type"] not in flags:
            raise ValueError("invalid Pylint diagnostic type")
        expected_status |= flags[item["type"]]
    if status != expected_status:
        raise ValueError(f"Pylint exit status {status} disagrees with its report")
    return len(diagnostics)


def locked_dependencies(requirements):
    from pip_requirements_parser import RequirementsFile

    parsed = RequirementsFile.from_file(str(requirements))
    if parsed.invalid_lines or parsed.options or not parsed.requirements:
        raise ValueError("invalid or empty production requirements export")
    dependencies = {}
    for entry in parsed.requirements:
        pins = list(entry.specifier)
        if entry.is_editable or entry.is_url or not entry.hash_options:
            raise ValueError("production export contains an editable, URL, or unhashed requirement")
        if len(pins) != 1 or pins[0].operator != "==":
            raise ValueError("production export contains an unpinned requirement")
        name = canonicalize_name(entry.name)
        version = Version(pins[0].version)
        dependencies.setdefault(name, {}).setdefault(version, set()).update(entry.hash_options)
    return dependencies


def check_audit(report, expected):
    if not isinstance(report, dict) or report.get("fixes") != []:
        raise ValueError("invalid pip-audit report")
    scanned = set()
    count = 0
    for entry in findings(report.get("dependencies"), "name"):
        if "skip_reason" in entry:
            raise ValueError(f"pip-audit skipped {entry['name']}: {entry['skip_reason']}")
        if not isinstance(entry.get("version"), str):
            raise ValueError("invalid pip-audit dependency version")
        package = (canonicalize_name(entry["name"]), Version(entry["version"]))
        if package in scanned:
            raise ValueError(f"pip-audit reported {entry['name']} more than once")
        scanned.add(package)
        count += len(findings(entry.get("vulns"), "id"))
    if scanned != expected:
        raise ValueError("pip-audit inventory differs from the locked production export")
    return count


def run_report(command, report_file):
    status = subprocess.run(command, check=False).returncode
    return status, json.loads(report_file.read_text(encoding="utf-8"))


def check_exit_status(scanner, status, count):
    if status != int(count > 0):
        raise ValueError(f"{scanner} exit status {status} disagrees with its report")


def audit_locked(temporary, report_file):
    requirements = temporary / "requirements.txt"
    subprocess.run(
        ["uv", "export", "--locked", "--no-dev", "--no-emit-project",
         "--format", "requirements-txt", "--output-file", str(requirements), "--quiet"],
        check=True,
    )
    locked = locked_dependencies(requirements)
    versions_by_name = {name: sorted(versions) for name, versions in locked.items()}
    inputs = temporary / "audit-requirements.txt"
    complete_report = {"dependencies": [], "fixes": []}
    count = 0

    # Audit every locked version, including conditional Windows and Python pins.
    # pip-audit accepts one version of each package per requirements set.
    for index in range(max(map(len, versions_by_name.values()))):
        expected = {
            (name, versions[index]) for name, versions in versions_by_name.items()
            if index < len(versions)
        }
        with inputs.open("w", encoding="utf-8") as stream:
            for name, version in sorted(expected):
                hashes = " ".join(f"--hash={value}" for value in sorted(locked[name][version]))
                print(f"{name}=={version} {hashes}", file=stream)

        report_file.unlink(missing_ok=True)
        status, report = run_report(
            ["pip-audit", "--disable-pip", "--require-hashes", "--progress-spinner", "off",
             "-r", str(inputs), "-f", "json", "-o", str(report_file)],
            report_file,
        )
        batch_count = check_audit(report, expected)
        check_exit_status("pip-audit", status, batch_count)
        count += batch_count
        complete_report["dependencies"].extend(report["dependencies"])

    report_file.write_text(json.dumps(complete_report) + "\n", encoding="utf-8")
    return count, len(complete_report["dependencies"])


def scan(scanner, output, source):
    output.unlink(missing_ok=True)
    coverage = ""
    with TemporaryDirectory(dir=output.parent) as directory:
        temporary = Path(directory)
        report_file = temporary / output.name
        if scanner == "bandit":
            status, report = run_report(
                ["bandit", "-r", str(source), "-f", "json", "-o", str(report_file)],
                report_file,
            )
            count = check_bandit(report)
            check_exit_status(scanner, status, count)
        elif scanner == "pylint":
            status, report = run_report(
                ["pylint", "--rcfile=.pylintrc", f"--output-format=json:{report_file}", str(source)],
                report_file,
            )
            count = check_pylint(report, status)
        else:
            count, dependencies = audit_locked(temporary, report_file)
            coverage = f" across {dependencies} locked production dependencies"
        report_file.replace(output)

    summary = f"{scanner}: {count} findings{coverage}"
    print(summary, flush=True)
    if summary_path := os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(summary_path, "a", encoding="utf-8") as summary_file:
            print(f"- {summary}", file=summary_file)
    return int(scanner == "pip-audit" and count > 0)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("scanner", choices=("bandit", "pylint", "pip-audit"))
    parser.add_argument("output", type=Path)
    parser.add_argument("--source", type=Path, default=Path("src"))
    args = parser.parse_args()
    try:
        return scan(args.scanner, args.output, args.source)
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        print(f"{args.scanner} failed: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
