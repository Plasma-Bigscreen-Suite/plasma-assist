"""neon-outage.yml repeats the jobs of ci.yml: they must stay the same, but for what the drill changes."""

import re
from pathlib import Path

WORKFLOWS = Path(__file__).resolve().parents[2] / ".github" / "workflows"
# The jobs a pull request waits for, by their name in ci.yml and in the drill.
JOBS = {
    "ci": "ci",
    "py315": "py315",
    "overlay": "overlay",
    "contract": "contract",
    "package": "package",
    "aarch64": "aarch64",
    "alpine": "alpine",
    "report": "drill-report",
}
# The step the drill adds to the job that is not a call of a shared workflow.
BLACKHOLE_STEP = "      - name: Blackhole hosts"


def jobs(name):
    """Each job of a workflow: its lines without comments."""
    text = (WORKFLOWS / name).read_text(encoding="utf-8").split("\njobs:\n")[1]
    found = {}
    for line in text.splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        if match := re.fullmatch(r"  ([\w-]+):", line):
            current = found.setdefault(match[1], [])
        else:
            current.append(line)
    return found


def compared(lines):
    """The job without what the drill adds, and without which revision of the shared CI runs."""
    kept, skipping = [], False
    for line in lines:
        if line == BLACKHOLE_STEP or line.startswith("      blackhole-hosts:"):
            skipping = True
        elif not line.startswith("        "):
            skipping = False
        if not skipping:
            kept.append(re.sub(r"(shreyasajj/ci/\S+?)@.*", r"\1", line))
    return kept


def test_the_drill_runs_the_jobs_of_ci():
    ci, drill = jobs("ci.yml"), jobs("neon-outage.yml")
    assert list(drill) == list(JOBS.values())
    required = ", ".join(name for name in JOBS if name != "report")
    assert ci["report"][0] == f"    needs: [{required}]"
    for ours, theirs in JOBS.items():
        assert compared(drill[theirs]) == compared(ci[ours]), ours


def test_every_job_with_tests_cannot_reach_neon():
    drill = jobs("neon-outage.yml")
    for name in ("ci", "py315", "overlay", "contract", "aarch64", "alpine"):
        assert re.search(r"^      blackhole-hosts: [&*]neon", "\n".join(drill[name]), re.M), name
    package = drill["package"]
    step = package.index(BLACKHOLE_STEP)
    assert package[step - 1] == "    steps:"
    assert package[step + 3] == "          hosts: *neon"
    # The domain ci.yml forbids, which this file therefore cannot spell out.
    domain = drill["ci"][drill["ci"].index("      forbid-hosts: |") + 1].strip()
    for host in (f"archive.{domain}", f"origin.archive.{domain}", "files.kde.org"):
        assert f"        {host}" in drill["ci"]


def test_the_drill_holds_no_write_permission():
    text = (WORKFLOWS / "neon-outage.yml").read_text(encoding="utf-8")
    assert "\npermissions: {}\n" in text
    assert not re.search(r"^\s+[\w-]+: write$", text, re.M)
