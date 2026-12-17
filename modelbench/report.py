"""Rebuild shareable reports from local, completed attempts."""

import csv
import json
from collections import Counter, defaultdict
from pathlib import Path
from statistics import median

from .runner import SUITES, checkpoint, digest, fixture_digest, save, workloads


def middle(rows, key):
    values = [r[key] for r in rows if r.get(key) is not None]
    return round(median(values), 3) if values else None


def grouped(rows, field):
    buckets = defaultdict(list)
    for r in rows:
        buckets[r[field]].append(r)
    return buckets


def summarize(data, config, rows):
    plan = config["plan"]
    suite = plan["suite"]
    base = {
        "suite": suite,
        "name": config["name"],
        "model": config["model"],
        "engine": config["engine"],
    }
    by_task = grouped(rows, "task")
    if suite == "throughput":
        for key, group in by_task.items():
            rates = [r["tok_s"] for r in group]
            data["throughput"].append(
                dict(
                    **base,
                    api=plan["api"],
                    task=key,
                    completed=len(group),
                    planned=plan["rounds"],
                    median_tok_s=middle(group, "tok_s"),
                    min_tok_s=min(rates),
                    max_tok_s=max(rates),
                    median_seconds=middle(group, "seconds"),
                )
            )
        return
    passed = sum(r["verdict"] == "pass" for r in rows)
    score = dict(
        **base,
        completed=len(rows),
        planned=len(plan["tasks"]) * plan["rounds"],
        passed=passed,
        percent=round(100 * passed / len(rows), 2),
        median_seconds=middle(rows, "seconds"),
        median_tokens=middle(rows, "tokens"),
        generated=sum(r["tokens"] for r in rows)
        if all(r.get("tokens") is not None for r in rows)
        else None,
    )
    if suite == "pi":
        full = []
        for num, group in grouped(rows, "round").items():
            passes = sum(r["verdict"] == "pass" for r in group)
            data["rounds"].append(
                dict(
                    **base,
                    round=num,
                    seed=group[0]["seed"],
                    passed=passes,
                    completed=len(group),
                    planned=len(plan["tasks"]),
                )
            )
            if len(group) == len(plan["tasks"]):
                full.append(passes)
        complete = [g for g in by_task.values() if len(g) == plan["rounds"]]
        score.update(
            working=sum(r["working"] for r in rows),
            timeouts=sum(r["verdict"] == "timeout" for r in rows),
            always_passed=sum(all(r["verdict"] == "pass" for r in g) for g in complete),
            complete_tasks=len(complete),
            best=max(full, default=None),
            worst=min(full, default=None),
            avg_passes=round(sum(full) / len(full), 2) if full else None,
            median_decode_tok_s=middle(rows, "decode_tps"),
        )
    for key, group in grouped(rows, "group").items():
        data["categories"].append(
            dict(
                **base,
                group=key,
                passed=sum(r["verdict"] == "pass" for r in group),
                completed=len(group),
            )
        )
    for key, group in by_task.items():
        misses = Counter(r["verdict"] for r in group if r["verdict"] != "pass")
        for reason, count in misses.most_common():
            data["failures"].append(
                dict(**base, task=key, reason=reason, count=count, completed=len(group))
            )
    data["scores"].append(score)


def collect(root):
    data = {
        k: []
        for k in ("configs", "attempts", "scores", "rounds", "failures", "categories", "throughput")
    }
    data["tasks"] = {}
    for meta in sorted((root / "raw").glob("*/*/config.json")):
        config = json.loads(meta.read_text(encoding="utf-8"))
        plan = config["plan"]
        suite = plan["suite"]
        keys = plan["tasks"]
        if (
            suite not in SUITES
            or plan["schema"] != 1
            or meta.parent.parent.name != suite
            or meta.parent.name != digest(config["name"])[:20]
        ):
            raise ValueError(f"Invalid configuration {meta}")
        sizes = [int(k.removeprefix("prefill-")) for k in keys if k.startswith("prefill-")]
        pool = workloads(suite, sizes)
        if fixture_digest(suite, {k: pool[k] for k in keys}) != plan["fixtures"]:
            raise ValueError(
                f"Task definitions changed. Export with the original version of modelbench for {meta}."
            )
        tasks = data["tasks"].setdefault(suite, {})
        for key in keys:
            task = pool[key]
            if isinstance(task, dict):
                tasks[key] = {
                    k: task[k]
                    for k in ("title", "prompt", "expected", "allowed", "tools")
                    if k in task
                }
        rows = []
        for file in sorted(meta.parent.glob("*.json")):
            if file == meta:
                continue
            rows.append(checkpoint(file, config))
        rows.sort(key=lambda r: (r["round"], keys.index(r["task"])))
        if rows:
            data["configs"].append(config)
            data["attempts"].extend(rows)
            summarize(data, config, rows)
    if not data["attempts"]:
        raise ValueError(f"No completed attempts under {root}/raw")
    data["failures"].sort(key=lambda f: -f["count"])
    return data


def safe_cell(value):
    if isinstance(value, str) and value.lstrip().startswith(("=", "+", "-", "@")):
        return "'" + value
    return value


def export(root, formats):
    data = collect(root)
    if "json" in formats:
        save(root / "results.json", data)
    if "html" in formats:
        template = Path(__file__).with_name("report.html").read_text(encoding="utf-8")
        encoded = json.dumps(data, allow_nan=False).replace("<", r"\u003c")
        (root / "results.html").write_text(template.replace("__DATA__", encoded), encoding="utf-8")
    if "csv" in formats:
        for key in ("scores", "rounds", "categories", "failures", "throughput", "attempts"):
            rows = data[key]
            fields = list(dict.fromkeys(k for r in rows for k in r))
            if key == "attempts":
                fields = [
                    "suite",
                    "name",
                    "model",
                    "engine",
                    "task",
                    "group",
                    "round",
                    "seed",
                    "temperature",
                    "verdict",
                    "working",
                    "seconds",
                    "input",
                    "tokens",
                    "tools",
                    "tool_errors",
                    "decode_tps",
                    "tok_s",
                ]
            if not fields:
                continue
            with (root / (key + ".csv")).open("w", newline="", encoding="utf-8") as stream:
                writer = csv.writer(stream)
                writer.writerow(fields)
                writer.writerows([safe_cell(r.get(k)) for k in fields] for r in rows)
    print(f"Exported {len(data['attempts'])} attempts to {root} ({', '.join(formats)})")
