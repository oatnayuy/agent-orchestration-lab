"""四类场景的单 Agent 与对应编排配对评测。"""
from __future__ import annotations

import argparse
import asyncio
import json
import math
import uuid
from pathlib import Path
from statistics import fmean
from typing import Any, Awaitable, Callable

from evals.evaluators import evaluate_case

EVAL_DIR = Path(__file__).resolve().parent
SUITE_MODES = {
    "pipeline": "pipeline",
    "supervisor": "supervisor",
    "handoff": "handoff",
    "debate": "debate",
}
METRIC_NAMES = ("model_calls", "total_tokens", "tool_calls", "elapsed_ms")
RunCase = Callable[[dict[str, Any], str], Awaitable[dict[str, Any]]]


def load_cases(path: Path) -> list[dict[str, Any]]:
    cases: list[dict[str, Any]] = []
    for line_number, raw in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        if not raw.strip():
            continue
        try:
            value = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise ValueError(
                f"{path}:{line_number} 无效 JSON: {exc.msg}"
            ) from exc
        if not isinstance(value, dict):
            raise ValueError(f"{path}:{line_number} 必须是 JSON 对象")
        cases.append(value)
    return cases


def write_jsonl(path: Path, records: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        "".join(json.dumps(record, ensure_ascii=False, default=str) + "\n" for record in records),
        encoding="utf-8",
    )


async def run_live_case(case: dict[str, Any], mode: str) -> dict[str, Any]:
    """通过真实入口运行一条 case；测试可注入 fake 代替。"""

    from app import run_live

    return await run_live(
        mode=mode,
        ticket_id=str(case["ticket_id"]),
        run_id=f"eval_{uuid.uuid4().hex}",
        request=str(case.get("input") or ""),
    )


async def run_suite(
    cases: list[dict[str, Any]],
    *,
    mode: str,
    run_case: RunCase = run_live_case,
) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    for case in cases:
        output = await run_case(case, mode)
        metrics = output.get("metrics") if isinstance(output.get("metrics"), dict) else {}
        records.append(
            {
                "case_id": str(case["id"]),
                "mode": mode,
                "output": output,
                "metrics": dict(metrics),
            }
        )
    return records


def evaluate_records(
    cases: list[dict[str, Any]],
    records: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    case_ids: set[str] = set()
    for index, case in enumerate(cases, start=1):
        case_id = str(case.get("id", ""))
        if not case_id:
            raise ValueError(f"评测数据第 {index} 条缺少 id")
        if case_id in case_ids:
            raise ValueError(f"评测数据存在重复样本 id={case_id}")
        case_ids.add(case_id)
    record_case_ids = _unique_case_ids(records, label="原始结果")
    if case_ids != record_case_ids:
        raise ValueError(
            "评测数据与结果的 case_id 集合不一致: "
            f"cases_only={sorted(case_ids - record_case_ids)}, "
            f"results_only={sorted(record_case_ids - case_ids)}"
        )
    by_id = {str(record.get("case_id")): record for record in records}
    evaluated: list[dict[str, Any]] = []
    for case in cases:
        case_id = str(case["id"])
        if case_id not in by_id:
            raise ValueError(f"结果缺少 case_id={case_id}")
        record = dict(by_id[case_id])
        record["evaluation"] = evaluate_case(record.get("output") or {}, case["expected"])
        evaluated.append(record)
    return evaluated


def build_pair_report(
    suite: str,
    orchestration_mode: str,
    single_records: list[dict[str, Any]],
    orchestration_records: list[dict[str, Any]],
) -> dict[str, Any]:
    expected_mode = SUITE_MODES.get(suite)
    if expected_mode is None or orchestration_mode != expected_mode:
        raise ValueError(f"套件 {suite} 只能与对应编排模式比较: {expected_mode}")
    if not single_records or not orchestration_records:
        raise ValueError("配对结果不能为空")
    single_case_ids = _unique_case_ids(single_records, label="agent 结果")
    orchestration_case_ids = _unique_case_ids(
        orchestration_records,
        label=f"{orchestration_mode} 结果",
    )
    if single_case_ids != orchestration_case_ids:
        raise ValueError(
            "配对样本 case_id 集合不一致: "
            f"agent_only={sorted(single_case_ids - orchestration_case_ids)}, "
            f"orchestration_only={sorted(orchestration_case_ids - single_case_ids)}"
        )
    validate_record_modes(single_records, expected_mode="agent")
    validate_record_modes(orchestration_records, expected_mode=orchestration_mode)
    single_summary = _summary(single_records)
    orchestration_summary = _summary(orchestration_records)
    return {
        "suite": suite,
        "modes": ["agent", orchestration_mode],
        "agent": single_summary,
        orchestration_mode: orchestration_summary,
        "delta": {
            name: _subtract(orchestration_summary.get(name), single_summary.get(name))
            for name in ("success_rate", *METRIC_NAMES)
        },
        "scope_note": "结果仅适用于当前套件，不代表跨场景全局优胜。",
    }


def _unique_case_ids(records: list[dict[str, Any]], *, label: str) -> set[str]:
    case_ids: set[str] = set()
    for index, record in enumerate(records, start=1):
        raw_case_id = record.get("case_id")
        if raw_case_id is None or str(raw_case_id).strip() == "":
            raise ValueError(f"{label}第 {index} 条缺少 case_id")
        case_id = str(raw_case_id)
        if case_id in case_ids:
            raise ValueError(f"{label}存在重复样本 case_id={case_id}")
        case_ids.add(case_id)
    return case_ids


def _summary(records: list[dict[str, Any]]) -> dict[str, Any]:
    success_values = [1.0 if record.get("evaluation", {}).get("passed") else 0.0 for record in records]
    metric_samples: dict[str, int] = {}
    summary: dict[str, Any] = {
        "case_count": len(records),
        "success_rate": fmean(success_values) if success_values else None,
        "metric_samples": metric_samples,
    }
    for name in METRIC_NAMES:
        values: list[float] = []
        for record in records:
            metrics = record.get("metrics")
            value = metrics.get(name) if isinstance(metrics, dict) else None
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                continue
            numeric_value = float(value)
            if not math.isfinite(numeric_value):
                continue
            values.append(numeric_value)
        metric_samples[name] = len(values)
        summary[name] = (
            fmean(values)
            if records and len(values) == len(records)
            else None
        )
    return summary


def _subtract(left: float | None, right: float | None) -> float | None:
    if left is None or right is None:
        return None
    return left - right


def _load_records(path: Path) -> list[dict[str, Any]]:
    return load_cases(path)


def validate_record_modes(
    records: list[dict[str, Any]],
    *,
    expected_mode: str,
) -> None:
    for index, record in enumerate(records, start=1):
        top_level_mode = record.get("mode")
        output = record.get("output")
        output_mode = output.get("mode") if isinstance(output, dict) else None
        if top_level_mode is not None and output_mode is not None:
            if str(top_level_mode) != str(output_mode):
                raise ValueError(
                    f"第 {index} 条结果的 record.mode={top_level_mode} "
                    f"与 output.mode={output_mode} 冲突"
                )
        actual_mode = top_level_mode if top_level_mode is not None else output_mode
        if actual_mode is None:
            raise ValueError(f"第 {index} 条结果缺少 record.mode 或 output.mode")
        if str(actual_mode) != expected_mode:
            raise ValueError(
                f"第 {index} 条结果 mode={actual_mode}，期望 mode={expected_mode}"
            )


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="评测一组已保存的客服 Agent 原始结果")
    parser.add_argument("--suite", choices=sorted(SUITE_MODES), required=True)
    parser.add_argument("--mode", choices=["agent", *sorted(SUITE_MODES.values())], required=True)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--results", type=Path, help="包含 case_id/output/metrics 的 JSONL")
    source.add_argument("--run-suite", action="store_true", help="调用实际入口执行当前 suite")
    parser.add_argument("--raw-output", type=Path, help="--run-suite 时保存原始结果")
    parser.add_argument("--agent-results", type=Path, help="同一 suite 的 agent baseline 结果")
    parser.add_argument("--output", type=Path, help="可选：保存带 evaluation 的 JSONL")
    args = parser.parse_args(argv)
    expected_mode = SUITE_MODES[args.suite]
    if args.mode not in {"agent", expected_mode}:
        parser.error(f"套件 {args.suite} 只能评测 agent 或 {expected_mode}")
    if args.run_suite and args.raw_output is None:
        parser.error("--run-suite 必须同时指定 --raw-output")
    if not args.run_suite and args.raw_output is not None:
        parser.error("--raw-output 只能与 --run-suite 一起使用")
    if args.agent_results is not None and args.mode != expected_mode:
        parser.error("--agent-results 必须与当前 suite 的编排 mode 一起使用")
    return args


async def run_cli(
    argv: list[str] | None = None,
    *,
    run_case: RunCase | None = None,
) -> dict[str, Any]:
    args = parse_args(argv)
    cases = load_cases(EVAL_DIR / f"{args.suite}_cases.jsonl")
    if args.run_suite:
        records = await run_suite(
            cases,
            mode=args.mode,
            run_case=run_case or run_live_case,
        )
        write_jsonl(args.raw_output, records)
    else:
        records = _load_records(args.results)
    validate_record_modes(records, expected_mode=args.mode)
    evaluated = evaluate_records(cases, records)
    if args.output:
        write_jsonl(args.output, evaluated)
    if args.agent_results is not None:
        agent_records = _load_records(args.agent_results)
        validate_record_modes(agent_records, expected_mode="agent")
        evaluated_agent = evaluate_records(cases, agent_records)
        return build_pair_report(
            args.suite,
            args.mode,
            evaluated_agent,
            evaluated,
        )
    return {"suite": args.suite, "mode": args.mode, "summary": _summary(evaluated)}


def main(argv: list[str] | None = None, *, run_case: RunCase | None = None) -> None:
    report = asyncio.run(run_cli(argv, run_case=run_case))
    print(json.dumps(report, ensure_ascii=False))


if __name__ == "__main__":
    main()
