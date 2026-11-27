import unittest
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from fastapi.testclient import TestClient

import app as server
from zhihu_s3.corpus import CASES, PASSAGES
from zhihu_s3.pipeline import TRACE, naive_baseline, passage_ids, run_case
from zhihu_s3.rubric import (
    BUILD_CLOSE,
    BUILD_OPEN,
    FINAL,
    FINAL_DAY,
    PRELIMINARY,
    REGISTRATION_CLOSE,
    REQUIRED_SUBMISSIONS,
    TEAM_CLOSE,
    weight_sum,
)


class RubricTests(unittest.TestCase):
    def test_weights_sum_to_100(self):
        self.assertEqual(weight_sum(PRELIMINARY), 100)
        self.assertEqual(weight_sum(FINAL), 100)
        self.assertEqual(PRELIMINARY[0][1], 40)
        self.assertEqual(FINAL[0][1], 35)
        self.assertEqual(FINAL[-1][1], 7)

    def test_dates_match_official_page(self):
        self.assertEqual(REGISTRATION_CLOSE, "2026-12-04 23:59")
        self.assertEqual(TEAM_CLOSE, "2026-12-07 10:00")
        self.assertEqual(BUILD_OPEN, "2026-12-05 10:00")
        self.assertEqual(BUILD_CLOSE, "2026-12-07 10:00")
        self.assertEqual(FINAL_DAY, "2026-12-19")
        self.assertIn("可运行体验链接", REQUIRED_SUBMISSIONS)
        self.assertIn("产品说明计划书", REQUIRED_SUBMISSIONS)


class PipelineTests(unittest.TestCase):
    def test_three_cases_are_fully_cited_and_contested(self):
        known = passage_ids()
        self.assertEqual(len(CASES), 5)
        self.assertEqual(len(PASSAGES), 20)
        self.assertEqual({case["id"] for case in CASES}, {"tax", "rag", "rail", "housing", "school"})
        for case in CASES:
            first = run_case(case["id"])
            second = run_case(case["id"])
            self.assertEqual([step["stage"] for step in first["trace"]], list(TRACE))
            self.assertEqual(first["claims"], second["claims"])
            self.assertEqual(first["metrics"]["citationCoverage"], 1.0)
            self.assertEqual(first["metrics"]["unsupportedRate"], 0.0)
            self.assertEqual(first["metrics"]["conflictRecall"], 1.0)
            self.assertEqual(len(first["conflicts"]), 2)
            self.assertEqual(first["metrics"]["baselineConflictRecall"], 0.0)
            for claim in first["claims"]:
                self.assertEqual(claim["status"], "contested")
                self.assertGreaterEqual(len(claim["citations"]), 2)
                for cid in claim["citations"]:
                    self.assertIn(cid, known)
                self.assertIn(f"[{claim['citations'][0]}]", first["report"])
            self.assertNotIn("标准答案", first["report"])

    def test_naive_baseline_hides_conflicts(self):
        baseline = naive_baseline("rag")
        self.assertEqual(baseline["metrics"]["conflictRecall"], 0.0)
        self.assertTrue(all(claim["status"] == "supported" for claim in baseline["claims"]))

    def test_unknown_case(self):
        with self.assertRaises(KeyError):
            run_case("missing")


class ApiTests(unittest.TestCase):
    def test_demo_routes(self):
        client = TestClient(server.app)
        health = client.get("/api/health")
        self.assertEqual(health.status_code, 200)
        self.assertEqual(health.json()["preliminaryWeights"], 100)
        cases = client.get("/api/cases")
        self.assertEqual(cases.status_code, 200)
        self.assertEqual(len(cases.json()), 5)
        diagram = client.get("/docs/architecture.svg")
        self.assertEqual(diagram.status_code, 200)
        self.assertTrue(diagram.headers["content-type"].startswith("image/svg+xml"))
        self.assertIn("Verifier", diagram.text)
        page = client.get("/")
        self.assertIn("architecture.svg", page.text)
        self.assertIn('id="drawer"', page.text)
        run = client.post("/api/run", json={"caseId": "rail"})
        self.assertEqual(run.status_code, 200)
        body = run.json()
        self.assertEqual(body["source"], "offline-corpus")
        self.assertEqual(len(body["conflicts"]), 2)
        missing = client.post("/api/run", json={"caseId": "nope"})
        self.assertEqual(missing.status_code, 404)
        page = client.get("/")
        self.assertEqual(page.status_code, 200)
        self.assertIn("对照台", page.text)
        css = client.get("/static/styles.css")
        self.assertEqual(css.status_code, 200)
        script = client.get("/static/app.js")
        self.assertEqual(script.status_code, 200)


if __name__ == "__main__":
    unittest.main()
