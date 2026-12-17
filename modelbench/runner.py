"""One workload at a time. Resume only matching, complete checkpoints."""

import hashlib
import json
import secrets
from contextlib import contextmanager

from . import pi, quality, throughput
from .cases import CASES
from .endpoint import Endpoint
from .fixtures import PI, QUALITY, TASKS

SUITES = ("pi", "quality", "throughput")
SEEDS = (1009, 2027, 3037, 4051, 5059)


def digest(obj):
    return hashlib.sha256(json.dumps(obj, sort_keys=True).encode()).hexdigest()


def save(path, data):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(
        json.dumps(data, indent=2, ensure_ascii=False, allow_nan=False) + "\n", encoding="utf-8"
    )
    tmp.replace(path)


@contextmanager
def serial(root):
    import fcntl

    root.mkdir(parents=True, exist_ok=True)
    with (root / ".lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise RuntimeError("Another run is using this output directory") from None
        yield


def workloads(suite, prefill):
    if suite == "pi":
        return TASKS
    if suite == "quality":
        return {c["id"]: c for c in CASES}
    return throughput.workloads(prefill)


def fixture_digest(suite, pool):
    # Version 1 only hashed the task dictionaries. Preserve existing checkpoints
    # until a shared input that was previously hardcoded actually changes.
    if suite == "quality" and any(c["group"] == "tools" for c in pool.values()):
        shared = QUALITY["tool_instruction"]
        original = "9749322c5f79f398985974ce48fa0f5380edc6a650b13800c0980824d71b3dea"
    elif suite == "throughput" and any(isinstance(v, int) for v in pool.values()):
        shared = throughput.BLOCK
        original = "24e9152a30bb4bcf5fe795ec01d59aa14b748d7b437ae49ce0ed0cd41046aa34"
    else:
        return digest(pool)
    return digest(pool) if digest(shared) == original else digest([pool, shared])


def plan(args, suite):
    pool = workloads(suite, args.prefill)
    if args.task:
        missing = set(args.task) - pool.keys()
        if missing:
            raise ValueError(f"Unknown task(s): {', '.join(sorted(missing))}. Use list {suite}.")
        pool = {k: v for k, v in pool.items() if k in args.task}
    rounds = 1 if suite == "quality" else args.rounds
    settings = {
        "schema": 1,
        "suite": suite,
        "tasks": list(pool),
        "fixtures": fixture_digest(suite, pool),
        "rounds": rounds,
    }
    if suite == "pi":
        seeds = [
            SEEDS[i] if i < len(SEEDS) else SEEDS[-1] + 1009 * (i - len(SEEDS) + 1)
            for i in range(rounds)
        ]
        if args.seed is not None:
            seeds = list(range(args.seed, args.seed + rounds))
        settings.update(
            seeds=seeds,
            temperature=args.temperature,
            context=args.context,
            turns=pi.LIMIT,
            tokens=pi.TOKENS,
            seconds=pi.WALL,
        )
    if suite == "throughput":
        settings.update(api=args.api)
    return settings, pool


def pilot(endpoint, model, settings):
    marker = secrets.token_hex(6)
    result, _ = pi.attempt(
        endpoint,
        model,
        {"sample.txt": marker + "\n"},
        PI["pilot"],
        settings["temperature"],
        1234,
        settings["context"],
    )
    if (
        result["exit"]
        or not any(e.get("tool") == "read" for e in result["events"])
        or not any(e.get("stop") == "stop" and marker in e["text"] for e in result["events"])
    ):
        raise RuntimeError(
            "Unscored Pi read check failed. Check tool calling and low reasoning support."
        )


def checkpoint(path, config):
    row = json.loads(path.read_text(encoding="utf-8"))
    plan = config["plan"]
    suite = plan["suite"]
    num = row["round"]
    if (
        row["config_hash"] != digest(config)
        or row["suite"] != suite
        or row["task"] not in plan["tasks"]
        or not 1 <= num <= plan["rounds"]
        or path.name != f"{num:03d}-{row['task']}.json"
        or any(row[k] != config[k] for k in ("name", "model", "engine"))
        or row["seed"] != (plan["seeds"][num - 1] if suite == "pi" else 1234)
        or row["temperature"] != plan.get("temperature", 0)
        or "seconds" not in row
        or ("tok_s" if suite == "throughput" else "verdict") not in row
    ):
        raise ValueError(f"Invalid checkpoint {path}")
    return row


def run_block(args, endpoint, model, settings, pool):
    suite = settings["suite"]
    name = args.label or model
    info = {"name": name, "model": model, "engine": args.engine}
    folder = args.out / "raw" / suite / digest(name)[:20]
    folder.mkdir(parents=True, exist_ok=True)
    config = dict(**info, plan=settings, server_hash=digest(args.base_url.rstrip("/")))
    if suite == "pi":
        config["runtime"] = pi.versions("registry" in pool)
    meta = folder / "config.json"
    if meta.exists() and json.loads(meta.read_text(encoding="utf-8")) != config:
        raise ValueError(f"Changed {suite} setup for {name}. Use a different --out or --label.")
    if not meta.exists():
        save(meta, config)
    speed = throughput.Throughput(endpoint, model, args.api)
    warmed = False
    total = len(pool) * settings["rounds"]
    for num in range(1, settings["rounds"] + 1):
        speed_ready = False
        for i, (key, task) in enumerate(pool.items(), 1):
            dest = folder / f"{num:03d}-{key}.json"
            identity = dict(**info, suite=suite, task=key, round=num, config_hash=digest(config))
            if dest.exists():
                checkpoint(dest, config)
                continue
            if not warmed and suite != "throughput":
                if suite == "pi":
                    print(f"{name}: checking tool calling", flush=True)
                    endpoint.complete(
                        {
                            "model": model,
                            "messages": [{"role": "user", "content": PI["warmup"]}],
                            "max_tokens": 8,
                            "temperature": 0,
                            "reasoning_effort": "none",
                        },
                        timeout=570,
                    )
                    pilot(endpoint, model, settings)
                else:
                    if any(c["group"] in ("code", "repair") for c in pool.values()):
                        quality.probe()
                warmed = True
            print(
                f"{name} {suite} {(num - 1) * len(pool) + i}/{total} {key}", end=" … ", flush=True
            )
            if suite == "pi":
                seed = settings["seeds"][num - 1]
                result = pi.grade(
                    endpoint, model, task, settings["temperature"], seed, settings["context"]
                )
                result.update(
                    seed=seed, temperature=settings["temperature"], group=task["language"]
                )
            elif suite == "quality":
                result = quality.measure(endpoint, model, task)
                result.update(
                    group="format" if task["group"] == "exact" else task["group"],
                    seed=1234,
                    temperature=0,
                )
            else:
                if not speed_ready:
                    speed.warm(any(isinstance(v, int) for v in pool.values()))
                    speed_ready = True
                result = speed.measure(task)
                result.update(
                    group="prefill" if isinstance(task, int) else "decode", seed=1234, temperature=0
                )
            save(dest, dict(**identity, **{k: v for k, v in result.items() if k not in identity}))
            outcome = result.get("verdict") or f"{result['tok_s']:.2f} tok/s"
            print(f"{outcome}, {result['seconds']:.2f}s", flush=True)


def run(args):
    endpoint = Endpoint(args.base_url)
    plans = [plan(args, suite) for suite in (SUITES if args.suite == "all" else [args.suite])]
    with serial(args.out):
        for model in args.model:
            for settings, pool in plans:
                run_block(args, endpoint, model, settings, pool)
