# 验收目标（可被评审的标准）

这里的文件是**"这次要达到什么"**，不是"发生了什么"。两者必须分开：

| 类别 | 放哪 | 可变性 |
| --- | --- | --- |
| 一次运行的记录 | `runs/<run_id>/`（**不入库**） | 不可变，`package_sha256` 钉住 |
| 验收目标 | 本目录 | 可编辑，随代码一起评审、被 diff |
| 判定结果 | 命令输出，不落盘 | 随时可重算，`is_evidence: false` |

## 为什么不能写进 run 目录

1. run 包有产物索引与 `package_sha256`，写进去就把它从"可复核的记录"变成"被改过的目录"。
2. 更要紧的是：**谁产生 run，谁就能写标准**。若标准在包内，agent 可以先跑完、看到超调 18%，
   再写一条 `overshoot <= 20`，然后判定 `pass`。数字是真的，合格线是照着结果画的。

## 命名与用法

文件名约定 `<experiment_id>.json`（与 run 记录的 `experiment_id` 相同），显式传给命令：

```powershell
pe-sim check-acceptance acceptance\demo_buck.json --run runs\demo-buck
pe-sim run-summary runs\demo-buck --spec acceptance\demo_buck.json
```

`spec.experiment_id` 与 run 不一致时，整份判定全部为 `unknown`（`spec_experiment_id_mismatch`），
**一条 `pass` 都不会给**。

## 格式与判定语义

见 `docs/73_acceptance_targets_v1.md`。要点：

- 顶层是**封闭键集**，拼错键会被拒绝（不会静默忽略）。
- 三态 `pass` / `fail` / `unknown`；`unknown` **永不**升级为 `pass`。
- 退出码 `0` = pass、`1` = fail、`3` = unknown、`2` = 输入被拒绝。`unknown` 不是 0，
  所以 `&&` 链不会把它当成功。
- 声明了 `analysis.kind` 而这次 run 答不了（例如要 AC 小信号却给一个时域包），整体至多
  `unknown`——即使所有数字都达标。

## 本目录当前没有放任何具体标准

故意的。标准是对**某个具体设计**的承诺，写下一个通用的、能自动通过的样例，会让"通过"
变成形式。真实标准应当由设计者在跑之前写、在评审时改。
