# 控制器评审签收（v1）：签的是一段摘要，不是一个名字

**状态**：流程契约。本文定义内置控制器源码的人工签收如何记录、如何被读取，以及它
**不能**证明什么。它不改变任何数值行为，也不产生物理结论。

对应遗留项：`docs/72` §11 第 1 条（D1 的剩余部分）。

## 1. 为什么签收必须绑定摘要

在此之前，`reviewed_identities.json` 的 `controller_module` 只有一个
`implementation_sha256` 和一个 `reviewed: true/false`。这留下两个漏洞：

1. **批准会被继承。** 维护者修改控制器源码后重算基线、覆盖
   `implementation_sha256`——这是常规维护动作——`reviewed: true` 会原样保留，
   于是上一位评审人的批准自动延伸到他没有看过的代码上。
2. **批准没有对象。** `reviewed: true` 不写"签的是哪一个摘要"，读者无法判断这份
   批准是否仍然对应检出里的代码。

所以签收记录里存**两个**摘要，各自回答一个问题：

| 键 | 谁写 | 回答的问题 |
| --- | --- | --- |
| `implementation_sha256` | 机器 | 上次记录基线时，源码是什么 |
| `review.digest` | 人 | 评审人实际看过、并愿意为之负责的源码是什么 |

`status` 只有在**两者相等、且等于当前检出**时才是 `reviewed`。重算基线而不同时
重签，状态必然落到 `review_stale`——这不是错误，是设计：一个人只能为一段具体的
代码签字。

## 2. 记录形状

```json
"controller_module": {
  "solve_path": [
    "controllers.py",
    "builtin_controllers.py",
    "controller_registry.py"
  ],
  "implementation_sha256": "<64 hex>",
  "recorded_at": "2026-11-30",
  "recorded_by": "automated baseline, not a review",
  "review": {
    "reviewed": true,
    "digest": "<64 hex>",
    "reviewer": "project maintainer",
    "reviewed_at": "YYYY-MM-DD",
    "scope": ["type2", "type3", "biquad"],
    "acceptance_ids": ["controller-registry-v1"],
    "basis": "一句话说明评审做了什么"
  },
  "note": "叙述这段基线覆盖什么、不覆盖什么"
}
```

规则：

- `review` 是**封闭键集**：`reviewed` / `digest` / `reviewer` / `reviewed_at` /
  `scope` / `acceptance_ids` / `basis`（`identity.CONTROLLER_REVIEW_KEYS`）。
- `note` 不属于 `review`：它描述的是**基线**，不是评审。
- `scope` 必须**恰好**等于摘要能覆盖的控制器集合 `["type2", "type3", "biquad"]`。
  子集与超集都不接受（见 §3、§4）。
- 顶层不再保留 `reviewed` / `reviewer` / `reviewed_at` / `acceptance_ids`：同一件事存
  两份，其中一份迟早会被读错。旧版的扁平写法仍被读取（它只可能签过模块摘要，因此
  等价于 `scope` = 覆盖集合），但新记录一律用 `review`。

## 3. `pi` 与 `pid` 不在摘要里（重要）

`CONTROLLER_SOLVE_PATH` 只有三个文件：`controllers.py`（`DiscreteCompensator`、Type II、
Type III、Biquad 的算术）、`builtin_controllers.py`（注册与配置键集）、
`controller_registry.py`（解析）。

`pi` 与 `pid` 的**算术**在 `runtime.FakePIController` 里，而 `runtime.py` 是冻结的
运行循环，**不在**这个摘要中。后果很具体：

- 修改 `FakePIController` 的积分限幅会改变 `pi`/`pid` 的输出，而控制器摘要**不变**；
- 因此这个摘要不能为 `pi`/`pid` 的算术背书，签收 `scope` 也不得包含它们。

能签的只有它们的**注册与配置键面**（在 `builtin_controllers.py` 里），而那是整个
模块摘要的一部分，无法单独签名。这就是为什么 `scope` 只能列三个补偿器。

这条边界是**声明**，不是遗漏，并且由机器检查：

- `identity.CONTROLLER_COVERED_IDS` / `CONTROLLER_WIRING_ONLY_IDS` 分开列出两侧；
- `tests/test_controller_signoff.py` 用注册表 + `inspect.getsourcefile` 验证
  "覆盖集合里的类确实定义在 solve path 里、仅注册集合里的类确实定义在 solve path 外"，
  并且注册表新增或删除控制器时会失败；
- 签名里写了 `pi` 或 `pid` → 状态 `review_scope_invalid`，永远不会读成 `reviewed`。

把 `runtime.py` 加进摘要可以消除这个缺口，但代价是任何一次运行循环改动都会触发
"控制器源码漂移"，而摘要会因此回答"运行循环变了吗"——那正是
`docs/38` 反对的那种"用宽泛的摘要冒充精确的结论"。所以选择声明边界。

## 4. 状态词

| 状态 | 含义 | 是批准吗 |
| --- | --- | --- |
| `not_pinned` | pin 里没有控制器段，无从比对 | 否 |
| `drift` | 源码已偏离基线（有人在基线之后改了代码） | 否 |
| `review_scope_invalid` | 有签名，但签的控制器集合摘要覆盖不到 | 否 |
| `review_stale` | 有签名，但签的是另一个摘要（含"签了但没有摘要"） | 否 |
| `baseline_only` | 与基线一致，但无人签收 | 否 |
| `reviewed` | 与基线一致，且有人在这个摘要上签收 | 是 |

判定顺序即上表顺序：先问"有没有基线"，再问"基线是否仍然成立"，再问"签名是否
覆盖得了"，最后才问"签的是不是这一段"。

## 5. 评审材料包：签收人实际要读什么

**代码**（三个文件，摘要覆盖它们全部）：

| 文件 | 内容 |
| --- | --- |
| `src/pe_sim/controllers.py` | `DiscreteCompensator`（一阶到三阶显式差分方程、输出饱和、快照/恢复）、`Type2Controller`、`Type3Controller`、`BiquadController`、Tustin 归一化 |
| `src/pe_sim/builtin_controllers.py` | 五个内置 id 的工厂、配置键集、`FakePIController` 的绑定 |
| `src/pe_sim/controller_registry.py` | id 语法校验、键集校验、重复注册拒绝 |

**要回答的问题**（每条都应能在代码里指出位置）：

1. `DiscreteCompensator.observe` 是否**只**执行声明的差分方程，有没有隐藏积分器或
   额外状态？
2. Tustin 映射的零点/极点展开与 `a0` 归一化，是否与 `docs/adr/0007` 给出的
   Type II / Type III 传递函数一致？
3. 输出饱和时，延迟线里存的是**施加的（限幅后）值**而不是请求值吗？
4. 快照恢复是否只接受同一控制律的状态，跨律恢复是否被拒绝？
5. 注册表是否在构造控制器之前就拒绝未知 id 与未知配置键（fail closed）？

**证据**（不需要重新推导，但要确认它们仍然通过）：

| 依据 | 位置 | 提供什么 |
| --- | --- | --- |
| `controller-registry-v1` | `tests/test_controller_registry.py` | Type II/III 系数对照独立 Tustin 映射；Biquad 对照独立差分方程十步；低于 Nyquist 的数字增益跟随连续设计；饱和后恢复；快照往返十个输出一致；跨律恢复被拒；CLI 运行并记录系数 |
| `controller-wiring-v1` | `tests/test_pi_controller.py`、`tests/test_pid_controller.py` | `pi`/`pid` 的积分累积、限幅抗饱和与键集（**只覆盖算术之外的接线与配置面**） |
| `adr-0007-controller-registry` | `docs/adr/0007-controller-registry-and-compensators.md` | 设计决定：注册而非枚举、一个显式差分方程、系数写入身份 |

## 6. 如何记录

**没有写入命令，这是刻意的。** `identity.register_solve_path` 的文档已经写明：
"pin 是评审决定，属于版本控制"。一个 `pe-sim sign-off-controllers` 会提供一条
自我批准路径——任何能运行命令的进程都能把 `reviewed` 改成 `true`，而这个项目
恰好反对"机器替人做判断"。

流程：

1. 按 §5 读代码、确认五条证据通过；
2. 运行 `pe-sim controller-baseline`，抄下 `digest`；
3. 手工编辑 `src/pe_sim/reviewed_identities.json` 的 `controller_module.review`：
   `reviewed: true`、`digest` 抄第 2 步的值、`reviewer`、`reviewed_at`、`scope`、
   `acceptance_ids`、`basis`；
4. `git diff` 里必须同时看到**评审记录**和**一段可复核的说明**；
5. 运行 `pe-sim controller-baseline`，状态应为 `reviewed`，`missing_for_signoff` 为空。

## 7. 如何读取

```
pe-sim controller-baseline [--json]
```

人类可读输出的第一行是 `status:`、`digest:`、`baseline:`、`files:`、`coverage:`，
其后只有在**未**签收时才出现的 `review:` / `missing:` 行。`--json` 输出
`pe-sim.controller-baseline.v1`，`is_evidence` 恒为 `false`。

`pe-sim run-summary <run>` 的 `controller` 段同时给出：

- `declared_hash`：这个 run 记录的控制器**配置身份**（类 + 参数），不含源码；
- `code.digest` / `code.baseline_sha256` / `code.reviewed_digest`：当前检出、基线、
  签名各自的摘要；
- `code.reviewed_at` / `code.reviewer` / `code.review_scope` / `code.covered_ids`；
- `reviewed` 与 `reason`：一张运行包的读数。

## 8. 它不能证明什么

- **不能回溯旧 run。** run 包里没有控制器源码摘要，所以任何比对都无法回答"这次运行
  是哪一版控制器产生的"。它只回答"当前检出与写下的值是否一致"。
- **不能替代 Git 复核。** 一个可写进程可以同时改代码和 pin（`docs/57` §3 N5）。
  pin 让改动在 Git 里可见，这就是它的全部作用。
- **不分控制器。** 摘要是模块级的：改了 `type3` 会让三个补偿器一起漂移。按 id 分别
  报会声称一种这个边界并不具备的精度。
- **不覆盖 `pi`/`pid` 的算术**（§3）。

## 9. 交付记录（2026-12-01）

| 项 | 状态 |
| --- | --- |
| 签名绑定摘要（`review.digest` + `review_stale`） | 已交付，`tests/test_controller_signoff.py` |
| 覆盖边界（`pi`/`pid` 声明为仅注册） | 已交付，注册表守卫测试 |
| 只读命令 `controller-baseline` | 已交付（`pe-sim.controller-baseline.v1`，已登记 `docs/68`） |
| `run-summary` 区分 `review_stale` / `review_scope_invalid` | 已交付 |
| pin 迁移到嵌套 `review` 形状 | 已交付（仍为 `reviewed: false`） |
| **人工签收** | **未完成**：`reviewed` 仍是 `false`，`missing_for_signoff` 列出六个待填字段 |

当前基线摘要：`c61d40dc2ef909fbc52312dc8c833a3b35c23224692b7344b7727fc2175b8006`。

**关于"未完成"的决定**（2026-12-01）：签收需要一个人读过 §5 的三个文件并为其算术负责。
执行本轮工作的不是那个人，所以**没有**把 `reviewed` 改成 `true`。把 `reviewed: true`
写进 pin 是这条链上唯一无法由机器推导的动作——它一旦被代理填写，本文件 §1 描述的
两个漏洞就会以最直接的方式重现。

因此本轮交付的是"让签收变便宜"，不是"代替签收"：

1. 摘要已经算好、写进 pin，并被 `tests/test_controller_signoff.py` 钉住；
2. 待填字段被机器列出（`missing_for_signoff`），填错范围会被拒绝
   （`review_scope_invalid`），填的摘要对不上会被拒绝（`review_stale`）；
3. 签完之后 `controller-baseline` 会直接显示 `reviewed`，无需再改代码。

所有者补齐 `review` 的六个字段（其中 `reviewed` 由 `false` 改为 `true`）即可关闭此项。

## 10. formal 门禁评估（结论：暂不实施）

目标：让 `formal_comparison` 拒绝 `drift` / `baseline_only` / `review_stale` 的控制器。

**为什么现在不做**：

1. **会造成立即的全链路不可用。** `scripts/generate_formal_demos.py` 要求生成物
   `run_mode == "formal_comparison"`，`scripts/release_check.ps1` 同样要求存在这样的
   包；`docs/29` 的本地发布检查也跑正式模式。在没有人签收之前开启门禁，发布链会
   在第一步就停住——那个后果比"未评审"本身更大。
2. **改的是冻结面。** 判定点有两个：`runtime._require_formal_evidence`（第 1746 行）
   与 `runtime._derive_evidence_level`（第 1559 行）。两者都在 `runtime.py` 里，
   改动需要所有者批准，并且要先处理既有正式场景测试的预期（9 处显式构造
   `formal_comparison` 的调用点，分布在 7 个测试文件）。
3. **会顺带禁掉第三方控制器。** pin 里没有按控制器 id 的条目，第三方控制器永远落在
   "未评审"上。在做出按 id 的 pin 形状之前，门禁等于"禁止第三方控制器进正式比较"，
   那是一个比控制器签收大得多的决定。

**开启的前置条件**（按顺序）：

1. 本文件的签收记录落到 `reviewed`；
2. 决定第三方控制器在正式模式下的处置（按 id pin，或显式豁免通道）；
3. 所有者批准修改 `runtime.py` 的两处判定；
4. 同期更新 `scripts/generate_formal_demos.py` / `release_check.ps1` 的失败文案，
   让"未评审控制器"成为一条可执行的提示，而不是一条无法完成的发布检查。
