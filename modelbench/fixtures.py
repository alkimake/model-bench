"""Load the packaged benchmark data and build the original Pi task dictionaries."""

import re
from pathlib import Path

import yaml


class FixtureLoader(yaml.SafeLoader):
    """Reject duplicate keys instead of silently dropping a task or file."""

    def construct_mapping(self, node, deep=False):
        result = {}
        for key_node, value_node in node.value:
            key = self.construct_object(key_node, deep=True)
            if not isinstance(key, str) or key in result:
                raise ValueError(
                    f"line {key_node.start_mark.line + 1}: duplicate or non-string key {key!r}"
                )
            result[key] = self.construct_object(value_node, deep=deep)
        return result


def load(path):
    with path.open(encoding="utf-8") as stream:
        try:
            doc = yaml.load(stream, Loader=FixtureLoader)
        except yaml.YAMLError as exc:
            raise ValueError(str(exc)) from exc
    for suite, key in (("pi", "tasks"), ("quality", "cases"), ("throughput", "prompts")):
        items = doc[suite][key]
        if not isinstance(items, dict) or not items:
            raise ValueError(f"{suite}.{key} must be a nonempty mapping")
        for name in items:
            if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", name) or name.startswith("prefill-"):
                raise ValueError(f"Invalid {suite} task ID {name!r}")
    speed = doc["throughput"]
    sizes = speed["prefill_sizes"]
    if (
        not isinstance(sizes, list)
        or any(type(n) is not int or not 0 < n <= 4194304 for n in sizes)
        or len(set(sizes)) != len(sizes)
    ):
        raise ValueError("Invalid or duplicate prefill sizes")
    for value in [speed["prefill_block"], speed["warmup"], *speed["prompts"].values()]:
        if not isinstance(value, str) or not value.strip():
            raise ValueError("Throughput prompts and prefill block must be nonempty strings")
    return doc


def pi_tasks(pi):
    result = {}
    for name, task in pi["tasks"].items():
        for field in ("problem", "title", "language", "check", "grade"):
            if not isinstance(task[field], str) or not task[field].strip():
                raise ValueError(f"Invalid {field} for Pi task {name}")
        for section in ("files", "hidden", "reference"):
            for filename, source in task[section].items():
                path = Path(filename)
                if (
                    path.is_absolute()
                    or not path.parts
                    or ".." in path.parts
                    or path.as_posix() != filename
                    or not isinstance(source, str)
                ):
                    raise ValueError(f"Invalid {section} entry {filename!r} for Pi task {name}")
        problem = task["problem"]
        allowed = task["allowed"]
        if (
            not allowed
            or set(allowed) != set(task["reference"])
            or not set(allowed) <= task["files"].keys()
        ):
            raise ValueError(f"Check allowed files and reference patch for {name}")
        if task["hidden"].keys() & task["files"].keys():
            raise ValueError(f"Hidden and starter files overlap for {name}")
        instruction = pi["instructions"].format(files=", ".join(allowed), check=task["check"])
        result[name] = {k: v for k, v in task.items() if k != "problem"}
        result[name]["prompt"] = problem + "\n" + instruction
    return result


FIXTURES = load(Path(__file__).with_name("fixtures.yaml"))
PI = FIXTURES["pi"]
QUALITY = FIXTURES["quality"]
THROUGHPUT = FIXTURES["throughput"]
TASKS = pi_tasks(PI)
