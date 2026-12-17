"""Score single replies. Generated source runs only in a disposable offline namespace."""

import ast
import json
import re
import subprocess
import tempfile
import time
from pathlib import Path

from .isolation import box

SANDBOX = """
import json,sys,resource,contextlib,os
resource.setrlimit(resource.RLIMIT_CPU,(2,2))
resource.setrlimit(resource.RLIMIT_NOFILE,(32,32))
resource.setrlimit(resource.RLIMIT_AS,(192<<20,192<<20))
resource.setrlimit(resource.RLIMIT_FSIZE,(1<<20,1<<20))
resource.setrlimit(resource.RLIMIT_NPROC,(16,16))
source,tests=json.load(sys.stdin)
ns={'__name__':'solution'}
with open(os.devnull,'w') as sink,contextlib.redirect_stdout(sink):
    exec(compile(source,'solution','exec'),ns)
    result=[ns['solve'](*args) for args in tests]
print(json.dumps(result,allow_nan=False))
"""


def evaluate(source, inputs):
    with tempfile.TemporaryDirectory() as temp, tempfile.TemporaryFile() as output:
        cmd = box(Path(temp)) + ["python3", "-I", "-B", "-S", "-c", SANDBOX]
        try:
            p = subprocess.run(
                cmd,
                check=False,
                input=json.dumps([source, inputs]).encode(),
                stdout=output,
                stderr=subprocess.PIPE,
                timeout=10,
            )
        except subprocess.TimeoutExpired:
            return None, "time limit"
        if p.returncode and p.stderr.startswith(b"bwrap:"):
            raise RuntimeError(p.stderr.decode(errors="replace")[:300])
        if p.returncode:
            return None, "runtime error"
        output.seek(0)
        try:
            return json.load(output), None
        except ValueError:
            return None, "invalid result"


def equal(a, b):
    if isinstance(b, dict):
        return isinstance(a, dict) and a.keys() == b.keys() and all(equal(a[k], b[k]) for k in b)
    if isinstance(b, list):
        return isinstance(a, list) and len(a) == len(b) and all(equal(x, y) for x, y in zip(a, b))
    if type(b) in (float, int):
        return type(a) in (float, int) and a == b
    return type(a) == type(b) and a == b


def grade(case, response):
    choice = response["choices"][0]
    msg = choice["message"]
    content = (msg.get("content") or "").strip()
    expected = case["expected"]
    group = case["group"]
    if choice.get("finish_reason") == "length":
        return "length limit"
    calls = msg.get("tool_calls") or []
    if group == "tools":
        if expected is None:
            return (
                "pass"
                if not calls and content and "<tool_call>" not in content
                else "expected no call"
            )
        if len(calls) != 1:
            return "wrong call count"
        f = calls[0]["function"]
        if f["name"] != expected[0]:
            return "wrong function"
        try:
            args = json.loads(f["arguments"]) if isinstance(f["arguments"], str) else f["arguments"]
        except ValueError:
            return "invalid arguments"
        return "pass" if equal(args, expected[1]) else "wrong arguments"
    if group in ("code", "repair"):
        fence = re.search(r"```(?:python3?|py)?\s*\n(.*?)```", content, re.DOTALL | re.IGNORECASE)
        source = fence.group(1) if fence else content
        try:
            tree = ast.parse(source)
        except (SyntaxError, ValueError):
            return "syntax error"
        if case["id"] == "signed" and any(
            isinstance(n, ast.Name) and n.id in ("eval", "exec") for n in ast.walk(tree)
        ):
            return "disallowed eval/exec"
        got, error = evaluate(source, [t[0] for t in expected])
        if error:
            return error
        return "pass" if equal(got, [t[1] for t in expected]) else "failed hidden tests"
    if group in ("lookup", "format"):
        try:
            val = json.loads(content)
        except ValueError:
            return "invalid JSON"
        return "pass" if equal(val, expected) else "wrong JSON value"
    return "pass" if content == expected else "wrong answer"


def contains_value(case, text):
    """Secondary diagnostic. Never changes the exact output verdict."""
    expected = case["expected"]
    text = text.strip()
    if case["group"] == "reason":
        # Only an unambiguous integer on a boundary line. No interior number search.
        lines = text.splitlines()
        numbers = []
        for line in lines[:1] + lines[-1:]:
            match = re.fullmatch(
                r"(?:final answer: *|answer: *)?(-?\d+)\.?",
                line.replace("**", "").strip(),
                re.IGNORECASE,
            )
            if match:
                numbers.append(match[1])
        return set(numbers) == {expected}
    if case["group"] != "lookup":
        return False
    try:
        obj = json.loads(text)
    except ValueError:
        return False
    if expected is None:
        return obj is None or (isinstance(obj, dict) and list(obj.values()) == [None])
    if not isinstance(obj, list) or len(obj) != len(expected):
        return False
    return all(
        equal(want, got) or (isinstance(got, dict) and any(equal(want, v) for v in got.values()))
        for want, got in zip(expected, obj)
    )


def request(model, case):
    body = {
        "model": model,
        "temperature": 0,
        "seed": 1234,
        "presence_penalty": 0,
        "reasoning_effort": "none",
        "max_tokens": 1024,
        "messages": [{"role": "user", "content": case["prompt"]}],
    }
    if "tools" in case:
        body.update(tools=case["tools"], tool_choice="auto")
        body["messages"].insert(
            0,
            {
                "role": "system",
                "content": "Use one appropriate function call if needed and all required arguments are known. Never invent missing information. Otherwise respond in text.",
            },
        )
    return body


def measure(endpoint, model, case):
    start = time.monotonic()
    response = endpoint.complete(request(model, case))
    seconds = time.monotonic() - start
    msg = response["choices"][0]["message"]
    usage = response.get("usage") or {}
    return {
        "verdict": grade(case, response),
        "seconds": round(seconds, 3),
        "tokens": usage.get("completion_tokens"),
        "input": usage.get("prompt_tokens"),
        "answer": msg.get("content") or "",
        "tool_calls": msg.get("tool_calls") or [],
        "contains_value": contains_value(case, msg.get("content") or "")
        if case["group"] in ("reason", "lookup")
        else None,
    }


def checks():
    from .cases import CASES

    if not __debug__:
        raise RuntimeError("Run fixture checks without Python optimization.")

    def reply(s, calls=None):
        return {"choices": [{"message": {"content": s, "tool_calls": calls}}]}

    assert equal(2, 2.0) and not equal(True, 1) and not equal([False], [0])
    assert grade(CASES[0], reply("def solve(grid): return 0")) == "failed hidden tests"
    c = next(c for c in CASES if c["id"] == "median")
    assert (
        grade(
            c,
            reply("import statistics\ndef solve(xs):return statistics.median(xs) if xs else None"),
        )
        == "pass"
    )
    assert grade(c, reply("def solve(xs):return 1/0")) == "runtime error"
    for c in CASES[40:]:
        exp = c["expected"]
        if c["group"] == "tools" and exp:
            result = reply("", [{"function": {"name": exp[0], "arguments": json.dumps(exp[1])}}])
        elif c["group"] in ("format", "lookup"):
            result = reply(json.dumps(exp))
        else:
            result = reply(exp or "Please clarify.")
        assert grade(c, result) == "pass", c["id"]
        assert grade(c, reply("")) != "pass", c["id"]
    print("Grader fixtures passed")


def probe():
    if evaluate("def solve():return 42", [[]]) != ([42], None):
        raise RuntimeError("Python sandbox failed its reference check")
