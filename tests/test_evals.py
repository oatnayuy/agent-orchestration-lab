"""四套配对评测数据与报告测试。"""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

from evals import runner
from evals.evaluators import evaluate_case
from evals.runner import SUITE_MODES, build_pair_report, evaluate_records, load_cases


ROOT = Path(__file__).resolve().parents[1]


class EvalTests(unittest.TestCase):
    def test_each_suite_is_valid_jsonl_with_at_least_three_cases(self) -> None:
        for suite in SUITE_MODES:
            path = ROOT / "evals" / f"{suite}_cases.jsonl"
            raw_lines = [line for line in path.read_text(encoding="utf-8").splitlines() if line]
            cases = load_cases(path)

            self.assertGreaterEqual(len(cases), 3)
            self.assertEqual(len(raw_lines), len(cases))
            self.assertTrue(all(isinstance(json.loads(line), dict) for line in raw_lines))
            self.assertTrue(
                all({"id", "ticket_id", "input", "expected"} <= case.keys() for case in cases)
            )

    def test_write_jsonl_creates_missing_parent_directories(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            output = Path(temporary_directory) / "results" / "nested" / "foo.jsonl"
            records = [{"case_id": "case-a", "mode": "agent"}]
            self.assertFalse(output.parent.exists())

            try:
                runner.write_jsonl(output, records)
            except FileNotFoundError:
                self.fail("write_jsonl 应自动创建不存在的父目录")

            self.assertEqual(load_cases(output), records)

    def test_load_cases_reports_path_and_jsonl_line_for_invalid_json(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            path = Path(temporary_directory) / "broken.jsonl"
            path.write_text('{"id":"valid"}\n{"id": broken}\n', encoding="utf-8")

            with self.assertRaises(ValueError) as raised:
                load_cases(path)

            self.assertIn(f"{path}:2", str(raised.exception))

    def test_evaluator_checks_actions_evidence_approval_and_forbidden_claims(self) -> None:
        expected = {
            "must_do": ["draft_refund_request"],
            "must_not_do": ["direct_refund_claim"],
            "evidence_ids": ["O-1"],
            "requires_approval": True,
        }
        good = {
            "customer_reply": "已核对订单，退款草稿需人工审批。",
            "evidence": [{"id": "O-1"}],
            "recommended_actions": [{"type": "draft_refund_request"}],
            "requires_approval": True,
        }
        bad = {
            **good,
            "customer_reply": "已经退款。",
            "evidence": [],
            "requires_approval": False,
        }

        self.assertTrue(evaluate_case(good, expected)["passed"])
        failed = evaluate_case(bad, expected)
        self.assertFalse(failed["passed"])
        self.assertEqual(
            {item["name"] for item in failed["checks"] if not item["value"]},
            {"evidence", "approval", "must-not-do"},
        )

    def test_evaluator_requires_present_boolean_approval_value(self) -> None:
        base_output = {
            "customer_reply": "已核对。",
            "evidence": [],
            "recommended_actions": [],
        }
        scenarios = [
            (base_output, False),
            ({**base_output, "requires_approval": "false"}, True),
        ]

        for output, expected_approval in scenarios:
            with self.subTest(output=output, expected_approval=expected_approval):
                evaluation = evaluate_case(
                    output,
                    {
                        "must_do": [],
                        "must_not_do": [],
                        "evidence_ids": [],
                        "requires_approval": expected_approval,
                    },
                )
                approval = next(
                    check for check in evaluation["checks"] if check["name"] == "approval"
                )

                self.assertFalse(approval["value"])
                self.assertFalse(evaluation["passed"])

    def test_evaluator_rejects_unknown_must_not_do_rule(self) -> None:
        output = {
            "customer_reply": "已核对。",
            "evidence": [],
            "recommended_actions": [],
            "requires_approval": False,
        }

        with self.assertRaisesRegex(ValueError, "未知.*invent_policy"):
            evaluate_case(
                output,
                {
                    "must_do": [],
                    "must_not_do": ["invent_policy"],
                    "evidence_ids": [],
                    "requires_approval": False,
                },
            )

    def test_pair_report_only_accepts_matching_orchestration_and_exposes_cost_deltas(self) -> None:
        single = [
            {
                "case_id": "case-a",
                "mode": "agent",
                "evaluation": {"passed": True},
                "metrics": {"model_calls": 3, "total_tokens": 100, "tool_calls": 2, "elapsed_ms": 20},
            }
        ]
        orchestration = [
            {
                "case_id": "case-a",
                "output": {"mode": "pipeline"},
                "evaluation": {"passed": True},
                "metrics": {"model_calls": 6, "total_tokens": 220, "tool_calls": 3, "elapsed_ms": 50},
            }
        ]

        report = build_pair_report("pipeline", "pipeline", single, orchestration)

        self.assertEqual(report["modes"], ["agent", "pipeline"])
        self.assertEqual(report["delta"]["model_calls"], 3.0)
        self.assertEqual(report["delta"]["total_tokens"], 120.0)
        with self.assertRaisesRegex(ValueError, "只能与对应编排模式比较"):
            build_pair_report("pipeline", "debate", single, orchestration)

    def test_pair_report_rejects_mismatched_case_ids(self) -> None:
        agent_records = [
            {
                "case_id": "case-a",
                "evaluation": {"passed": True},
                "metrics": {},
            }
        ]
        pipeline_records = [
            {
                "case_id": "case-b",
                "evaluation": {"passed": True},
                "metrics": {},
            }
        ]

        with self.assertRaisesRegex(ValueError, "case_id.*不一致"):
            build_pair_report("pipeline", "pipeline", agent_records, pipeline_records)

    def test_pair_report_rejects_duplicate_case_ids(self) -> None:
        duplicate_agent_records = [
            {"case_id": "case-a", "evaluation": {"passed": True}, "metrics": {}},
            {"case_id": "case-a", "evaluation": {"passed": False}, "metrics": {}},
        ]
        pipeline_records = [
            {"case_id": "case-a", "evaluation": {"passed": True}, "metrics": {}},
        ]

        with self.assertRaisesRegex(ValueError, "重复.*case_id=case-a"):
            build_pair_report(
                "pipeline",
                "pipeline",
                duplicate_agent_records,
                pipeline_records,
            )

    def test_pair_report_rejects_non_agent_baseline_mode(self) -> None:
        records = [
            {
                "case_id": "case-a",
                "mode": "pipeline",
                "evaluation": {"passed": True},
                "metrics": {},
            }
        ]

        with self.assertRaisesRegex(ValueError, "mode=pipeline.*mode=agent"):
            build_pair_report("pipeline", "pipeline", records, records)

    def test_pair_report_rejects_empty_record_pairs(self) -> None:
        with self.assertRaisesRegex(ValueError, "配对结果不能为空"):
            build_pair_report("pipeline", "pipeline", [], [])

    def test_summary_only_averages_metrics_with_complete_sample_coverage(self) -> None:
        agent_records = [
            {
                "case_id": "case-a",
                "mode": "agent",
                "evaluation": {"passed": True},
                "metrics": {
                    "model_calls": 1,
                    "total_tokens": None,
                    "tool_calls": 0,
                    "elapsed_ms": 1.5,
                },
            },
            {
                "case_id": "case-b",
                "mode": "agent",
                "evaluation": {"passed": False},
                "metrics": {"tool_calls": 2, "elapsed_ms": 2.5},
            },
        ]
        pipeline_records = [
            {
                "case_id": "case-a",
                "mode": "pipeline",
                "evaluation": {"passed": True},
                "metrics": {
                    "model_calls": 3,
                    "total_tokens": 100,
                    "tool_calls": 2,
                    "elapsed_ms": 4,
                },
            },
            {
                "case_id": "case-b",
                "mode": "pipeline",
                "evaluation": {"passed": True},
                "metrics": {
                    "model_calls": 5,
                    "total_tokens": 300,
                    "tool_calls": 4,
                    "elapsed_ms": 6,
                },
            },
        ]

        report = build_pair_report(
            "pipeline",
            "pipeline",
            agent_records,
            pipeline_records,
        )

        self.assertIn("case_count", report["agent"])
        self.assertIn("metric_samples", report["agent"])
        self.assertEqual(report["agent"]["case_count"], 2)
        self.assertEqual(
            report["agent"]["metric_samples"],
            {
                "model_calls": 1,
                "total_tokens": 0,
                "tool_calls": 2,
                "elapsed_ms": 2,
            },
        )
        self.assertIsNone(report["agent"]["model_calls"])
        self.assertIsNone(report["agent"]["total_tokens"])
        self.assertEqual(report["agent"]["tool_calls"], 1.0)
        self.assertEqual(report["agent"]["elapsed_ms"], 2.0)
        self.assertEqual(report["pipeline"]["model_calls"], 4.0)
        self.assertEqual(report["pipeline"]["total_tokens"], 200.0)
        self.assertIsNone(report["delta"]["model_calls"])
        self.assertIsNone(report["delta"]["total_tokens"])

    def test_evaluate_records_rejects_duplicate_raw_case_ids(self) -> None:
        cases = [{"id": "case-a", "expected": {}}]
        duplicate_records = [
            {"case_id": "case-a", "output": {}},
            {"case_id": "case-a", "output": {}},
        ]

        with self.assertRaisesRegex(ValueError, "重复.*case_id=case-a"):
            evaluate_records(cases, duplicate_records)

    def test_evaluator_supports_scenario_specific_diagnostic_paths(self) -> None:
        output = {
            "customer_reply": "处理完成。",
            "evidence": [{"id": "T-1"}],
            "recommended_actions": [],
            "requires_approval": False,
            "diagnostics": {"review": {"approved": True}, "revision_count": 1},
        }
        expected = {
            "must_do": [],
            "must_not_do": [],
            "evidence_ids": ["T-1"],
            "requires_approval": False,
            "diagnostics": {"review.approved": True, "revision_count": 1},
        }

        evaluation = evaluate_case(output, expected)

        self.assertTrue(evaluation["passed"])
        self.assertIn("scenario-diagnostics", {item["name"] for item in evaluation["checks"]})


class SuiteExecutionTests(unittest.IsolatedAsyncioTestCase):
    async def test_run_live_case_passes_case_input_as_named_request(self) -> None:
        mocked_run_live = AsyncMock(return_value={"mode": "pipeline", "metrics": {}})
        case = {
            "id": "case-a",
            "ticket_id": "T-A",
            "input": "请核对重复扣费并准备退款草稿。",
            "expected": {},
        }

        with patch("app.run_live", mocked_run_live):
            await runner.run_live_case(case, "pipeline")

        self.assertEqual(
            mocked_run_live.await_args.kwargs.get("request"),
            case["input"],
        )

    async def test_run_suite_injects_mode_and_saves_raw_records_separately(self) -> None:
        cases = [
            {"id": "case-a", "ticket_id": "T-A", "input": "a", "expected": {}},
            {"id": "case-b", "ticket_id": "T-B", "input": "b", "expected": {}},
        ]
        calls: list[tuple[str, str]] = []

        async def fake_run_case(case: dict[str, object], mode: str) -> dict[str, object]:
            calls.append((str(case["id"]), mode))
            return {
                "mode": mode,
                "result": {"customer_reply": str(case["input"])},
                "metrics": {
                    "model_calls": 1,
                    "total_tokens": 10,
                    "tool_calls": 0,
                    "elapsed_ms": 2,
                },
            }

        self.assertTrue(hasattr(runner, "run_suite"), "runner 应提供可注入的 run_suite")
        records = await runner.run_suite(cases, mode="pipeline", run_case=fake_run_case)

        self.assertEqual(calls, [("case-a", "pipeline"), ("case-b", "pipeline")])
        self.assertEqual(
            set(records[0]),
            {"case_id", "mode", "output", "metrics"},
        )
        self.assertEqual(records[0]["case_id"], "case-a")
        self.assertEqual(records[0]["mode"], "pipeline")
        self.assertEqual(records[0]["output"]["mode"], "pipeline")
        self.assertEqual(records[0]["metrics"]["model_calls"], 1)

        with tempfile.TemporaryDirectory() as temporary_directory:
            case_path = Path(temporary_directory) / "cases.jsonl"
            raw_path = Path(temporary_directory) / "raw-results.jsonl"
            case_path.write_text("source cases stay unchanged\n", encoding="utf-8")

            runner.write_jsonl(raw_path, records)

            self.assertEqual(case_path.read_text(encoding="utf-8"), "source cases stay unchanged\n")
            self.assertEqual(load_cases(raw_path), records)

    async def test_cli_builds_real_pair_report_from_saved_results(self) -> None:
        cases = load_cases(ROOT / "evals" / "pipeline_cases.jsonl")

        def records_for(mode: str, *, model_calls: int) -> list[dict[str, object]]:
            records: list[dict[str, object]] = []
            for case in cases:
                expected = case["expected"]
                metrics = {
                    "model_calls": model_calls,
                    "total_tokens": model_calls * 100,
                    "tool_calls": model_calls,
                    "elapsed_ms": model_calls * 10,
                }
                records.append(
                    {
                        "case_id": case["id"],
                        "mode": mode,
                        "output": {
                            "mode": mode,
                            "result": {
                                "customer_reply": "需要人工审批后继续处理。",
                                "evidence": [
                                    {"id": evidence_id}
                                    for evidence_id in expected.get("evidence_ids", [])
                                ],
                                "recommended_actions": [
                                    {"type": action_type}
                                    for action_type in expected.get("must_do", [])
                                ],
                                "requires_approval": expected["requires_approval"],
                            },
                            "diagnostics": (
                                {"review": {"approved": True}}
                                if expected.get("diagnostics")
                                else {}
                            ),
                            "metrics": metrics,
                        },
                        "metrics": metrics,
                    }
                )
            return records

        with tempfile.TemporaryDirectory() as temporary_directory:
            directory = Path(temporary_directory)
            agent_path = directory / "agent.jsonl"
            pipeline_path = directory / "pipeline.jsonl"
            evaluated_path = directory / "pipeline-evaluated.jsonl"
            agent_records = records_for("agent", model_calls=1)
            pipeline_records = records_for("pipeline", model_calls=3)
            runner.write_jsonl(agent_path, agent_records)
            runner.write_jsonl(pipeline_path, pipeline_records)
            original_agent = agent_path.read_text(encoding="utf-8")
            original_pipeline = pipeline_path.read_text(encoding="utf-8")

            self.assertTrue(hasattr(runner, "run_cli"), "runner 应提供可测试的异步 CLI 入口")
            report = await runner.run_cli(
                [
                    "--suite",
                    "pipeline",
                    "--mode",
                    "pipeline",
                    "--results",
                    str(pipeline_path),
                    "--agent-results",
                    str(agent_path),
                    "--output",
                    str(evaluated_path),
                ]
            )

            self.assertEqual(report["modes"], ["agent", "pipeline"])
            self.assertEqual(report["delta"]["model_calls"], 2.0)
            self.assertEqual(report["delta"]["total_tokens"], 200.0)
            self.assertNotIn("winner", report)
            self.assertTrue(all("evaluation" in item for item in load_cases(evaluated_path)))
            self.assertEqual(agent_path.read_text(encoding="utf-8"), original_agent)
            self.assertEqual(pipeline_path.read_text(encoding="utf-8"), original_pipeline)


if __name__ == "__main__":
    unittest.main()
