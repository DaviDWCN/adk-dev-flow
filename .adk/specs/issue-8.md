---
type: DevSpec
title: 'fix(distill): 失败指纹按失败信号提取，不再被尾部警告淹没'
status: active
issue_iid: 8
target_branch: main
require_tdd_red: true
require_mutation_gate: true
spike: false
extra_dependencies: []
allowed_paths:
- src/adk_dev_flow/workflow.py
- docs/core-data-flow.md
acceptance_test_path: tests/test_distill_failure_fingerprint.py
tasks:
- id: T1
  title: 新增 extract_failure_fingerprint 并接入蒸馏
  description: '在 src/adk_dev_flow/workflow.py 新增公开纯函数 extract_failure_fingerprint(log:
    str, limit: int = 500) -> str， 并在 distill_knowledge_from_run（约 workflow.py:789）里用它替换
    last_error_log.strip()[-500:]，指纹块的标题与代码围栏格式保持不变。 算法：1) text = log.strip()，空串原样返回；2)
    len(text) <= limit 时原样返回； 3) 逐行按优先级挑「信号行」，第一个命中非空的层级生效： a. pytest 短摘要行：行首为 "FAILED
    " 或 "ERROR " 且其后紧跟非空白字符； b. pytest 细节行：行首为 E，后接至少一个空白，再接非空白字符； c. 终止异常行：从第 0 列起是可选的点分模块前缀
    + 首字母大写且以 Error/Exception/Interrupt/Exit 结尾的标识符 + ": " + 非空内容（不匹配 Warning 结尾）；
    4) 三层都无命中时返回 text[-limit:]，与现状完全一致； 5) 命中行 strip() 后用换行拼接，从头逐行累加（行间换行计入长度），超出
    limit 即停； 若首行自身超过 limit，返回首行前 limit 个字符。 不得改变 distill_knowledge_from_run 与 save_distilled_knowledge
    的签名；不新增依赖； 不使用 eval/exec；不动 tests/ 目录。'
  target_files:
  - src/adk_dev_flow/workflow.py
  target_symbols:
  - extract_failure_fingerprint
- id: T2
  title: 同步 docs/core-data-flow.md 的蒸馏说明
  description: 在 docs/core-data-flow.md 第 6 条「发布前安全不变量」里「从 `attempt_logs` 提取已解决的真实失败日志蒸馏写入」
    这句之后补一句：指纹由 extract_failure_fingerprint 按「pytest 短摘要行 → E 细节行 → 终止异常行 → 尾部 500
    字符」的优先级提取，不受 stderr 末尾 warnings summary 的影响。 只改这一条，不动该文档其它章节与表格。验收测试会读取该文档，定位含「提取已解决的真实失败日志蒸馏写入」的那一行，并断言以下
    6 个字符串与它同处一行，且前 5 个按给出的先后顺序出现（即补进了第 6 条并保持了优先级顺序，而不是把关键词塞在别处）： extract_failure_fingerprint、pytest
    短摘要行、E 细节行、终止异常行、尾部 500 字符、warnings summary。
  target_files:
  - docs/core-data-flow.md
  target_symbols: []
doc_sync_note: CodeGraph 命中的受影响文档中，docs/core-data-flow.md 第 6 条描述了蒸馏取日志的行为，已纳入 allowed_paths
  与任务 T2 同步更新；README.md 第 29、198 行的「错误指纹」指的是 err_sig 熔断指纹，与本次改动的蒸馏指纹无关，无需改动；.adk/specs/
  下为历史规约，不改。
---

# fix(distill): 失败指纹按失败信号提取，不再被尾部警告淹没

## Summary
`distill_knowledge_from_run`（`src/adk_dev_flow/workflow.py:789`）用 `last_error_log.strip()[-500:]` 取 **Resolved Failure Fingerprint** 写进自动蒸馏的经验规则。输入是 `attempt_logs.combined_err`，即 `[pytest cmd=… exit=N]` 加 stdout 与 stderr 的全文拼接；pytest 的 warnings summary 落在 stderr 末尾，会占满这 500 字，真正的断言行被挤出窗口。修复为按「失败信号」挑行，而不是假设尾部就是失败原因。

## Architecture Design

### 根因

现状代码（`distill_knowledge_from_run`，`workflow.py:788-790` 原文，供核对；审查器没有文件读权限，故直接摘录于此）：

    if last_error_log.strip():
        err_snippet = last_error_log.strip()[-500:]
        body.append(f"- **Resolved Failure Fingerprint**:\n```\n{err_snippet}\n```")

改动只有中间这一行：`err_snippet = last_error_log.strip()[-500:]` 换成 `err_snippet = extract_failure_fingerprint(last_error_log)`，前后两行不动。

固定尾部切片把「日志末尾」当成「失败原因」。pytest 的 short test summary（`FAILED tests/x.py::test_y - assert 1 == 42`）本身就是最精准的一行失败指纹，但它是 stdout 的最后一段，而 `combined_err` 把 stderr 拼在 stdout 之后，所以尾部窗口里永远是 stderr 的内容（警告、`Exception ignored in` 等）而不是它。

### 设计：信号优先、尾部兜底

新增纯函数 `extract_failure_fingerprint(log, limit=500)`，`distill_knowledge_from_run` 只把一行切片换成对它的调用，函数签名、YAML 头与其余段落不动。

1. 日志（strip 后）不超过 limit 时原样返回——短日志本来就能完整放进窗口，行为不变。
2. 超过 limit 时逐行挑「信号行」，按优先级取第一个命中的层级：
   - pytest 短摘要行：`FAILED …` / `ERROR …` 开头。一行同时给出失败的用例与原因。
   - pytest 细节行：`E   …` 开头。短摘要缺席时的次选。
   - 终止异常行（层 3）：从第 0 列起是可选的点分模块前缀 + 首字母大写且以 Error/Exception/Interrupt/Exit 结尾的标识符 + ": " + 非空内容，与任务 T1 的表述逐字一致。覆盖非 pytest 格式的 traceback；故意不匹配 `Warning` 结尾，避免把警告当失败。
3. 三层都没有命中：返回尾部 limit 字符，与现状逐字相同，保证 lint、审计等非 pytest 段落不受影响。
4. 层内选择规则：取第一个命中非空的层级后，收集该层的**全部**命中行（按出现顺序，每行 strip），从头部逐行累加，按整行边界截断到 limit；首行自身超长时取首行前 limit 个字符。不是只取首行。

选「挑信号」而不是「剥噪声」：噪声的格式枚举不完（弃用警告、asyncio 的 `Event loop is closed`、pip 安装输出都会落在尾部），而失败信号的格式是 pytest 自己定的，稳定且可测。

### 不在本次范围（已知、按现状保留）

- 同一轮 lint 与 pytest 都失败时，只保留 pytest 的失败行，lint 文本被丢弃。现状的尾部切片同样丢 lint，本次不劣化；按段落分别提取属于另一个需求。
- 红灯预检凭证的 `assertion_error_summary`（`workflow.py:631`）也是尾部切片，用途是给人看的红灯证据，不是蒸馏指纹，本次不动。

### 契约

- 函数名 `extract_failure_fingerprint` 固定，验收测试按名导入，任务 T1 的 `target_symbols` 与之对齐。
- `limit` 是真实参数：上面每条规则都作用于传入的 `limit`（原样返回的阈值、整行截断的预算、兜底切片的长度、超长单行的截断），不得硬编码 500。
- `limit` 的前置条件是正整数。唯一调用方只传默认值 500，非正值不在契约内：不校验、不抛错、不写用例。
- 层 1 同时覆盖 `FAILED` 与 `ERROR` 开头的短摘要行；层 3 覆盖 Error、Exception、Interrupt、Exit 四种后缀。
- T2 是有验收的任务：验收测试读取 `docs/core-data-flow.md`，定位含蒸馏说明的那一行，断言 6 个字符串与它同处一行；跳过 T2 或把字符串塞到别处都会红灯。
- 层间优先级有交叉用例：`FAILED/ERROR` 压过 `E` 行，`E` 行压过第 0 列异常行。
- 每层的形状必须精确：裸的 `FAILED`/`ERROR`（后面没有内容）、`E` 后没有空白就直接接字符、首字母小写的异常名、冒号后没有消息，都不算信号，落到尾部兜底。
- 无新增依赖，无 eval/exec，无环境变量，README 环境变量表与工具表不变。
- 受影响文档（CodeGraph 影响面命中 5 个）：`docs/core-data-flow.md` 由 T2 修改；`README.md` 无需改动（见 doc_sync_note）；`.adk/specs/` 下 3 份历史规约不改。白名单与任务清单以本规约 frontmatter 为准；验收测试里的 `_spec()` 只是驱动蒸馏的夹具，不是契约。

## Tasks Breakdown

### Task T1: 新增 extract_failure_fingerprint 并接入蒸馏
在 src/adk_dev_flow/workflow.py 新增公开纯函数 extract_failure_fingerprint(log: str, limit: int = 500) -> str， 并在 distill_knowledge_from_run（约 workflow.py:789）里用它替换 last_error_log.strip()[-500:]，指纹块的标题与代码围栏格式保持不变。 算法：1) text = log.strip()，空串原样返回；2) len(text) <= limit 时原样返回； 3) 逐行按优先级挑「信号行」，第一个命中非空的层级生效： a. pytest 短摘要行：行首为 "FAILED " 或 "ERROR " 且其后紧跟非空白字符； b. pytest 细节行：行首为 E，后接至少一个空白，再接非空白字符； c. 终止异常行：从第 0 列起是可选的点分模块前缀 + 首字母大写且以 Error/Exception/Interrupt/Exit 结尾的标识符 + ": " + 非空内容（不匹配 Warning 结尾）； 4) 三层都无命中时返回 text[-limit:]，与现状完全一致； 5) 命中行 strip() 后用换行拼接，从头逐行累加（行间换行计入长度），超出 limit 即停； 若首行自身超过 limit，返回首行前 limit 个字符。 不得改变 distill_knowledge_from_run 与 save_distilled_knowledge 的签名；不新增依赖； 不使用 eval/exec；不动 tests/ 目录。
- **Target Files**: src/adk_dev_flow/workflow.py
- **Target Symbols**: extract_failure_fingerprint

### Task T2: 同步 docs/core-data-flow.md 的蒸馏说明
在 docs/core-data-flow.md 第 6 条「发布前安全不变量」里「从 `attempt_logs` 提取已解决的真实失败日志蒸馏写入」 这句之后补一句：指纹由 extract_failure_fingerprint 按「pytest 短摘要行 → E 细节行 → 终止异常行 → 尾部 500 字符」的优先级提取，不受 stderr 末尾 warnings summary 的影响。 只改这一条，不动该文档其它章节与表格。验收测试会读取该文档，定位含「提取已解决的真实失败日志蒸馏写入」的那一行，并断言以下 6 个字符串与它同处一行，且前 5 个按给出的先后顺序出现（即补进了第 6 条并保持了优先级顺序，而不是把关键词塞在别处）： extract_failure_fingerprint、pytest 短摘要行、E 细节行、终止异常行、尾部 500 字符、warnings summary。
- **Target Files**: docs/core-data-flow.md

## Locked Acceptance Test (`tests/test_distill_failure_fingerprint.py`)

```python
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
```

## TDD 基线红灯凭证 (Pre-flight Red Evidence)

- **基线执行退出码**: `1`
- **红灯有效性**: `纯净业务断言红灯`
- **错误摘要**: `l_warnings_do_not_mask_assertion
FAILED tests/test_distill_failure_fingerprint.py::TestFingerprintSelection::test_warning_line_is_not_a_failure_signal
FAILED tests/test_distill_failure_fingerprint.py::TestLimitArgument::test_long_log_is_verbatim_when_within_a_larger_limit
FAILED tests/test_distill_failure_fingerprint.py::TestLimitArgument::test_passed_limit_cuts_on_whole_line_boundaries
FAILED tests/test_distill_failure_fingerprint.py::TestLimitArgument::test_passed_limit_replaces_the_default
FAILED tests/test_distill_failure_fingerprint.py::TestLimitArgument::test_passed_limit_sizes_the_oversized_single_line_cut
FAILED tests/test_distill_failure_fingerprint.py::TestLimitArgument::test_passed_limit_sizes_the_tail_fallback
FAILED tests/test_distill_failure_fingerprint.py::TestDesignDoc::test_core_data_flow_states_the_fingerprint_priority
FAILED tests/test_distill_failure_fingerprint.py::TestDistilledRule::test_distilled_rule_records_real_failure_not_warnings
24 failed, 2 passed in 3.22s`

## 前置 Critic 审查报告 (Pre-Critic Review)

- **前置审查结论**: `APPROVED`
- **设计-测试契约一致性打分**: `0.97`
- **审查摘要**: 设计、任务拆分、白名单和锁定验收测试相互一致，契约已覆盖目标缺陷及主要投机路径。Pre-Lock Step 3 审查通过，可进入锁存阶段。
