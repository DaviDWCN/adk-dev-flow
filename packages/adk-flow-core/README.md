---
type: OpsGuide
title: adk-flow-core
status: active
date: '2026-12-03'
stage: package
---

# adk-flow-core

Core state management and specification contracts for the adk-dev-flow deterministic AI development workflow.

This package is designed to be usable **standalone** by an agent or other tools, without needing the full adk-dev-flow pipeline.

## What it provides

- **StateStore**: SQLite-backed workflow state with CAS transitions
- **SpecContract**: Pydantic models for locked specifications + OKF serialization
- **Protocols**: Stable `StateStoreProtocol` and `SpecContractProtocol`

## Standalone usage by an agent

### 1. Install (editable or from path)

```bash
pip install -e packages/adk-flow-core
# or later: pip install adk-flow-core
```

### 2. Create / manage a run (StateStore)

```python
from pathlib import Path
from adk_flow_core import StateStore, RunStatus

repo = Path("/path/to/target/repo")
store = StateStore(repo)

run_id = "agent-run-001"
store.create_run(run_id, issue_iid=42, status="SPEC_DRAFTING")

# CAS transition
ok = store.transition_run(
    run_id,
    expected_statuses=["SPEC_DRAFTING"],
    new_status="SPEC_DESIGNED",
)
print("transitioned:", ok)

run = store.get_run(run_id)
print(run["status"])
```

### 3. Work with a SpecContract

```python
from adk_flow_core import SpecContract, AtomicTask

spec = SpecContract(
    title="Add Redis lock",
    summary="Implement a simple Redis distributed lock",
    allowed_paths=["src/lock"],
    acceptance_test_path="tests/test_lock.py",
    acceptance_test_code="def test_acquire():\n    assert True\n",
    tasks=[
        AtomicTask(
            id="T1",
            title="Implement lock",
            description="Write RedisLock",
            target_files=["src/lock/core.py"],
        )
    ],
)

# Serialize to OKF Markdown (can be written to .adk/specs/)
md = spec.to_okf_markdown()
print(md[:200])

# Later, reload from file or string
loaded = SpecContract.from_okf_markdown(md)
assert loaded.title == spec.title
```

### 5. Using helpers (recommended for agents)

```python
from adk_flow_core import StateStore, SpecContract, AtomicTask
from adk_flow_core.helpers import ensure_run, attach_spec, safe_transition

store = StateStore(Path("."))
run = ensure_run(store, "agent-002", issue_iid=10)

spec = SpecContract(...)  # as above
attach_spec(store, "agent-002", spec, lock=True)

# safe_transition returns False instead of raising on mismatch
ok = safe_transition(store, "agent-002", "SPEC_LOCKED", "RUNNING")
```

Helpers live in `adk_flow_core.helpers`.

```python
from adk_flow_core import StateStore, StateStoreProtocol, SpecContract, SpecContractProtocol

def agent_step(store: StateStoreProtocol, spec: SpecContractProtocol) -> None:
    # Agent only depends on the Protocol, not the concrete class
    run = store.get_run("agent-run-001")
    if run and run["status"] == "SPEC_DRAFTING":
        store.transition_run(
            "agent-run-001",
            expected_statuses=["SPEC_DRAFTING"],
            new_status="SPEC_LOCKED",
            spec_json=spec.model_dump_json() if hasattr(spec, "model_dump_json") else None,
        )
    print(spec.allowed_paths)
    print(spec.to_okf_markdown()[:100])

# Concrete instances satisfy the Protocols
store = StateStore(Path("."))
spec = SpecContract(...)  # as above
agent_step(store, spec)
```

## Interface contracts

See `protocols.py` for the formal Protocol definitions.

- `StateStoreProtocol`: create / transition / get / merge_prelock / log_attempt / list
- `SpecContractProtocol`: fields + `to_okf_markdown` / `from_okf_markdown`

## Relationship with other modules

- This package has **no dependency** on CodeGraph, CPG, Worktree, or Forge.
- Graph analysis (impact, skeletons, AST audit) lives separately and will be extracted as `adk-flow-graph`.
- See `docs/graph-flow.md` for the data boundary and how orchestrator combines the two.

- State is stored under `<repo>/.adk/workflow.db` (SQLite WAL).
- Always use `transition_run` for status changes when possible (CAS).
- SpecContract performs path and syntax validation on construction.
- The package has no dependency on the rest of adk-dev-flow (only pydantic + pyyaml).
