import json
import re
import xml.etree.ElementTree as ET
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
TIERS = ("required", "reviewer", "excellence")
RANK = {"pass": 0, "skip": 1, "fail": 2}


def read_tiers(spec):
    rows = re.findall(r"^\|\s*([a-z]\d+)\s*\|\s*(required|reviewer|excellence|control|contract)\s*\|",
                      spec.read_text(), re.MULTILINE)
    if not rows or len(dict(rows)) != len(rows):
        raise ValueError(f"Expected unique test ids in {spec}")
    return dict(rows)


def outcomes(folder, tiers):
    seen = {}
    for path in sorted(folder.glob("*.xml")):
        for case in ET.parse(path).iter("testcase"):
            match = re.match(r"test_([a-z]\d+)_", case.get("name", ""))
            if not match or match[1] not in tiers:
                continue
            key = match[1]
            state = "skip" if case.find("skipped") is not None else "pass"
            if case.find("error") is not None or case.find("failure") is not None:
                state = "fail"
            seen[key] = max(state, seen.get(key, state), key=RANK.get)
    return seen


def subject(folder, tiers):
    seen = outcomes(folder, tiers)
    metrics = folder / "metrics.json"
    scores = {}
    for tier in TIERS:
        ids = [key for key, level in tiers.items() if level == tier]
        scores[tier] = dict(passed=sum(seen.get(key) == "pass" for key in ids), total=len(ids))
    return dict(name=folder.name, scores=scores, outcomes=seen,
                metrics=json.loads(metrics.read_text()) if metrics.exists() else {})


def order(row):
    return (row["name"] != "ours", *(-row["scores"][tier]["passed"] for tier in TIERS), row["name"])


def scoreboard(report_dir, spec):
    tiers = read_tiers(spec)
    rows = sorted((subject(p, tiers) for p in report_dir.iterdir() if p.is_dir()), key=order)
    matrix = {key: {r["name"]: r["outcomes"].get(key, "missing") for r in rows} for key in tiers}
    behind = {key: [name for name, state in states.items() if state == "pass"]
              for key, states in matrix.items() if states.get("ours") in ("fail", "skip")
              and "pass" in states.values()}
    return dict(subjects=rows, tiers=tiers, matrix=matrix, behind=behind)


def table(headers, rows):
    def line(cells):
        return "| " + " | ".join(str(c).replace("|", "\\|").replace("\n", " ") for c in cells) + " |"
    return "\n".join([line(headers), line(["---"] * len(headers)), *(line(row) for row in rows)])


def metric(row, key):
    value = row["metrics"].get(key)
    if value is None:
        return "—"
    number = value["value"]
    shown = f"{number:.2f}" if isinstance(number, float) else str(number)
    return f"{shown} {value.get('unit', '')}".strip()


def markdown(board):
    rows = board["subjects"]
    names = [r["name"] for r in rows]
    scores = [[r["name"], *["{passed}/{total}".format(**r["scores"][t]) for t in TIERS]] for r in rows]
    keys = sorted({key for row in rows for key in row["metrics"]})
    metrics = [[key, *(metric(row, key) for row in rows)] for key in keys]
    matrix = [[key, board["tiers"][key], *(states[n] for n in names)] for key, states in board["matrix"].items()]
    behind = [[key, ", ".join(others)] for key, others in board["behind"].items()]
    return "\n\n".join(["# Scoreboard", "## Scores", table(["Subject", *TIERS], scores),
                        "Totals include every scored test in the specification.",
                        "## Metrics", table(["Metric", *names], metrics),
                        "## Test results", table(["Test", "Tier", *names], matrix),
                        "## Where we are behind", table(["Test", "Passing subjects"], behind)
                        if behind else "No recorded gaps."]) + "\n"


def write(report_dir=ROOT / ".report", spec=ROOT / "tests/SPEC.md"):
    report_dir.mkdir(exist_ok=True)
    board = scoreboard(report_dir, spec)
    (report_dir / "scoreboard.json").write_text(json.dumps(board, indent=2) + "\n")
    (report_dir / "scoreboard.md").write_text(markdown(board))
    return board


if __name__ == "__main__":
    write()
