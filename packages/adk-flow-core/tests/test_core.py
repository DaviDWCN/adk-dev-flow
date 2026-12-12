"""Tests for adk-flow-core."""

from __future__ import annotations

import json
import sqlite3
import threading
import time
from pathlib import Path

import pytest

from adk_flow_core import (
    AtomicTask,
    SpecContract,
    StateStore,
    StateStoreProtocol,
    is_valid_transition,
)
from adk_flow_core.helpers import ensure_run, safe_transition, attach_spec


@pytest.fixture
def tmp_repo(tmp_path: Path) -> Path:
    return tmp_path


def test_create_and_get_run(tmp_repo: Path) -> None:
    store = StateStore(tmp_repo)
    store.create_run("r1", issue_iid=7, status="SPEC_DRAFTING")
    run = store.get_run("r1")
    assert run is not None
    assert run["status"] == "SPEC_DRAFTING"
    assert run["issue_iid"] == 7


def test_cas_transition(tmp_repo: Path) -> None:
    store = StateStore(tmp_repo)
    store.create_run("r1")
    ok = store.transition_run(
        "r1",
        expected_statuses=["SPEC_DRAFTING"],
        new_status="SPEC_DESIGNED",
    )
    assert ok is True
    assert store.get_run("r1")["status"] == "SPEC_DESIGNED"

    # Wrong expected status fails
    ok2 = store.transition_run(
        "r1",
        expected_statuses=["SPEC_DRAFTING"],
        new_status="SPEC_LOCKED",
    )
    assert ok2 is False
    assert store.get_run("r1")["status"] == "SPEC_DESIGNED"


def test_invalid_transition_matrix(tmp_repo: Path) -> None:
    store = StateStore(tmp_repo)
    store.create_run("r1")
    with pytest.raises(ValueError):
        store.transition_run(
            "r1",
            expected_statuses=["SPEC_DRAFTING"],
            new_status="MR_READY",
            enforce_matrix=True,
        )


def test_is_valid_transition() -> None:
    assert is_valid_transition("SPEC_DRAFTING", "SPEC_DESIGNED") is True
    assert is_valid_transition("SPEC_DRAFTING", "MR_READY") is False
    assert is_valid_transition("SPEC_LOCKED", "SPEC_LOCKED") is True


def test_prelock_merge(tmp_repo: Path) -> None:
    store = StateStore(tmp_repo)
    store.create_run("r1")
    data = store.merge_prelock_data("r1", impact_analysis={"files": ["a.py"]}, red_evidence={"exit_code": 1})
    assert "impact_analysis" in data
    again = store.get_prelock_data("r1")
    assert again["red_evidence"]["exit_code"] == 1


def test_spec_contract_roundtrip() -> None:
    spec = SpecContract(
        title="test feature",
        summary="A test",
        allowed_paths=["src"],
        acceptance_test_path="tests/test_x.py",
        acceptance_test_code="def test_ok():\n    assert True\n",
        tasks=[
            AtomicTask(
                id="T1",
                title="do thing",
                description="implement",
                target_files=["src/foo.py"],
            )
        ],
    )
    md = spec.to_okf_markdown()
    assert "type: DevSpec" in md
    loaded = SpecContract.from_okf_markdown(md)
    assert loaded.title == spec.title
    assert loaded.acceptance_test_path == "tests/test_x.py"


def test_spec_contract_rejects_bad_path() -> None:
    with pytest.raises(ValueError):
        SpecContract(
            title="bad",
            summary="bad",
            allowed_paths=["../outside"],
            acceptance_test_path="tests/t.py",
            acceptance_test_code="def t():\n    pass\n",
            tasks=[AtomicTask(id="T1", title="t", description="d", target_files=["src/a.py"])],
        )


def test_helpers_ensure_and_attach(tmp_repo: Path) -> None:
    store = StateStore(tmp_repo)
    run = ensure_run(store, "agent-1", issue_iid=99)
    assert run["status"] == "SPEC_DRAFTING"

    spec = SpecContract(
        title="helper test",
        summary="via helper",
        allowed_paths=["src"],
        acceptance_test_path="tests/test_h.py",
        acceptance_test_code="def test_h():\n    assert 1\n",
        tasks=[AtomicTask(id="T1", title="t", description="d", target_files=["src/b.py"])],
    )
    ok = attach_spec(store, "agent-1", spec, lock=True)
    assert ok is True
    updated = store.get_run("agent-1")
    assert updated["status"] == "SPEC_LOCKED"
    assert updated["spec_json"] is not None
    data = json.loads(updated["spec_json"])
    assert data["title"] == "helper test"


def test_protocol_isinstance(tmp_repo: Path) -> None:
    store = StateStore(tmp_repo)
    assert isinstance(store, StateStoreProtocol)


def test_blind_update_cannot_leave_closed_status(tmp_repo: Path) -> None:
    """A late UPDATE must not resurrect ABORTED or rewrite MR_READY."""
    store = StateStore(tmp_repo)
    store.create_run("aborted")
    assert store.transition_run(
        "aborted",
        expected_statuses=["SPEC_DRAFTING"],
        new_status="ABORTED",
        enforce_matrix=True,
    )
    store.update_run("aborted", status="ESCALATED", last_error_log="late writer")
    aborted = store.get_run("aborted")
    assert aborted["status"] == "ABORTED"
    assert aborted["last_error_log"] == "late writer"

    store.create_run("ready")
    store.update_run("ready", status="VERIFYING")
    assert store.transition_run(
        "ready",
        expected_statuses=["VERIFYING"],
        new_status="MR_READY",
        enforce_matrix=True,
    )
    store.update_run("ready", status="ESCALATED", last_error_log="after publish")
    ready = store.get_run("ready")
    assert ready["status"] == "MR_READY"
    assert ready["last_error_log"] == "after publish"

    store.create_run("open")
    store.update_run("open", status="RUNNING")
    assert store.get_run("open")["status"] == "RUNNING"


def test_update_run_keeps_abort_committed_while_its_write_waits(tmp_repo: Path) -> None:
    """The closed-status guard is the UPDATE itself, not a SELECT before it.

    Another connection holds ABORTED uncommitted. The late writer blocks on
    that lock, then runs. A prior SELECT would still have seen VERIFYING and
    the following UPDATE would reopen the run.
    """
    store = StateStore(tmp_repo)
    store.create_run("race")
    store.update_run("race", status="VERIFYING")

    holding = threading.Event()
    release = threading.Event()

    def hold_abort() -> None:
        conn = sqlite3.connect(store.db_path, timeout=10)
        try:
            conn.execute("PRAGMA busy_timeout=5000;")
            conn.execute("BEGIN IMMEDIATE")
            conn.execute("UPDATE runs SET status = 'ABORTED' WHERE run_id = 'race'")
            holding.set()
            assert release.wait(5), "late writer did not arrive"
            conn.commit()
        finally:
            conn.close()

    holder = threading.Thread(target=hold_abort)
    holder.start()
    assert holding.wait(5)

    errors: list[BaseException] = []

    def late_write() -> None:
        try:
            store.update_run("race", status="ESCALATED", last_error_log="late writer")
        except BaseException as exc:
            errors.append(exc)

    writer = threading.Thread(target=late_write)
    writer.start()
    time.sleep(0.3)
    release.set()
    writer.join(5)
    holder.join(5)

    assert not writer.is_alive()
    assert not holder.is_alive()
    assert errors == []
    row = store.get_run("race")
    assert row["status"] == "ABORTED"
    assert row["last_error_log"] == "late writer"


# --- status.transition logging (issue #14) ---------------------------------


def test_transition_logs_cas_ok_with_caller(tmp_path: Path, caplog) -> None:
    import logging

    store = StateStore(tmp_path)
    store.create_run("log1")
    with caplog.at_level(logging.INFO, logger="adk_flow.core.state_store"):
        ok = store.transition_run(
            "log1", expected_statuses=("SPEC_DRAFTING",), new_status="SPEC_LOCKED"
        )
    assert ok is True
    data = caplog.records[-1].__dict__["data"]
    assert data["from_status"] == "SPEC_DRAFTING"
    assert data["to_status"] == "SPEC_LOCKED"
    assert data["cas_ok"] is True
    assert data["enforce_matrix"] is False
    assert data["caller"] != "?"


def test_cas_miss_logs_warning(tmp_path: Path, caplog) -> None:
    import logging

    store = StateStore(tmp_path)
    store.create_run("log2")
    store.transition_run("log2", expected_statuses=("SPEC_DRAFTING",), new_status="SPEC_LOCKED")
    with caplog.at_level(logging.WARNING, logger="adk_flow.core.state_store"):
        ok = store.transition_run(
            "log2", expected_statuses=("SPEC_DRAFTING",), new_status="RUNNING"
        )
    assert ok is False
    record = caplog.records[-1]
    assert record.levelno == logging.WARNING
    assert record.__dict__["data"]["cas_ok"] is False


def test_update_run_status_logged(tmp_path: Path, caplog) -> None:
    import logging

    store = StateStore(tmp_path)
    store.create_run("log3")
    with caplog.at_level(logging.INFO, logger="adk_flow.core.state_store"):
        store.update_run("log3", status="SPEC_DESIGNED")
    data = caplog.records[-1].__dict__["data"]
    assert data["from_status"] == "SPEC_DRAFTING"
    assert data["to_status"] == "SPEC_DESIGNED"


def test_plain_update_run_not_logged(tmp_path: Path, caplog) -> None:
    import logging

    store = StateStore(tmp_path)
    store.create_run("log4")
    with caplog.at_level(logging.INFO, logger="adk_flow.core.state_store"):
        store.update_run("log4", branch="adk/x")
    assert caplog.records == []


def test_apply_is_the_status_write_and_forge_pending_is_retryable(tmp_repo: Path) -> None:
    from adk_flow_core.state_store import ACTIVE_STATUSES, IN_FLIGHT_STATUSES, StatusCommand

    store = StateStore(tmp_repo)
    store.create_run("forge-1")
    assert store.apply(
        StatusCommand(
            run_id="forge-1",
            expected_statuses=("SPEC_DRAFTING",),
            new_status="SPEC_LOCKED",
        )
    )
    store.update_run("forge-1", status="REVIEWING")
    assert store.apply(
        StatusCommand(
            run_id="forge-1",
            expected_statuses=("REVIEWING",),
            new_status="FORGE_PENDING",
            fields={"head_sha": "abc123", "last_error_log": "push pending"},
        )
    )
    run = store.get_run("forge-1")
    assert run is not None
    assert run["status"] == "FORGE_PENDING"
    assert run["head_sha"] == "abc123"
    assert "FORGE_PENDING" in ACTIVE_STATUSES
    assert "FORGE_PENDING" not in IN_FLIGHT_STATUSES
    assert store.active_marker.is_file()
    assert store.recover_orphaned_runs() == []
    assert store.get_run("forge-1")["status"] == "FORGE_PENDING"
    with pytest.raises(ValueError):
        store.apply(
            StatusCommand(
                run_id="forge-1",
                expected_statuses=("FORGE_PENDING",),
                new_status="RUNNING",
            )
        )
