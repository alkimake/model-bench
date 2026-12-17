"""Checks for editable fixture data and compatibility with the original suite."""

import tempfile
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch

from modelbench import fixtures, runner, throughput
from modelbench.cases import quality_cases


class FixtureTests(TestCase):
    def test_original_checkpoint_fingerprints(self):
        # Recorded from the Python definitions in the first release.
        previous = {
            "pi": "73e876eb62dc371505482c030e22b002a4712ebf909da11a2897b636ffa9b78c",
            "quality": "45648edae5037e67d34d4267d1bfe68e1b96357d9774a5f1f992bfc9fbc52d50",
            "throughput": "bc72fcc7d1ec258b8ea0b3bb065ab7df438b21cddeaead54d9bf97adf78540cd",
        }
        for suite, expected in previous.items():
            with self.subTest(suite=suite):
                pool = runner.workloads(suite, throughput.DEFAULT_PREFILL)
                self.assertEqual(runner.fixture_digest(suite, pool), expected)

    def test_shared_inputs_affect_only_relevant_runs(self):
        tool = {"ticket": runner.workloads("quality", [])["ticket"]}
        with patch.dict(fixtures.QUALITY, tool_instruction="Different instructions"):
            self.assertNotEqual(runner.fixture_digest("quality", tool), runner.digest(tool))
        decode = throughput.workloads([])
        prefill = throughput.workloads([64])
        with patch.object(throughput, "BLOCK", "Different padding"):
            self.assertNotEqual(
                runner.fixture_digest("throughput", prefill), runner.digest(prefill)
            )
            self.assertEqual(runner.fixture_digest("throughput", decode), runner.digest(decode))

    def test_invalid_yaml(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "fixtures.yaml"
            for text in ["pi: {task: a, task: b}", "pi: !!python/tuple [1,2]", "pi: [", "null: 1"]:
                with self.subTest(text=text), self.assertRaises(ValueError):
                    path.write_text(text)
                    fixtures.load(path)

    def test_edit_task(self):
        case = {"group": "reason", "prompt": "Add two and three.", "expected": "5"}
        cases = list(quality_cases({**fixtures.QUALITY, "cases": {"addition": case}}))
        self.assertEqual(cases[0]["id"], "addition")
        self.assertEqual(
            cases[0]["prompt"], case["prompt"] + fixtures.QUALITY["suffixes"]["reason"]
        )
        with self.assertRaisesRegex(ValueError, "Quote"):
            list(
                quality_cases({**fixtures.QUALITY, "cases": {"addition": {**case, "expected": 5}}})
            )

    def test_hidden_tests_cannot_overwrite_starter_files(self):
        task = fixtures.PI["tasks"]["paging"]
        modified = {**task, "hidden": {"feed.py": "pass"}}
        with self.assertRaisesRegex(ValueError, "overlap"):
            fixtures.pi_tasks({**fixtures.PI, "tasks": {"paging": modified}})
