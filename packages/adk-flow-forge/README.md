---
type: OpsGuide
title: adk-flow-forge
status: active
date: '2026-12-03'
stage: package
---

# adk-flow-forge

GitHub and GitLab client for adk-dev-flow. Usable without the pipeline.

No dependency on `adk-flow-core`, `adk-flow-graph`, or `adk-flow-sandbox`.

GitHub calls use `httpx`. GitLab calls import `python-gitlab` only when a GitLab client actually talks to the API (`pip install 'adk-flow-forge[gitlab]'`).

## Usage

```python
from adk_flow_forge import NullGitForge, GitForgeProtocol, get_git_forge, parse_repo_from_remote

forge: GitForgeProtocol = get_git_forge()
print(forge.platform_name, forge.enabled)

owner_repo = parse_repo_from_remote("git@github.com:octocat/Hello-World.git")
offline = NullGitForge()
issue = offline.create_issue("spike", "local only")
```

`BaseGitForge`, `GitHubClient`, and `GitLabClient` satisfy `GitForgeProtocol`.

The main package re-exports these names from `adk_dev_flow.forge_client` and `adk_dev_flow.gitlab_client`.
