from __future__ import annotations

import json
import logging
import sqlite3
import traceback
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator, Literal, Sequence

# Library logs, application configures sinks (issue #14): transitions are the
# audit trail no other record keeps. With no handler attached these calls are
# no-ops at INFO, so package tests and offline tools stay silent.
logger = logging.getLogger("adk_flow.core.state_store")


def _caller_name() -> str:
    """Nearest frame outside this module — answers "who moved the status"."""
    try:
        stack = traceback.extract_stack(limit=10)
        for frame in reversed(stack[:-1]):
            if not frame.filename.replace("\\", "/").endswith("state_store.py"):
                return frame.name
    except Exception:
        pass
    return "?"

RunStatus = Literal[
    "SPEC_DRAFTING",
    "SPEC_DESIGNED",
    "TEST_GENERATED",
    "PRE_CRITIC_REVIEWED",
    "SPEC_LOCKED",
    "ADOPTED",
    "RUNNING",
    "VERIFYING",
    "REPAIRING",
    "REVIEWING",
    "FORGE_PENDING",
    "MR_READY",
    "ESCALATED",
    "ABORTED",
]

# Eight painted steps, plus 0 for a terminal abort. ESCALATED paints the
# station it always halts in: the self-healing loop (step 7), with a red
# alert badge on top — escalation is a state, not a separate station.
# REVIEWING shares step 6 with VERIFYING; the board lights the Critic from
# highlight_critic, because this review happens after implementation.
# ADOPTED paints step 5 (implementation): post-hoc registered work lives
# where the coding happens, with its own amber badge marking the fact that
# it was registered outside the pipeline (evidence_type='post_hoc').
LIFECYCLE_STEP: dict[RunStatus, int] = {
    "SPEC_DRAFTING": 1,
    "SPEC_DESIGNED": 1,
    "TEST_GENERATED": 2,
    "PRE_CRITIC_REVIEWED": 3,
    "SPEC_LOCKED": 4,
    "ADOPTED": 5,
    "RUNNING": 5,
    "VERIFYING": 6,
    "REVIEWING": 6,
    "FORGE_PENDING": 8,
    "REPAIRING": 7,
    "MR_READY": 8,
    "ESCALATED": 7,
    "ABORTED": 0,
}

# Drafting statuses. Lock and the red preflight may enter from these.
# A run that has left this set keeps its status.
PRE_LOCK_STATUSES: tuple[RunStatus, ...] = (
    "SPEC_DRAFTING",
    "SPEC_DESIGNED",
    "TEST_GENERATED",
    "PRE_CRITIC_REVIEWED",
)

# Discrete transition automaton mapping: from_status -> set of admissible to_statuses
VALID_TRANSITIONS: dict[RunStatus, frozenset[RunStatus]] = {
    "SPEC_DRAFTING": frozenset({"SPEC_DESIGNED", "TEST_GENERATED", "SPEC_LOCKED", "ABORTED", "ESCALATED"}),
    "SPEC_DESIGNED": frozenset({"TEST_GENERATED", "PRE_CRITIC_REVIEWED", "SPEC_LOCKED", "ABORTED", "ESCALATED"}),
    "TEST_GENERATED": frozenset({"SPEC_DESIGNED", "PRE_CRITIC_REVIEWED", "SPEC_LOCKED", "ABORTED", "ESCALATED"}),
    "PRE_CRITIC_REVIEWED": frozenset({"SPEC_DESIGNED", "TEST_GENERATED", "SPEC_LOCKED", "ABORTED", "ESCALATED"}),
    "SPEC_LOCKED": frozenset({"RUNNING", "ABORTED", "ESCALATED"}),
    # Adoption is a registration shortcut: it may complete (MR_READY), be
    # dropped (ABORTED), or be re-registered (self-transition).
    "ADOPTED": frozenset({"MR_READY", "ABORTED"}),
    "RUNNING": frozenset({"VERIFYING", "REPAIRING", "ABORTED", "ESCALATED"}),
    "VERIFYING": frozenset({"MR_READY", "REVIEWING", "FORGE_PENDING", "REPAIRING", "ESCALATED", "ABORTED"}),
    "REPAIRING": frozenset({"VERIFYING", "ESCALATED", "ABORTED"}),
    "REVIEWING": frozenset({"FORGE_PENDING", "MR_READY", "ESCALATED", "REPAIRING", "ABORTED"}),
    # Local audit is committed. Only the forge outbox may advance this, or an operator may abort it.
    "FORGE_PENDING": frozenset({"MR_READY", "ESCALATED", "ABORTED"}),
    "MR_READY": frozenset({"ABORTED"}),
    "ESCALATED": frozenset({"RUNNING", "SPEC_LOCKED", "REPAIRING", "VERIFYING", "ABORTED"}),
    "ABORTED": frozenset(),
}

# A plain UPDATE must not leave these. The only way out is transition_run.
CLOSED_STATUSES: frozenset[RunStatus] = frozenset({"ABORTED", "MR_READY"})


def is_valid_transition(from_status: str, to_status: str) -> bool:
    """Validate whether transitioning from from_status to to_status is mathematically admissible."""
    if from_status == to_status:
        return True
    allowed = VALID_TRANSITIONS.get(from_status)  # type: ignore[arg-type]
    if allowed is None:
        return False
    return to_status in allowed

ACTIVE_STATUSES: tuple[str, ...] = (
    "SPEC_DRAFTING",
    "SPEC_DESIGNED",
    "TEST_GENERATED",
    "PRE_CRITIC_REVIEWED",
    "SPEC_LOCKED",
    "ADOPTED",
    "RUNNING",
    "VERIFYING",
    "REPAIRING",
    "REVIEWING",
    "FORGE_PENDING",
)

IN_FLIGHT_STATUSES: tuple[str, ...] = (
    "RUNNING",
    "VERIFYING",
    "REPAIRING",
    "REVIEWING",
)

def lifecycle_step(status: str) -> int:
    """Return the painted step for a stored run status. Unknown statuses raise."""
    try:
        return LIFECYCLE_STEP[status]  # type: ignore[index]
    except KeyError as exc:
        raise KeyError(f"runs.status {status!r} 不在生命周期表中") from exc


def lifecycle_highlight_critic(status: str) -> bool:
    """Highlight the AI Critic station strictly during Pre-Lock contract review (step 3)."""
    return status == "PRE_CRITIC_REVIEWED"


ALLOWED_RUN_COLUMNS: frozenset[str] = frozenset(
    {
        "status",
        "issue_iid",
        "spec_json",
        "prelock_json",
        "branch",
        "worktree_path",
        "base_sha",
        "head_sha",
        "locked_test_sha256",
        "locked_test_commit_sha",
        "mr_iid",
        "mr_url",
        "attempt",
        "last_error_sig",
        "last_error_log",
        "review_json",
        "human_hint",
        "evidence_type",
        "updated_at",
    }
)


@dataclass
class StatusCommand:
    """One CAS status write. Steps return this; only ``StateStore.apply`` persists it."""

    run_id: str
    expected_statuses: tuple[str, ...]
    new_status: RunStatus
    enforce_matrix: bool = True
    fields: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        self.expected_statuses = tuple(self.expected_statuses)


class StateStore:
    """SQLite-backed workflow state store with WAL mode, CAS transitions, and active-run tracking."""

    def __init__(self, repo_root: Path) -> None:
        self.repo_root = repo_root.resolve()
        self.adk_dir = self.repo_root / ".adk"
        self.adk_dir.mkdir(parents=True, exist_ok=True)
        self.db_path = self.adk_dir / "workflow.db"
        self.active_marker = self.adk_dir / "active_run.json"
        self._init_db()

    @property
    def marker_path(self) -> Path:
        return self.active_marker

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self.db_path, timeout=10.0)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("PRAGMA journal_mode=WAL;")
            conn.execute("PRAGMA busy_timeout=5000;")
            with conn:
                yield conn
        finally:
            conn.close()

    def _init_db(self) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS runs (
                    run_id TEXT PRIMARY KEY,
                    status TEXT NOT NULL,
                    issue_iid INTEGER,
                    spec_json TEXT,
                    prelock_json TEXT,
                    branch TEXT,
                    worktree_path TEXT,
                    base_sha TEXT,
                    head_sha TEXT,
                    locked_test_sha256 TEXT,
                    locked_test_commit_sha TEXT,
                    mr_iid INTEGER,
                    mr_url TEXT,
                    attempt INTEGER DEFAULT 0,
                    last_error_sig TEXT,
                    last_error_log TEXT,
                    review_json TEXT,
                    human_hint TEXT,
                    evidence_type TEXT,
                    updated_at TEXT NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS attempt_logs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    run_id TEXT NOT NULL,
                    attempt INTEGER NOT NULL,
                    err_sig TEXT,
                    combined_err TEXT,
                    worker_summary TEXT,
                    changed_files TEXT,
                    created_at TEXT NOT NULL
                )
                """
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_attempt_logs_run ON attempt_logs(run_id, attempt)"
            )
            # Auto-migrate older v1 SQLite schemas cleanly.
            existing_cols = {
                row["name"] for row in conn.execute("PRAGMA table_info(runs)").fetchall()
            }
            migrations = {
                "base_sha": "TEXT",
                "head_sha": "TEXT",
                "locked_test_sha256": "TEXT",
                "locked_test_commit_sha": "TEXT",
                "human_hint": "TEXT",
                "evidence_type": "TEXT",
                "prelock_json": "TEXT",
            }
            for col, col_type in migrations.items():
                if col not in existing_cols:
                    conn.execute(f"ALTER TABLE runs ADD COLUMN {col} {col_type}")

    @staticmethod
    def _validate_fields(fields: dict[str, Any]) -> None:
        invalid = set(fields.keys()) - ALLOWED_RUN_COLUMNS
        if invalid:
            raise ValueError(f"非法的 runs 更新字段: {sorted(invalid)}")

    def create_run(
        self,
        run_id: str,
        issue_iid: int | None = None,
        status: str = "SPEC_DRAFTING",
        branch: str | None = None,
        evidence_type: str = "pipeline",
        spec_json: str | None = None,
    ) -> None:
        now = datetime.now(timezone.utc).isoformat()
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO runs (run_id, status, issue_iid, branch, evidence_type, spec_json, updated_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?)",
                (run_id, status, issue_iid, branch, evidence_type, spec_json, now),
            )
        self._sync_active_marker()

    def update_run(self, run_id: str, **fields: Any) -> None:
        if not fields:
            return
        fields["updated_at"] = datetime.now(timezone.utc).isoformat()
        self._validate_fields(fields)
        requested_status = fields.get("status")
        stored_status: str | None = None
        prev_status: str | None = None
        with self._connect() as conn:
            if requested_status is None:
                cols = ", ".join(f"{k} = ?" for k in fields)
                vals = list(fields.values()) + [run_id]
                conn.execute(f"UPDATE runs SET {cols} WHERE run_id = ?", vals)
            else:
                prev_row = conn.execute(
                    "SELECT status FROM runs WHERE run_id = ?", (run_id,)
                ).fetchone()
                prev_status = str(prev_row["status"]) if prev_row is not None else None
                # One statement, so a commit that lands ABORTED or MR_READY
                # between a read and this write cannot be overwritten.
                closed = tuple(sorted(CLOSED_STATUSES))
                assignments = [
                    "status = CASE WHEN status IN (?, ?) AND status != ? THEN status ELSE ? END"
                ]
                params: list[Any] = [*closed, requested_status, requested_status]
                for key, value in fields.items():
                    if key == "status":
                        continue
                    assignments.append(f"{key} = ?")
                    params.append(value)
                params.append(run_id)
                row = conn.execute(
                    f"UPDATE runs SET {', '.join(assignments)} WHERE run_id = ? RETURNING status",
                    params,
                ).fetchone()
                stored_status = str(row["status"]) if row is not None else None
        if requested_status is not None:
            cas_ok = stored_status == requested_status
            logger.log(
                logging.INFO if cas_ok else logging.WARNING,
                "status.transition",
                extra={
                    "data": {
                        "run_id": run_id,
                        "from_status": prev_status,
                        "to_status": stored_status,
                        "requested_status": requested_status,
                        "expected_statuses": None,
                        "enforce_matrix": False,
                        "cas_ok": cas_ok,
                        "fields": sorted(k for k in fields if k != "status"),
                        "caller": _caller_name(),
                    }
                },
            )
        if requested_status is not None and stored_status == requested_status:
            self._sync_active_marker()

    def transition_run(
        self,
        run_id: str,
        *,
        expected_statuses: Sequence[str],
        new_status: RunStatus,
        enforce_matrix: bool = False,
        **fields: Any,
    ) -> bool:
        """Atomic compare-and-swap (CAS) state transition. Returns True iff transition succeeded."""
        if not expected_statuses:
            raise ValueError("expected_statuses 不能为空")
        if enforce_matrix:
            for exp in expected_statuses:
                if not is_valid_transition(exp, new_status):
                    raise ValueError(f"非法状态转移: 无法从 {exp} 转移至 {new_status}")
        update_fields: dict[str, Any] = dict(fields)
        update_fields["status"] = new_status
        update_fields["updated_at"] = datetime.now(timezone.utc).isoformat()
        self._validate_fields(update_fields)

        set_clause = ", ".join(f"{k} = ?" for k in update_fields)
        in_clause = ", ".join("?" for _ in expected_statuses)
        vals = list(update_fields.values()) + [run_id, *expected_statuses]

        with self._connect() as conn:
            prev_row = conn.execute(
                "SELECT status FROM runs WHERE run_id = ?", (run_id,)
            ).fetchone()
            prev_status = str(prev_row["status"]) if prev_row is not None else None
            cur = conn.execute(
                f"UPDATE runs SET {set_clause} WHERE run_id = ? AND status IN ({in_clause})",
                vals,
            )
            updated = cur.rowcount > 0

        logger.log(
            logging.INFO if updated else logging.WARNING,
            "status.transition",
            extra={
                "data": {
                    "run_id": run_id,
                    "from_status": prev_status,
                    "to_status": new_status if updated else None,
                    "requested_status": new_status,
                    "expected_statuses": list(expected_statuses),
                    "enforce_matrix": enforce_matrix,
                    "cas_ok": updated,
                    "fields": sorted(fields.keys()),
                    "caller": _caller_name(),
                }
            },
        )
        if updated:
            self._sync_active_marker()
        return updated

    def apply(self, command: StatusCommand) -> bool:
        """Single status-write entry for pipeline steps.

        Metadata-only writes stay on ``update_run``. Every status change from
        the workflow, the orchestrator, and MCP goes through this method so
        the CAS and the transition matrix have one call site.
        """
        return self.transition_run(
            command.run_id,
            expected_statuses=command.expected_statuses,
            new_status=command.new_status,
            enforce_matrix=command.enforce_matrix,
            **command.fields,
        )

    def project_active_marker(self) -> None:
        """Rebuild ``.adk/active_run.json`` from ``runs``. The file is a read model."""
        self._sync_active_marker()

    def get_run(self, run_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM runs WHERE run_id = ?", (run_id,)).fetchone()
            return dict(row) if row else None

    def get_prelock_data(self, run_id: str) -> dict[str, Any]:
        """Return parsed prelock_json evidence dictionary for run_id (empty dict if absent)."""
        run = self.get_run(run_id)
        if not run or not run.get("prelock_json"):
            return {}
        try:
            data = json.loads(run["prelock_json"])
            return data if isinstance(data, dict) else {}
        except Exception:
            return {}

    def merge_prelock_data(self, run_id: str, **entries: Any) -> dict[str, Any]:
        """Merge non-None Pre-Lock evidence keys into runs.prelock_json and return updated dict."""
        merged = self.get_prelock_data(run_id)
        for k, v in entries.items():
            if v is not None:
                merged[k] = v
        self.update_run(run_id, prelock_json=json.dumps(merged, ensure_ascii=False))
        return merged

    def clear_prelock_keys(self, run_id: str, *keys: str) -> dict[str, Any]:
        """Remove specified keys from runs.prelock_json and return updated dict."""
        merged = self.get_prelock_data(run_id)
        changed = False
        for k in keys:
            if k in merged:
                merged.pop(k, None)
                changed = True
        if changed:
            self.update_run(run_id, prelock_json=json.dumps(merged, ensure_ascii=False))
        return merged

    def log_attempt(
        self,
        run_id: str,
        attempt: int,
        *,
        err_sig: str | None = None,
        combined_err: str | None = None,
        worker_summary: str | None = None,
        changed_files: list[str] | None = None,
    ) -> None:
        """Persist per-round self-heal evidence (fingerprint, error log, worker output).

        Only the last round used to survive in the runs row, making post-mortems
        impossible when signatures drifted (lesson: run 558a138f54eb).
        """
        now = datetime.now(timezone.utc).isoformat()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO attempt_logs
                    (run_id, attempt, err_sig, combined_err, worker_summary, changed_files, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    run_id,
                    attempt,
                    err_sig,
                    combined_err,
                    worker_summary,
                    json.dumps(changed_files or [], ensure_ascii=False),
                    now,
                ),
            )

    def list_attempt_logs(self, run_id: str, limit: int = 5) -> list[dict[str, Any]]:
        """Return the most recent attempt logs (latest first) for a run."""
        safe_limit = max(1, min(int(limit), 50))
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT run_id, attempt, err_sig, combined_err, worker_summary, changed_files, created_at
                FROM attempt_logs WHERE run_id = ?
                ORDER BY attempt DESC, id DESC LIMIT ?
                """,
                (run_id, safe_limit),
            ).fetchall()
            return [dict(r) for r in rows]

    def list_runs(self, limit: int = 20) -> list[dict[str, Any]]:
        safe_limit = max(1, min(int(limit), 100))
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM runs ORDER BY updated_at DESC LIMIT ?", (safe_limit,)
            ).fetchall()
            return [dict(r) for r in rows]

    def recover_orphaned_runs(self, grace_period_seconds: float = 0.0) -> list[str]:
        """Mark in-flight runs left over from a previous MCP server crash/restart as ESCALATED.

        If grace_period_seconds > 0, skips runs updated within that duration to prevent stomping
        active concurrent executions during live process coexistence.
        """
        now_dt = datetime.now(timezone.utc)
        now = now_dt.isoformat()
        in_clause = ", ".join("?" for _ in IN_FLIGHT_STATUSES)
        with self._connect() as conn:
            rows = conn.execute(
                f"SELECT run_id, updated_at FROM runs WHERE status IN ({in_clause})",
                list(IN_FLIGHT_STATUSES),
            ).fetchall()
            orphaned_ids: list[str] = []
            for r in rows:
                if grace_period_seconds > 0 and r["updated_at"]:
                    try:
                        up_dt = datetime.fromisoformat(r["updated_at"])
                        if (now_dt - up_dt).total_seconds() < grace_period_seconds:
                            continue
                    except Exception:
                        pass
                orphaned_ids.append(str(r["run_id"]))

            if orphaned_ids:
                in_orphans = ", ".join("?" for _ in orphaned_ids)
                conn.execute(
                    f"""
                    UPDATE runs
                    SET status = 'ESCALATED',
                        last_error_log = COALESCE(last_error_log, '') || ?,
                        updated_at = ?
                    WHERE run_id IN ({in_orphans})
                    """,
                    [
                        "\n[系统恢复] MCP 服务重启导致后台任务中断，请调用 flow_resume 恢复或 flow_abort 退出。",
                        now,
                        *orphaned_ids,
                    ],
                )
        if orphaned_ids:
            self._sync_active_marker()
        return orphaned_ids

    def _sync_active_marker(self) -> None:
        """Keep .adk/active_run.json accurately synchronized with active DB runs."""
        in_clause = ", ".join("?" for _ in ACTIVE_STATUSES)
        with self._connect() as conn:
            rows = conn.execute(
                f"SELECT run_id, status FROM runs WHERE status IN ({in_clause}) ORDER BY updated_at DESC",
                list(ACTIVE_STATUSES),
            ).fetchall()
        if not rows:
            self.clear_active_run()
            return
        latest = rows[0]
        payload = {
            "run_id": latest["run_id"],
            "active_run_id": latest["run_id"],
            "status": latest["status"],
            "active_run_ids": [r["run_id"] for r in rows],
            "active_runs": [{"run_id": r["run_id"], "status": r["status"]} for r in rows],
        }
        tmp_marker = self.active_marker.with_suffix(".tmp")
        tmp_marker.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        tmp_marker.replace(self.active_marker)

    def get_active_runs(self) -> list[dict[str, Any]]:
        in_clause = ", ".join("?" for _ in ACTIVE_STATUSES)
        with self._connect() as conn:
            rows = conn.execute(
                f"SELECT * FROM runs WHERE status IN ({in_clause}) ORDER BY updated_at DESC",
                list(ACTIVE_STATUSES),
            ).fetchall()
            return [dict(r) for r in rows]

    def is_run_active(self, run_id: str) -> bool:
        run = self.get_run(run_id)
        return bool(run and run.get("status") in ACTIVE_STATUSES)

    def read_active_marker(self) -> dict[str, Any] | None:
        """Safely read and parse the active marker file (.adk/active_run.json), if present."""
        if not self.active_marker.is_file():
            return None
        try:
            data = json.loads(self.active_marker.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else None
        except Exception:
            return None

    def clear_active_run(self) -> None:
        if self.active_marker.exists():
            try:
                self.active_marker.unlink()
            except OSError:
                pass
