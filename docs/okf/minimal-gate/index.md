---
type: KnowledgeIndex
title: "最简门禁"
description: "一条行为是否做完，只由它自己的红记录和随后的绿决定。安全门可以另停，但不能代替红记录。"
status: active
---

# 最简门禁

本包是后续实现要遵循的裁判规格。当前流水线还没有实现它，所以它现在不是运行时规则。信任级别为未核验。许可为 CC-BY-4.0。复审日是 2027-03-12。索引是当前入口，各理论页仍是 draft。

有两层，不要合成一句「实现是否正确」：

| 层 | 决定什么 | 不能做什么 |
|---|---|---|
| 行为裁判 | 被验收测试点名的行为有没有做完 | 规则只在 [TDD](theory/tdd.md) |
| 安全门 | lint、AST、影响面回归、变异、Critic 若还在，失败可以停止 | 不能把失败改成通过，也不能充当红记录 |

Forge 和合并在行为裁判的继续条件成立之后，是另一步。

规则只写在 [TDD](theory/tdd.md)。[门禁](theory/gate.md) 只写谁来执行，[顺序](theory/sequence.md) 只写人和 Agent 的步骤。这两篇不增加规则。

阅读顺序：

1. [理论](theory/statement.md)
2. [设计](theory/design.md)
3. [验收测试](theory/tests.md)
4. [TDD](theory/tdd.md)
5. [门禁](theory/gate.md)
6. [证明边界](theory/proof.md)
7. [顺序](theory/sequence.md)
