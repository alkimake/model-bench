"""One Pi process per task. Only the relay talks to the configured endpoint."""

import difflib
import http.client
import http.server
import json
import socketserver
import subprocess
import tempfile
import threading
import time
from pathlib import Path

from .isolation import box, offline, put

LIMIT = 16
TOKENS = 8192
WALL = 420
TOOLS = ["read", "bash", "edit", "write"]


class Gateway(socketserver.UnixStreamServer):
    def __init__(self, path, endpoint, model, temperature, seed):
        super().__init__(str(path), Handler)
        self.endpoint = endpoint
        self.model = model
        self.temperature = temperature
        self.seed = seed
        self.calls = []
        self.remaining = TOKENS
        self.failure = None


class Handler(http.server.BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        s = self.server
        if self.path != "/v1/chat/completions":
            return self.send_error(404)
        n = int(self.headers.get("Content-Length", 0))
        if not 0 < n <= 4_000_000:
            return self.send_error(413)
        body = json.loads(self.rfile.read(n))
        names = sorted(t["function"]["name"] for t in body.get("tools", []))
        if body.get("model") != s.model or not body.get("stream") or names != sorted(TOOLS):
            return self.send_error(403, "unexpected model or tool set")
        if len(s.calls) >= LIMIT or s.remaining < 1:
            return self.send_error(400, "experiment budget exhausted")
        body.pop("max_completion_tokens", None)
        body.update(
            max_tokens=min(4096, s.remaining),
            temperature=s.temperature,
            seed=s.seed,
            reasoning_effort="low",
            stream_options={"include_usage": True},
        )
        row = {
            "tools": names,
            "effort": "low",
            "temperature": s.temperature,
            "seed": s.seed,
            "cap": body["max_tokens"],
            "prompt": 0,
            "output": 0,
            "done": False,
        }
        s.calls.append(row)
        start = time.monotonic()
        try:
            with s.endpoint.post(body) as response:
                row["status"] = response.status
                self.send_response(response.status)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Connection", "close")
                self.end_headers()
                for line in response:
                    if line.startswith(b"data:"):
                        data = line[5:].strip()
                        if data == b"[DONE]":
                            row["done"] = True
                        elif data:
                            chunk = json.loads(data)
                            if chunk.get("model") and chunk["model"] != s.model:
                                raise RuntimeError("Streaming response model mismatch")
                            if chunk.get("usage"):
                                row.update(
                                    prompt=chunk["usage"]["prompt_tokens"],
                                    output=chunk["usage"]["completion_tokens"],
                                )
                            if chunk.get("timings"):
                                row["timings"] = {
                                    k: chunk["timings"][k]
                                    for k in (
                                        "prompt_n",
                                        "prompt_ms",
                                        "predicted_n",
                                        "predicted_ms",
                                        "cache_n",
                                        "draft_n",
                                        "draft_n_accepted",
                                    )
                                    if k in chunk["timings"]
                                }
                    self.wfile.write(line)
        except (OSError, ValueError, KeyError, RuntimeError, http.client.HTTPException) as exc:
            s.failure = str(exc)[:240]
        finally:
            row["seconds"] = round(time.monotonic() - start, 3)
            s.remaining -= row["output"] or row["cap"]


def attempt(endpoint, model, files, prompt, temperature, seed, context):
    config = {
        "providers": {
            "bench": {
                "baseUrl": "http://127.0.0.1:8111/v1",
                "api": "openai-completions",
                "apiKey": "sandbox",
                "compat": {
                    "supportsStore": False,
                    "supportsDeveloperRole": False,
                    "supportsReasoningEffort": True,
                    "thinkingFormat": "openai",
                    "maxTokensField": "max_tokens",
                },
                "models": [
                    {
                        "id": model,
                        "name": "Benchmark",
                        "reasoning": True,
                        "input": ["text"],
                        "contextWindow": context,
                        "maxTokens": 4096,
                    }
                ],
            }
        }
    }
    with tempfile.TemporaryDirectory() as temp:
        root = Path(temp)
        work = root / "repo"
        put(work, files)
        sock = root / "gateway"
        with Gateway(sock, endpoint, model, temperature, seed) as server:
            worker = threading.Thread(
                target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True
            )
            worker.start()
            start = time.monotonic()
            shell = """
set -eu
test ! -e /run/docker.sock && test ! -e /home/test/.pi
test "$(wc -l < /proc/net/route)" = 1
mkdir -p "$PI_CODING_AGENT_DIR"
printf '%s' "$1" > "$PI_CODING_AGENT_DIR/models.json"
echo '{"retry":{"enabled":false},"compaction":{"enabled":false}}' > "$PI_CODING_AGENT_DIR/settings.json"
git init -qb main
git add .
git -c user.name=Fixture -c user.email=fixture@example.invalid commit -qm baseline
socat TCP-LISTEN:8111,bind=127.0.0.1,reuseaddr,fork UNIX-CONNECT:/gateway.sock </dev/null >/dev/null &
exec pi --mode json --provider bench --model "$2" --thinking low --no-session --no-extensions --no-mcp --no-skills --no-prompt-templates --no-themes --no-context-files --no-approve --tools read,edit,write,bash -p "$3"
"""
            argv = box(work, sock, go="go.mod" in files) + [
                "/bin/bash",
                "-c",
                shell,
                "pi-test",
                json.dumps(config),
                model,
                prompt,
            ]
            try:
                p = subprocess.run(argv, check=False, capture_output=True, timeout=WALL)
                code, out, err = p.returncode, p.stdout, p.stderr
            except subprocess.TimeoutExpired as exc:
                code, out, err = 124, exc.stdout or b"", exc.stderr or b""
            finally:
                elapsed = time.monotonic() - start
                server.shutdown()
                worker.join()
            if code != 124 and (server.failure or not server.calls):
                detail = server.failure or err.decode(errors="replace")[-350:] or "no requests"
                raise RuntimeError(f"Pi relay failed ({detail}). Check Pi and the server.")
            if code != 124 and any(
                not c["done"] or not c["output"] or c["output"] > c["cap"] for c in server.calls
            ):
                raise RuntimeError(
                    "Incomplete stream or invalid usage. Check stream_options.include_usage support."
                )
        events = []
        lines = out.split(b"\n")
        for index, line in enumerate(lines):
            if not line:
                continue
            try:
                obj = json.loads(line)
            except (ValueError, UnicodeError):
                if code == 124 and index == len(lines) - 1:
                    break
                raise
            if obj["type"] == "tool_execution_start":
                events.append({"tool": obj["toolName"], "args": obj.get("args")})
            elif obj["type"] == "tool_execution_end":
                events.append({"toolEnd": obj["toolName"], "failed": obj.get("isError", False)})
            elif obj["type"] == "message_end" and obj["message"]["role"] == "assistant":
                msg = obj["message"]
                events.append(
                    {
                        "stop": msg.get("stopReason"),
                        "error": msg.get("errorMessage"),
                        "text": "".join(
                            x.get("text", "") for x in msg["content"] if x["type"] == "text"
                        )[:1400],
                    }
                )
        # Read only regular files after the sandbox and all its subprocesses exit.
        final = {}
        for path in work.rglob("*"):
            rel = path.relative_to(work)
            if rel.parts[0] == ".git" or path.is_dir() and not path.is_symlink():
                continue
            if path.is_symlink() or not path.is_file() or path.stat().st_size > 128000:
                final[str(rel)] = "[non-source artifact]"
            else:
                final[str(rel)] = path.read_text(errors="replace")
        return {
            "model": model,
            "seconds": round(elapsed, 2),
            "exit": code,
            "stderr": err.decode(errors="replace")[-1400:],
            "calls": server.calls,
            "events": events,
        }, final


def grade(endpoint, model, t, temperature, seed, context):
    result, files = attempt(endpoint, model, t["files"], t["prompt"], temperature, seed, context)
    original = t["files"]
    changed = sorted(f for f in set(files) | set(original) if files.get(f) != original.get(f))
    scope = [p for p in changed if p not in t["allowed"]]
    candidate = dict(original)
    for fn in t["allowed"]:
        if fn in files:
            candidate[fn] = files[fn]
        else:
            candidate.pop(fn)
    code, logs = offline(candidate, t["check"])
    hidden, hlog = offline({**candidate, **t["hidden"]}, t["grade"])
    result.update(
        changed=changed,
        unauthorized=scope,
        public=code,
        public_log=logs,
        hidden=hidden,
        hidden_log=hlog,
        patch="".join(
            "".join(
                difflib.unified_diff(
                    original.get(f, "").splitlines(True),
                    files.get(f, "").splitlines(True),
                    fromfile="a/" + f,
                    tofile="b/" + f,
                )
            )
            for f in changed
        ),
    )
    calls = result["calls"]
    result["tokens"] = sum(c["output"] for c in calls)
    result["input"] = sum(c["prompt"] for c in calls)
    result["tools"] = sum("tool" in e for e in result["events"])
    result["tool_errors"] = sum(e.get("failed", False) for e in result["events"])
    stops = [e["stop"] for e in result["events"] if "stop" in e]
    if result["exit"] == 124:
        verdict = "timeout"
    elif not calls or any(
        c.get("status") != 200 or not c["done"] or not c["output"] for c in calls
    ):
        raise RuntimeError("Incomplete server response")
    elif result["exit"] or not stops or stops[-1] != "stop":
        verdict = (
            "limit"
            if len(calls) == LIMIT or result["tokens"] >= TOKENS or "length" in stops
            else "agent error"
        )
    elif scope:
        verdict = "scope"
    elif not changed:
        verdict = "no patch"
    elif code:
        verdict = "public tests"
    elif hidden:
        verdict = "hidden tests"
    else:
        verdict = "pass"
    result["verdict"] = verdict
    result["working"] = bool(changed and not scope and code == hidden == 0)
    timed = [
        c["timings"]
        for c in calls
        if c.get("timings", {}).get("predicted_ms") and c["timings"].get("predicted_n")
    ]
    if timed:
        result["decode_tps"] = (
            1000 * sum(t["predicted_n"] for t in timed) / sum(t["predicted_ms"] for t in timed)
        )
    return result


def validate(tasks):
    for key, t in tasks.items():
        for label, fix, hidden in [
            ("public", False, False),
            ("hidden", False, True),
            ("reference", True, True),
        ]:
            files = t["files"].copy()
            if fix:
                files.update(t["reference"])
            if hidden:
                files.update(t["hidden"])
            cmd = t["check"] + " && " + t["grade"] if fix else t["grade"] if hidden else t["check"]
            rc, log = offline(files, cmd)
            if rc != (0 if fix else 1):
                raise RuntimeError(f"{key} {label} failed fixture validation (exit {rc})\n{log}")
        print(f"{key}: starter failed both checks, reference passed", flush=True)


def versions(go):
    cmd = 'set -e; test ! -e /gateway.sock; test ! -e /home/test/.pi; test "$(wc -l < /proc/net/route)" = 1; command -v socat; pi --version; git --version; node --version; python3 -V'
    if go:
        cmd += "; go version; command -v gcc"
    rc, info = offline({"go.mod": ""} if go else {}, cmd)
    if rc:
        raise RuntimeError(
            "Check Pi, socat, Git, Node, Python and the Go toolchain inside Bubblewrap. " + info
        )
    return info.splitlines()
