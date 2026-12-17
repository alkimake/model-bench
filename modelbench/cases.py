"""Expand shared quality instructions and tool definitions once per case."""

from .fixtures import QUALITY


def quality_cases(quality):
    tools = quality["tools"]
    functions = {t["function"]["name"] for t in tools}
    for name, case in quality["cases"].items():
        group = case["group"]
        expected = case["expected"]
        if group not in ("code", "repair", "tools", "reason", "format", "exact", "lookup"):
            raise ValueError(f"Unknown quality group {group!r} for {name}")
        if group in ("reason", "exact") and not isinstance(expected, str):
            raise ValueError(f"Quote the expected text for {name}")
        if group in ("code", "repair"):
            if not expected or not all(
                isinstance(x, list) and len(x) == 2 and isinstance(x[0], list) for x in expected
            ):
                raise ValueError(f"Expected [arguments, return value] pairs for {name}")
            expected = [tuple(test) for test in expected]
        suffix = quality["suffixes"].get("code" if group == "repair" else group, "")
        row = {
            "group": group,
            "id": name,
            "prompt": case["prompt"] + suffix,
            "expected": expected,
        }
        if group == "tools":
            if expected is not None and not (
                isinstance(expected, list)
                and len(expected) == 2
                and expected[0] in functions
                and isinstance(expected[1], dict)
            ):
                raise ValueError(f"Invalid expected tool call for {name}")
            row["tools"] = tools
        yield row


CASES = list(quality_cases(QUALITY))
