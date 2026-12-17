"""Independent sanity checks on the answer keys. No generated code is run here."""

from itertools import combinations, permutations, product
from math import factorial, prod
from unittest import TestCase, main

from modelbench.cases import CASES
from modelbench.quality import contains_value, grade, request

MODELS = ["a", "b"]


class ScreenChecks(TestCase):
    def test_equal_budgets_and_prompts(self):
        for case in CASES:
            bodies = [request(model, case) for model in MODELS]
            for model, body in zip(MODELS, bodies):
                self.assertEqual(body.pop("model"), model)
            self.assertTrue(all(b == bodies[0] for b in bodies))
            self.assertNotIn("expected", bodies[0])

    def test_numbers(self):
        def avoids_centre(steps):
            return sum(i < 4 for i in steps) != 2

        answers = {
            "clock": sum(m % 14 == m % 21 == 0 for m in range(1, 296)),
            "arrange": sum("AA" not in "".join(t) for t in set(permutations("BANANA"))),
            "mod": 7**123 % 100,
            "overlap": (80 - 11) * 2 - 45 - 38,
            "digits": "".join(map(str, range(1, 126))).count("2"),
            "workers": 2 + (18 - 6) * 6 * 4 // (18 * 2),
            "routes": sum(avoids_centre(s) for s in combinations(range(9), 5)),
            "binary-count": sum(
                "11" not in "".join(b) and b.count("1") == 3 for b in product("01", repeat=9)
            ),
            "zeros": len(str(factorial(125))) - len(str(factorial(125)).rstrip("0")),
            "queue": 17 + (5 - 8) * 4,
            "logic": min(sum(t) for t in combinations(range(1, 85), 3) if prod(t) == 84),
            "cube": sum(sum(c in (0, 4) for c in t) == 2 for t in product(range(5), repeat=3)),
            "salary": 1200 * 100 * 100 // (80 * 125),
            "transfer": next(2 * b for b in range(1, 100) if b + 14 == 2 * b - 14 + 4),
            "crossing": (180 + 270) * 36 // 72,
        }
        self.assertEqual(
            {k: str(v) for k, v in answers.items()},
            {c["id"]: c["expected"] for c in CASES if c["group"] == "reason"},
        )

    def test_secondary_diagnostic(self):
        n = {"group": "reason", "expected": "31"}
        self.assertTrue(contains_value(n, "**31**"))
        self.assertFalse(contains_value(n, "31 plus 2 gives 33"))
        self.assertFalse(contains_value(n, "31\n32"))
        q = {"group": "lookup", "expected": [1234, 4321]}
        self.assertTrue(contains_value(q, '[{"key":1234},{"key":4321}]'))
        self.assertFalse(contains_value(q, '[{"key":4321},{"key":1234}]'))

    def test_negative_examples(self):
        for case in CASES:
            short = {"choices": [{"message": {"content": "42"}, "finish_reason": "length"}]}
            self.assertEqual(grade(case, short), "length limit")
        case = next(c for c in CASES if c["id"] == "negate")
        wrong = {"choices": [{"message": {"content": '{"a":0,"b":0,"c":1,"d":"false"}'}}]}
        self.assertNotEqual(grade(case, wrong), "pass")


if __name__ == "__main__":
    main()
