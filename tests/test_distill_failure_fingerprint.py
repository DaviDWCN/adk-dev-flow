"""Acceptance tests for GitHub issue #8 (经验蒸馏失败指纹被 pytest warnings summary 污染).

Contract under test: ``adk_dev_flow.workflow.extract_failure_fingerprint`` and its use by
``distill_knowledge_from_run`` for the ``Resolved Failure Fingerprint`` block.

Selection order for logs longer than the limit (500 chars):

1. pytest short-summary lines (``FAILED ...`` / ``ERROR ...``),
2. pytest detail lines (``E   ...``),
3. terminal exception lines (``SomeError: ...`` at column 0 only; ``*Warning: ...`` is never one),
4. otherwise the tail slice exactly as before.

A log at or within the limit is returned verbatim. Selected lines are joined by newlines and cut on
whole-line boundaries from the head; a single selected line longer than the limit is cut to its
first ``limit`` characters. ``limit`` is a real argument: every rule above applies to the value
passed in, not to a hard-coded 500.

``docs/core-data-flow.md`` must describe the selection priority (documentation task T2).
"""

from __future__ import annotations

import unittest
from pathlib import Path

from adk_dev_flow.models import AtomicTask, ReviewVerdict, SpecContract
from adk_dev_flow.workflow import distill_knowledge_from_run

LIMIT = 500

PYTEST_HEADER = "[pytest cmd='python -m pytest -q tests/test_solve.py' exit=1]"
FAILED_LINE = "FAILED tests/test_solve.py::test_solve - assert 1 == 42"
PYTEST_STDOUT = (
    "F..                                    [100%]\n"
    "=================================== FAILURES ===================================\n"
    "_________________________________ test_solve ___________________________________\n"
    "\n"
    "    def test_solve():\n"
    ">       assert solve() == 42\n"
    "E       assert 1 == 42\n"
    "E        +  where 1 = solve()\n"
    "\n"
    "tests/test_solve.py:5: AssertionError\n"
    "=========================== short test summary info ============================\n"
    f"{FAILED_LINE}\n"
    "============================== 1 failed in 0.02s ===============================\n"
)
WARNING_SENTENCE = (
    "loop scope for asynchronous fixtures will default to the fixture scope. "
    'Future versions of pytest-asyncio will default the loop scope for asynchronous '
    'fixtures to "function" scope. '
)
STDERR_NOISE_SENTENCE = (
    "Exception ignored in: <function BaseSubprocessTransport.__del__ at 0x0000021F4A6C3D00>\n"
    "RuntimeError: Event loop is closed\n"
)


def _warnings(repeats: int) -> str:
    """Raw Python warning text as printed on stderr by pytest-asyncio at startup."""
    return (
        "pytest_asyncio/plugin.py:217\n"
        "  PytestDeprecationWarning(_DEFAULT_FIXTURE_LOOP_SCOPE_UNSET)\n"
        + WARNING_SENTENCE * repeats
        + "  warnings.warn(PytestDeprecationWarning(_DEFAULT_FIXTURE_LOOP_SCOPE_UNSET))\n"
    )


def _extract(log: str, limit: int | None = None) -> str:
    # Imported lazily so the baseline run reports per-test failures instead of a collection error.
    from adk_dev_flow.workflow import extract_failure_fingerprint

    return extract_failure_fingerprint(log) if limit is None else extract_failure_fingerprint(log, limit=limit)


def _spec() -> SpecContract:
    # Fixture for exercising distill only; the locked contract is the spec file, not this object.
    return SpecContract(
        title="fix(distill): failure fingerprint",
        summary="Keep the real failure in the distilled fingerprint.",
        allowed_paths=["src/adk_dev_flow/workflow.py"],
        acceptance_test_path="tests/test_distill_failure_fingerprint.py",
        acceptance_test_code="def test_placeholder() -> None:\n    assert False\n",
        tasks=[
            AtomicTask(
                id="T1",
                title="Extract the failure fingerprint",
                description="Pick failure lines instead of slicing the tail.",
                target_files=["src/adk_dev_flow/workflow.py"],
            )
        ],
    )


def _verdict() -> ReviewVerdict:
    return ReviewVerdict(
        approved=True,
        confidence=0.95,
        summary="Fixed the assertion in a repair round.",
        blocking_issues=[],
    )


def _fingerprint_block(rule: str) -> str:
    marker = "Resolved Failure Fingerprint"
    assert marker in rule, "learned rule must contain a fingerprint block"
    return rule.split(marker, 1)[1].split("```")[1].strip()


class TestFingerprintSelection(unittest.TestCase):
    def test_tail_warnings_do_not_mask_assertion(self) -> None:
        """The issue's reproduction: the pytest warnings summary occupies the end of stderr."""
        log = f"{PYTEST_HEADER}\n{PYTEST_STDOUT}{_warnings(4)}"
        self.assertGreater(len(log.strip()), LIMIT)
        self.assertEqual(_extract(log), FAILED_LINE)

    def test_head_warnings_and_tail_stderr_noise_do_not_hide_assertion(self) -> None:
        """Warnings at the head plus unrelated stderr noise after the summary."""
        log = f"{PYTEST_HEADER}\n{_warnings(3)}{PYTEST_STDOUT}{STDERR_NOISE_SENTENCE * 10}"
        self.assertGreater(len(log.strip()), LIMIT)
        self.assertEqual(_extract(log), FAILED_LINE)

    def test_clean_failure_without_warnings_yields_short_summary_line(self) -> None:
        log = f"{PYTEST_HEADER}\n{PYTEST_STDOUT}"
        self.assertGreater(len(log.strip()), LIMIT)
        self.assertEqual(_extract(log), FAILED_LINE)

    def test_log_within_limit_is_returned_verbatim(self) -> None:
        log = f"{PYTEST_HEADER}\n{FAILED_LINE}\n1 failed in 0.02s\n"
        self.assertLessEqual(len(log.strip()), LIMIT)
        self.assertEqual(_extract(log), log.strip())

    def test_detail_lines_used_when_no_short_summary(self) -> None:
        log = (
            f"{PYTEST_HEADER}\n"
            + "captured stdout noise line\n" * 30
            + "E       assert 2 == 3\n"
            + "E        +  where 2 = calc()\n"
            + "E        +  and   3 = expected()\n"
            + "captured stderr noise line\n" * 30
        )
        self.assertGreater(len(log.strip()), LIMIT)
        self.assertEqual(
            _extract(log),
            "E       assert 2 == 3\nE        +  where 2 = calc()\nE        +  and   3 = expected()",
        )

    def test_exception_line_used_when_no_pytest_output(self) -> None:
        exc_line = "ConnectionTimeoutError: redis host unreachable on port 6379"
        log = (
            "Traceback (most recent call last):\n"
            + '  File "/srv/app/lock/client.py", line 88, in acquire\n' * 10
            + f"{exc_line}\n"
            + "retrying with backoff, attempt 7 of 10, delay 2.0s\n" * 12
        )
        self.assertGreater(len(log.strip()), LIMIT)
        self.assertEqual(_extract(log), exc_line)

    def test_tail_slice_kept_when_no_failure_signal(self) -> None:
        log = "[lint cmd='ruff check src/x.py' exit=1]\n" + "".join(
            f"src/x.py:{line}:1: F401 [*] `os` imported but unused\n" for line in range(1, 15)
        )
        self.assertGreater(len(log.strip()), LIMIT)
        self.assertEqual(_extract(log), log.strip()[-LIMIT:])

    def test_budget_keeps_whole_lines_from_the_head(self) -> None:
        lines = [
            f"FAILED tests/test_mod_{i:02d}.py::test_case_{i:02d} - assert {i} == {i + 1}"
            for i in range(20)
        ]
        joined = "\n".join(lines)
        self.assertGreater(len(joined), LIMIT)
        # 8 lines joined = 463 chars <= 500; a 9th line would need 521.
        expected = "\n".join(lines[:8])
        fp = _extract(joined)
        self.assertEqual(fp, expected)
        self.assertLessEqual(len(fp), LIMIT)

    def test_oversized_single_line_is_cut_to_the_limit(self) -> None:
        exc = (
            "subprocess.CalledProcessError: Command '"
            + "python -m pytest -q tests/ " * 40
            + "' returned non-zero exit status 1."
        )
        self.assertGreater(len(exc), LIMIT)
        fp = _extract(exc)
        self.assertEqual(len(fp), LIMIT)
        self.assertEqual(fp, exc[:LIMIT])

    def test_warning_line_is_not_a_failure_signal(self) -> None:
        """Layer 3 must reject ``*Warning:`` even when it sits at column 0."""
        log = (
            "logging.py:123\n"
            + "captured log noise line\n" * 30
            + "DeprecationWarning: legacy API will be removed in v3\n"
            + "captured log noise line\n" * 30
        )
        self.assertGreater(len(log.strip()), LIMIT)
        self.assertEqual(_extract(log), log.strip()[-LIMIT:])

    def test_exception_line_wins_over_warning_line(self) -> None:
        """A Warning line must not be selected alongside a real exception in the same layer."""
        exc_line = "ConnectionTimeoutError: redis host unreachable on port 6379"
        log = (
            "UserWarning: disk nearly full\n"
            + "captured log noise line\n" * 30
            + f"{exc_line}\n"
            + "captured log noise line\n" * 30
        )
        self.assertGreater(len(log.strip()), LIMIT)
        self.assertEqual(_extract(log), exc_line)

    def test_indented_exception_line_is_not_selected(self) -> None:
        """Layer 3 only matches at column 0; an indented nested cause is not a terminal line."""
        log = (
            "Traceback (most recent call last):\n"
            + '  File "/srv/app/lock/client.py", line 88, in acquire\n' * 20
            + "    ValueError: nested cause only\n"
            + '  File "/srv/app/lock/client.py", line 88, in acquire\n' * 20
        )
        self.assertGreater(len(log.strip()), LIMIT)
        self.assertEqual(_extract(log), log.strip()[-LIMIT:])

    def test_detail_lines_win_over_terminal_exception_lines(self) -> None:
        """Layer 2 outranks layer 3 when both appear and there is no short-summary line."""
        log = (
            "captured log noise line\n" * 30
            + "E       assert 2 == 3\n"
            + "E        +  where 2 = calc()\n"
            + "ConnectionTimeoutError: redis host unreachable on port 6379\n"
            + "captured log noise line\n" * 30
        )
        self.assertGreater(len(log.strip()), LIMIT)
        self.assertEqual(
            _extract(log), "E       assert 2 == 3\nE        +  where 2 = calc()"
        )

    def test_malformed_signal_lines_fall_back_to_the_tail_slice(self) -> None:
        """Each layer needs its exact shape: a bare keyword, a glued ``E`` or a non-class name is no signal."""
        log = (
            "captured log noise line\n" * 30
            + "FAILED\n"
            + "ERROR\n"
            + "Engine started with 4 workers\n"
            + "valueError: not a class name\n"
            + "ConnectionTimeoutError:\n"
            + "captured log noise line\n" * 30
        )
        self.assertGreater(len(log.strip()), LIMIT)
        self.assertEqual(_extract(log), log.strip()[-LIMIT:])

    def test_log_exactly_at_limit_is_returned_verbatim(self) -> None:
        """The verbatim branch is inclusive: exactly ``limit`` characters are not re-selected."""
        tail_line = "1 failed in 0.02s"
        prefix = "FAILED tests/test_solve.py::test_solve - "
        head_line = prefix + "m" * (LIMIT - 1 - len(tail_line) - len(prefix))
        log = f"{head_line}\n{tail_line}"
        self.assertEqual(len(log), LIMIT)
        self.assertEqual(_extract(log), log)

    def test_error_short_summary_line_is_selected(self) -> None:
        """Layer 1 covers ``ERROR`` lines as well as ``FAILED`` lines."""
        # Sample message chosen to avoid the preflight classifier's "fixture ... not found" markers.
        error_line = "ERROR tests/test_hook.py::test_hook - setup step timed out after 30s"
        log = (
            f"{PYTEST_HEADER}\n"
            + "captured stdout noise line\n" * 30
            + f"{error_line}\n"
            + "captured stderr noise line\n" * 30
        )
        self.assertGreater(len(log.strip()), LIMIT)
        self.assertEqual(_extract(log), error_line)

    def test_exception_interrupt_and_exit_suffixes_are_terminal_lines(self) -> None:
        """Layer 3 accepts every suffix named in the contract, not only ``Error``."""
        terminal_lines = (
            "KeyringLockedException: vault is sealed",
            "KeyboardInterrupt: operator abort",
            "SystemExit: 2",
        )
        picked = {}
        for terminal_line in terminal_lines:
            log = (
                "Traceback (most recent call last):\n"
                + '  File "/srv/app/lock/client.py", line 88, in acquire\n' * 12
                + f"{terminal_line}\n"
                + '  File "/srv/app/lock/client.py", line 88, in acquire\n' * 12
            )
            picked[terminal_line] = _extract(log)
        self.assertEqual(picked, {line: line for line in terminal_lines})


class TestLimitArgument(unittest.TestCase):
    def test_passed_limit_replaces_the_default(self) -> None:
        log = f"{PYTEST_HEADER}\n{PYTEST_STDOUT}"
        self.assertGreater(len(log.strip()), 64)
        self.assertLessEqual(len(FAILED_LINE), 64)
        self.assertEqual(_extract(log, limit=64), FAILED_LINE)

    def test_long_log_is_verbatim_when_within_a_larger_limit(self) -> None:
        log = f"{PYTEST_HEADER}\n{PYTEST_STDOUT}" + "captured stderr noise line\n" * 6
        self.assertGreater(len(log.strip()), LIMIT)
        self.assertLess(len(log.strip()), 900)
        self.assertEqual(_extract(log, limit=1000), log.strip())

    def test_passed_limit_cuts_on_whole_line_boundaries(self) -> None:
        lines = [
            f"FAILED tests/test_mod_{i:02d}.py::test_case_{i:02d} - assert {i} == {i + 1}"
            for i in range(6)
        ]
        self.assertLessEqual(len("\n".join(lines[:2])), 120)
        self.assertGreater(len("\n".join(lines[:3])), 120)
        self.assertEqual(_extract("\n".join(lines), limit=120), "\n".join(lines[:2]))

    def test_passed_limit_sizes_the_tail_fallback(self) -> None:
        log = "[lint cmd='ruff check src/x.py' exit=1]\n" + (
            "src/x.py:1:1: F401 `os` imported but unused\n" * 30
        )
        self.assertGreater(len(log.strip()), 100)
        self.assertEqual(_extract(log, limit=100), log.strip()[-100:])

    def test_passed_limit_sizes_the_oversized_single_line_cut(self) -> None:
        exc = (
            "subprocess.CalledProcessError: Command '"
            "python -m pytest -q tests/ ' returned non-zero exit status 1."
        )
        self.assertGreater(len(exc), 60)
        self.assertEqual(_extract(exc, limit=60), exc[:60])


class TestDesignDoc(unittest.TestCase):
    def test_core_data_flow_states_the_fingerprint_priority(self) -> None:
        """Task T2: the architecture doc must say how the distilled fingerprint is picked."""
        doc = (Path(__file__).resolve().parents[1] / "docs" / "core-data-flow.md").read_text(
            encoding="utf-8"
        )
        anchor = "提取已解决的真实失败日志蒸馏写入"
        item_lines = [line for line in doc.splitlines() if anchor in line]
        self.assertEqual(len(item_lines), 1, "the distill sentence must stay in exactly one place")
        # The keywords must sit in the distill item, in the order the contract states them.
        ordered = (
            "extract_failure_fingerprint",
            "pytest 短摘要行",
            "E 细节行",
            "终止异常行",
            "尾部 500 字符",
        )
        positions = [item_lines[0].find(keyword) for keyword in ordered]
        self.assertNotIn(-1, positions)
        self.assertEqual(positions, sorted(positions))
        self.assertEqual(len(set(positions)), len(positions))
        self.assertIn("warnings summary", item_lines[0])


class TestDistilledRule(unittest.TestCase):
    def test_distilled_rule_records_real_failure_not_warnings(self) -> None:
        rule = distill_knowledge_from_run(
            spec=_spec(),
            run_id="run-warned",
            verdict=_verdict(),
            attempt=1,
            last_error_log=f"{PYTEST_HEADER}\n{PYTEST_STDOUT}{_warnings(4)}",
        )
        self.assertEqual(_fingerprint_block(rule), FAILED_LINE)
        self.assertNotIn("PytestDeprecationWarning", rule)

    def test_short_log_is_kept_whole_in_distilled_rule(self) -> None:
        log = "ConnectionTimeoutError: redis host unreachable on port 6379"
        rule = distill_knowledge_from_run(
            spec=_spec(),
            run_id="run-short",
            verdict=_verdict(),
            attempt=1,
            last_error_log=log,
        )
        self.assertEqual(_fingerprint_block(rule), log)

    def test_blank_log_emits_no_fingerprint(self) -> None:
        rule = distill_knowledge_from_run(
            spec=_spec(),
            run_id="run-blank",
            verdict=_verdict(),
            attempt=1,
            last_error_log="   \n  ",
        )
        self.assertNotIn("Resolved Failure Fingerprint", rule)


if __name__ == "__main__":
    unittest.main()