"""Local protocol tests. No model or external API needed."""

import http.server
import io
import json
import os
import re
import tempfile
import threading
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from modelbench.cli import main
from modelbench.fixtures import TASKS
from modelbench.runner import serial
from modelbench.throughput import BLOCK


class FakeServer(http.server.BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.server.history.append((self.path, body, self.headers.get("Authorization")))
        self.send_response(200)
        stream = body.get("stream")
        self.send_header("Content-Type", "text/event-stream" if stream else "application/json")
        self.end_headers()
        model = body["model"]
        if stream:
            return self.stream_reply(body)
        if self.path == "/tokenize":
            response = {"tokens": [10, 11, 12]}
        else:
            text = body.get("messages", [{"content": ""}])[-1]["content"]
            size = (
                len(body["prompt"])
                if self.path == "/completion"
                else 6 + 3 * text.count(BLOCK) + text.count(" x") - 2 * text.count(BLOCK)
            )
            count = body.get("max_tokens", 1)
            answer = "43" if model == "org/a" else '</script><script>throw "unsafe"</script>'
            if "statistics.median" in text or "solve(xs)" in text:
                answer = (
                    "import statistics\ndef solve(xs):return statistics.median(xs) if xs else None"
                )
            response = {
                "model": model,
                "content": "a",
                "choices": [{"message": {"content": answer}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": size, "completion_tokens": count},
                "timings": {
                    "prompt_n": size,
                    "predicted_n": count,
                    "prompt_ms": size,
                    "predicted_ms": 20 * count,
                    "cache_n": self.server.cached,
                },
            }
        self.wfile.write(json.dumps(response).encode())

    def stream_reply(self, body):
        def emit(choice=None):
            msg = {
                "id": "chatcmpl-fake",
                "object": "chat.completion.chunk",
                "created": 1,
                "model": body["model"],
                "choices": [],
            }
            if choice:
                msg["choices"] = [dict(index=0, **choice)]
            else:
                msg["usage"] = {"prompt_tokens": 63, "completion_tokens": 10, "total_tokens": 73}
            self.wfile.write(b"data: " + json.dumps(msg).encode() + b"\n\n")

        last = body["messages"][-1]
        if last["role"] == "tool":
            marker = re.search(r"[0-9a-f]{12}", str(last["content"]))
            delta = {"content": marker[0] if marker else "Done."}
            reason = "stop"
        else:
            if "sample.txt" in str(last):
                name = "read"
                args = {"path": "sample.txt"}
            else:
                name = "write"
                args = {"path": "feed.py", "content": TASKS["paging"]["reference"]["feed.py"]}
            call = {
                "index": 0,
                "id": "call_test",
                "type": "function",
                "function": {"name": name, "arguments": json.dumps(args)},
            }
            delta = {"tool_calls": [call]}
            reason = "tool_calls"
        emit({"delta": dict(role="assistant", **delta), "finish_reason": None})
        emit({"delta": {}, "finish_reason": reason})
        emit()
        self.wfile.write(b"data: [DONE]\n\n")


class CliTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name)
        server = http.server.HTTPServer(("127.0.0.1", 0), FakeServer)
        self.addCleanup(server.server_close)
        self.server = server
        server.history = []
        server.cached = 0
        worker = threading.Thread(target=server.serve_forever, args=(0.02,), daemon=True)
        worker.start()
        self.addCleanup(worker.join)
        self.addCleanup(server.shutdown)
        env = patch.dict(
            os.environ,
            MODELBENCH_BASE_URL=f"http://127.0.0.1:{server.server_port}/v1",
            MODELBENCH_API_KEY="test-credential",
        )
        env.start()
        self.addCleanup(env.stop)

    def cli(self, *args, expected=0):
        output = io.StringIO()
        with redirect_stderr(output), redirect_stdout(output):
            code = main([*args, "-o", str(self.path)])
        self.assertEqual(code, expected, output.getvalue())
        return output.getvalue()

    def report(self):
        return json.loads((self.path / "results.json").read_text())

    def test_quality_resume_and_export(self):
        args = ["run", "quality", "-m", "org/a", "-m", "org/b", "--task", "mod", "--task", "clock"]
        self.cli(*args, "-f", "json")
        self.assertFalse((self.path / "results.html").exists())
        self.cli(*args)
        self.assertEqual(len(self.server.history), 4)
        self.assertTrue(all(h == "Bearer test-credential" for _, _, h in self.server.history))
        self.assertEqual(sum(r["passed"] for r in self.report()["scores"]), 1)
        self.assertIn(
            "Changed quality setup",
            self.cli("run", "quality", "-m", "org/a", "--task", "mod", expected=1),
        )
        self.cli("export", "-f", "html", "-f", "csv")
        self.assertEqual(len(self.server.history), 4)
        html = (self.path / "results.html").read_text()
        self.assertNotIn("</script><script>throw", html)
        self.assertNotIn("test-credential", html)
        self.assertEqual(len((self.path / "attempts.csv").read_text().splitlines()), 5)

    def test_throughput(self):
        for api in ("llama", "chat"):
            self.cli("run", "throughput", "-m", api, "--api", api, "-r", "2", "--prefill", "64,128")
        report = self.report()
        self.assertEqual(len(report["attempts"]), 16)
        for item in report["throughput"]:
            self.assertEqual(
                item["median_tok_s"], 1000 if item["task"].startswith("prefill") else 50
            )
            self.assertEqual(item["completed"], 2)
        self.assertIn("/completion", [p for p, _, _ in self.server.history])

    def test_lock_and_cached_rejection(self):
        with serial(self.path):
            self.assertIn(
                "Another run", self.cli("run", "quality", "-m", "m", "--task", "mod", expected=1)
            )
        self.server.cached = 8
        self.assertIn("cache_n", self.cli("run", "throughput", "-m", "m", expected=1))
        self.assertFalse((self.path / "results.json").exists())

    @unittest.skipUnless(os.getenv("TEST_SANDBOX"), "needs Bubblewrap and Pi")
    def test_real_pi_and_grader(self):
        self.cli("run", "pi", "-m", "org/a", "--task", "paging", "-r", "2")
        rows = self.report()["attempts"]
        self.assertEqual([r["seed"] for r in rows], [1009, 2027])
        self.assertTrue(
            all(r["working"] and r["verdict"] == "pass" and r["tokens"] == 20 for r in rows), rows
        )
        self.assertEqual(self.report()["scores"][0]["always_passed"], 1)
        for _, req, _ in self.server.history:
            if req.get("stream"):
                self.assertEqual(req["reasoning_effort"], "low")
                self.assertEqual(req["temperature"], 0.2)
        self.cli("run", "quality", "-m", "org/a", "--task", "median")
        self.assertTrue(all(r["verdict"] == "pass" for r in self.report()["attempts"]))

    def test_partial_export_and_bad_checkpoint(self):
        self.cli("run", "quality", "-m", "m", "--task", "clock", "--task", "mod")
        record = next(self.path.glob("raw/quality/*/001-clock.json"))
        moved = record.rename(record.with_suffix(".unfinished"))
        self.cli("export")
        score = self.report()["scores"][0]
        self.assertEqual((score["completed"], score["planned"]), (1, 2))
        wrong = json.loads(moved.read_text())
        wrong["seed"] = 0
        record.write_text(json.dumps(wrong))
        self.assertIn("Invalid checkpoint", self.cli("export", expected=1))

    def test_defaults(self):
        from modelbench.cli import parser
        from modelbench.runner import plan

        args = parser().parse_args(["run", "all", "-m", "m"])
        pi, tasks = plan(args, "pi")
        self.assertEqual(len(tasks), 8)
        self.assertEqual(pi["seeds"], [1009, 2027, 3037, 4051, 5059])
        self.assertEqual(len(plan(args, "quality")[1]), 100)
        self.assertEqual(
            list(plan(args, "throughput")[1]), ["code", "prose", "prefill-40960", "prefill-131072"]
        )
