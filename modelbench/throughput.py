"""Server-side decode and exact uncached prefill timings."""

import hashlib
import math
import time

PROMPTS = {
    "code": "Write a complete Python implementation of an LRU cache with get and put methods, capacity validation, type annotations, docstrings, and extensive unittest tests. Return only Python code. Continue until the implementation and tests are complete.",
    "prose": "Write a detailed technical explanation of database transaction isolation levels, including concrete examples of dirty reads, non-repeatable reads, phantom reads and write skew. Include tradeoffs and practical guidance.",
}


BLOCK = "def square(x):\n    return x * x\n\n"


def workloads(sizes):
    return {**PROMPTS, **{f"prefill-{n}": n for n in sizes}}


def timings(data):
    t = data.get("timings") or {}
    if t.get("cache_n") != 0:
        raise RuntimeError(
            "Throughput requires server timings and cache_n=0. Disable prefix reuse."
        )
    return t


class Throughput:
    def __init__(self, endpoint, model, api):
        self.endpoint = endpoint
        self.model = model
        self.api = api
        self.base = {"model": model, "temperature": 0, "seed": 1234, "cache_prompt": False}
        self.padding = None

    def chat(self, text, count):
        body = dict(
            self.base,
            messages=[{"role": "user", "content": text}],
            max_tokens=count,
            presence_penalty=0,
            reasoning_effort="none",
        )
        if self.api == "llama":
            body.update(ignore_eos=True, reasoning_effort="off")
        return self.endpoint.complete(body, timeout=3600)

    def warm(self, prefill):
        # Warm-up and calibration requests are excluded from wall time and scores.
        timings(self.chat("Write a Python function.", 1))
        if not prefill:
            return
        if self.api == "llama":
            data = self.endpoint.complete(
                {"model": self.model, "content": BLOCK}, route="/tokenize"
            )
            self.padding = data.get("tokens")
            if not self.padding:
                raise RuntimeError("No tokens from /tokenize. Try --api chat.")
        else:

            def count(text):
                return timings(self.chat(text, 1))["prompt_n"]

            first = count(BLOCK + " x")
            stride, rem = divmod(count(BLOCK * 11 + " x") - first, 10)
            if rem or stride <= 0 or count(BLOCK + " x" * 6) != first + 5:
                raise RuntimeError(
                    "Cannot calibrate this tokenizer. Try --api llama or --prefill 0."
                )
            self.padding = (first, stride)

    def measure(self, work):
        prefill = isinstance(work, int)
        if prefill and self.api == "llama":
            tokens = (self.padding * math.ceil(work / len(self.padding)))[:work]
            body = dict(self.base, prompt=tokens, n_predict=1, ignore_eos=True)
            start = time.monotonic()
            data = self.endpoint.complete(body, timeout=3600, route="/completion")
            text = data.get("content", "")
        else:
            if prefill:
                first, stride = self.padding
                if work < first:
                    raise ValueError(f"Use at least {first} prefill tokens")
                copies, extra = divmod(work - first, stride)
                prompt = BLOCK * (copies + 1) + " x" * (extra + 1)
            else:
                prompt = work
            start = time.monotonic()
            data = self.chat(prompt, 1 if prefill else 256)
            text = data["choices"][0]["message"].get("content") or ""
        seconds = time.monotonic() - start
        t = timings(data)
        if prefill:
            if t["prompt_n"] != work or t["predicted_n"] != 1:
                raise RuntimeError(
                    f"Expected {work} prompt tokens and one output. Check context and tokenizer."
                )
        elif t["predicted_n"] != 256 or not text.strip():
            raise RuntimeError("Expected a full 256-token reply with visible text")
        metric = "prompt" if prefill else "predicted"
        rate = t.get(metric + "_per_second")
        if rate is None and t.get(metric + "_ms"):
            rate = 1000 * t[metric + "_n"] / t[metric + "_ms"]
        if not rate or not math.isfinite(rate) or rate <= 0:
            raise RuntimeError("Missing or invalid server token rate")
        return {
            "seconds": round(seconds, 3),
            "tokens": t["predicted_n"],
            "input": t["prompt_n"],
            "tok_s": rate,
            "timings": t,
            "sha256": hashlib.sha256(text.encode()).hexdigest(),
        }
