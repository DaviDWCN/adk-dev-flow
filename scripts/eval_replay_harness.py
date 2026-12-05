"""CLI runner for repository-level replay evaluation."""

from __future__ import annotations

import argparse
import asyncio
import json
from pathlib import Path

from adk_dev_flow.eval_harness import (
    ReplayTask,
    evaluate_replay_tasks,
    extract_replay_tasks_from_git,
)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="eval-replay-harness",
        description="Run end-to-end replay evaluation tasks against adk-dev-flow.",
    )
    parser.add_argument("--repo", default=".", help="Target git repository root.")
    parser.add_argument("--tasks-json", default="", help="Path to JSON array of ReplayTask specs.")
    parser.add_argument("--from-git", type=int, default=0, help="Extract N recent commits as tasks.")
    parser.add_argument("--output-json", default="", help="Optional path to write ReplaySummary JSON.")
    parser.add_argument("--keep-worktrees", action="store_true", help="Keep eval worktrees after run.")
    args = parser.parse_args(argv)

    repo_root = Path(args.repo).resolve()
    tasks: list[ReplayTask] = []
    if args.tasks_json:
        raw = json.loads(Path(args.tasks_json).read_text(encoding="utf-8"))
        tasks.extend(ReplayTask.model_validate(item) for item in raw)
    if args.from_git > 0:
        tasks.extend(extract_replay_tasks_from_git(repo_root, limit=args.from_git))

    if not tasks:
        print(json.dumps({"error": "No replay tasks provided (--tasks-json or --from-git N)."}))
        return 1

    summary = asyncio.run(
        evaluate_replay_tasks(
            repo_root,
            tasks,
            cleanup_worktrees=not args.keep_worktrees,
        )
    )
    payload = summary.model_dump_json(indent=2)
    if args.output_json:
        Path(args.output_json).write_text(payload + "\n", encoding="utf-8")
    print(payload)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
