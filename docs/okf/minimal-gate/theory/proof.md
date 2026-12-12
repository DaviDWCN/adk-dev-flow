---
type: "Concept"
title: "证明边界"
description: "绿灯证明实现满足了已写成测试的设计，不证明设计本身是好的。"
status: "draft"
stale_after: "2027-03-12T00:00:00Z"
generated:
  by: "agent:grok"
  at: "2026-12-12T11:12:00Z"
sources:
  - resource: "https://github.com/DaviDWCN/adk-dev-flow/blob/main/docs/okf/acceptance-harness/index.md"
    title: "先前的厚方案，仅作背景，不是本理论"
    id: "prior-harness"
---

# 证明边界

全绿并且哈希与红记录一致，证明且只证明一件事：当前实现把验收测试所编码的行为，从失败做成了通过。

## 算证明的

- 某个行为 `id` 有红记录：实现改动前退出码非 0。
- 同一测试哈希下，后来的退出码为 0。
- 因此可以说：这次 Agent 的实现，把这个行为做出来了。

## 不算证明的

- 没有红记录的绿灯。测试可能在这次开发之前就已经通过。
- 设计里写了、但没有任何验收测试点名的句子。
- 设计本身是否值得做、是否写漏了行为。
- Agent 的自我说明、日志里的「已完成」。
- 远端是否已经合并。合并是全绿之后的另一步。
- Agent 自己新增的、不在 `acceptance_tests` 里的测试。

测试写得比设计窄，绿灯就只覆盖那一窄条。补证明的办法是先补测试并重新冻结，而不是在实现阶段改一句设计或放宽断言。
