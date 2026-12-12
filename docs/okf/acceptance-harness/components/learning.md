---
type: Note
title: "学习回路"
description: "离线修改外壳。不能修改契约和判定器。"
status: "draft"
date: "2026-12-12"
stale_after: "2027-03-12T00:00:00Z"
generated:
  by: "agent:grok"
  at: "2026-12-12T09:19:00Z"
sources:
  - resource: "https://arxiv.org/pdf/2610.14224"
    title: "Harness2: Recursive Agent Harnessing for an Open World"
    id: "harness2"
---

# 学习回路

学习不在交付运行里面。一次交付的接受与否，到回执签发就结束。

## 步骤

对齐 Harness² 的 Propose–Probe–Compose，但加上这里已有的判定器。

1. **Propose。** 从一批已结束运行的决定账里提出一处外壳修改：提示词、工具说明、弱模型的压缩阈值，或前沿配置的运行说明。一次只提一类。
2. **Probe。** 用同一批冻结契约，在旧外壳和新外壳上各跑。契约和判定命令逐字相同。
3. **Compose。** 只保留探针对得上的修改：越权次数不升、接受率不降、花费不升过事先写明的阈值。对不上的丢掉。

没有判定器的任务不得用来宣称「变得更正确」。那种对比只能产生对话账里的观察，不能改外壳。

## 禁止

- 修改 `oracle_commands`、允许路径、禁止路径、预算上限的含义。
- 把评注或失败摘要自动写入下一轮的系统提示。人可以在冻结下一份契约时引用，那是人的动作。
- 在仍有运行使用旧外壳时，悄悄替换该运行的配置。外壳版本写进回执的 `proposer` 扩展字段 `harness_revision`。

## 留存

提案、探针运行的回执哈希、取舍理由，本身用 OKF 概念记下，状态从 `draft` 到 `stable` 必须有 `human:` 的 `verified`。没有人工核验的外壳修改不得进入默认配置。
