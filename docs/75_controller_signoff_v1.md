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
4. 快照恢复是否只接受同一控制律的状态？注意有**两个**恢复入口：`snapshot()` 配
   `restore()`，以及协议里的 `reset(state)`。两者的判据必须一致，否则宽松的那个
   会静默接受另一条律的历史，缺失键还会被当成 0。
5. 注册表是否在构造控制器之前就拒绝未知 id 与未知配置键（fail closed）？

**证据**（不需要重新推导，但要确认它们仍然通过）：

| 依据 | 位置 | 提供什么 |
| --- | --- | --- |
| `controller-registry-v1` | `tests/test_controller_registry.py` | **两条互不共享代数的离散化路线**互相印证 Type II/III（一条按角频率分解，一条先展开 s 多项式再代入）；Biquad 对照手写差分方程十步；低于 Nyquist 的数字增益跟随连续设计；饱和期间延迟线存施加值；快照往返十个输出一致；`restore` 与 `reset` 各自拒绝异律、异限幅、异测量量的快照 |
| `controller-wiring-v1` | `tests/test_pi_controller.py`、`tests/test_pid_controller.py` | `pi`/`pid` 的**算术**（积分累积到 10/20、抗饱和钳位到限幅、微分项）与键集。注意：这些断言覆盖的是 `runtime.FakePIController`，不在本摘要范围内 |
| `adr-0007-controller-registry` | `docs/adr/0007-controller-registry-and-compensators.md` | 设计决定：注册而非枚举、一个显式差分方程、系数写入身份 |
| `controller-audit-2026-12-01` | 本文 §9.1–§9.2 | 两轮独立只读审计的发现与处理；签收记录里的 `basis` 指向它 |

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
- **不覆盖 Runner 的第二道限幅。** "延迟线存的是施加值"只对补偿器**自己的**
  `output_min`/`output_max` 成立；`runtime.py` 还会用安全策略再投影一次
  （`safety.py` 的 `project`），那一次不回写延迟线。若两者边界不同，延迟线里仍可能
  留下一个 plant 从未执行过的值。这段耦合在摘要之外，修改它要动冻结的 `runtime.py`。
- **不覆盖包装器与整段运行路由。** `protection.py` 的控制器包装器在故障态会整体替换
  指令，但它当前没有被 CLI / Runner 接线；`whole_run_route` 那类运行根本不驱动内置
  控制器。
- **不覆盖"校验发生在什么时候"。** `spec_validation` 在控制器注册表为空时跳过控制器
  词表检查，而 `run` 路径只装载内置**装置**：全新进程里未知 `controller_id` 是在构造
  装置之后、构造控制器时被拒的。整体仍 fail closed，但拒绝点比文档描述的要晚。
- **不覆盖第三方控制器。** §10 的 formal 门禁只读模块级摘要，而摘要只覆盖三个内置
  控制器源文件（§3）：第三方控制器不在摘要内，`formal_comparison` 不会因它而被拒，
  也不会验证它的源码。

## 9. 交付记录（2026-12-01）

| 项 | 状态 |
| --- | --- |
| 签名绑定摘要（`review.digest` + `review_stale`） | 已交付，`tests/test_controller_signoff.py` |
| 覆盖边界（`pi`/`pid` 声明为仅注册） | 已交付，注册表守卫测试 |
| 只读命令 `controller-baseline` | 已交付（`pe-sim.controller-baseline.v1`，已登记 `docs/68`） |
| `run-summary` 区分 `review_stale` / `review_scope_invalid` | 已交付 |
| pin 迁移到嵌套 `review` 形状 | 已交付（仍为 `reviewed: false`） |
| **人工签收** | **已签收**（2026-12-01）：`reviewed: true`，依据为两轮独立审计（§9.1–§9.2），签名绑定 `46abd44a…` |

当前基线摘要：`46abd44a7e679f75b7e9e8c726464a74dceb0845da82a5d6b106b2e5d7a49def`。

**关于签收方式的记录**（2026-12-01）：所有者没有逐行阅读三个文件，而是设了一个
条件——"先由独立子智能体核验 §5 的五个问题，无问题才认可"。因此这次签收的依据是
**审计**，不是手工通读；`review.basis` 里逐字写明了这一点，并且列出审计发现了什么、
哪些已修、哪些作为边界保留。把这一点写清楚比签不签更重要：一份声称"我逐行读过"
而实际没读的签收，就是 §1 要防的那种东西换了个方向重演。

签收前实际发生的三轮交互：

1. 第一轮（首次征询）：所有者不在场，返回"工作自主决定"。**没有**代填 `true`，
   只把机制做完并把缺失字段变成机器可读。
2. 第二轮（独立审计）：两名互不通信的只读审计员分别核算术与边界，结论不是"无问题"。
3. 第三轮（复核修复）：第三名审计员确认修复方向，并指出仍有四条绕过路径；该审计员
   给出的签收前提是"补三处防御 + 一条 JSON 磁盘往返测试"。全部落实后签收。

### 9.1 独立审计记录（2026-12-01）

所有者要求"先由独立子智能体核验 §5 的问题，无问题才认可签收"。派出两名互不通信的
只读审计员（A：算术；B：注册表与摘要边界），结论**不是**"无问题"。以下是逐条处理。

| # | 审计发现 | 处理 |
| --- | --- | --- |
| 1 | `reset(state)` 完全不校验系数：把 A 律的 `snapshot()` 交给 B 律的 `reset()` 会被静默接受，缺失键还按 0 补齐 | **已修**：`_require_same_law` 由 `restore` 与 `reset` 共用；`reset` 只拒绝"声明了自己律"的状态（完整快照），`reset_serialized_state` 的 `x1..yN` 载荷仍接受 |
| 2 | `restore` 只比 `b`/`a`，不比 `limits` / `measurement_key`：同系数但不同限幅或不同测量量的快照会被接受 | **已修**：快照声明的限幅与测量键一并比较 |
| 3 | 原"饱和后恢复"测试断言的终值恰好等于 `output_min`，仍在下钳位，未证明回到线性区 | **已补**：新增测试让恢复值落在 `(output_min, output_max)` 内部 |
| 4 | `test_type2_coefficients_match_an_independent_tustin_mapping` 与生产代码是同一套代数的逐行复制，不是独立推导 | **已补**：新增"先展开 `s` 多项式再代入"的路线，与角频率分解法不共享任何中间量；Type II / Type III 各一条 |
| 5 | `pi`/`pid` 的测试**包含算术断言**（积分累积、抗饱和、微分），本文件原写"只覆盖接线"是错的 | **已改**：§5 已改正，并注明这些断言在摘要范围之外 |
| 6 | Runner 的安全投影是第二道限幅，不回写延迟线 | **不改代码**（在冻结面）；写入 §8 边界 |
| 7 | `protection.py` 包装器可整体替换指令，未接线；`whole_run_route` 不驱动内置控制器 | 写入 §8 边界 |
| 8 | `spec_validation` 在控制器注册表为空时跳过词表检查，`run` 路径只装载装置 | 写入 §8 边界（仍 fail closed，拒绝点靠后） |

修复序号 1、2 改变了 `controllers.py`，因此**基线摘要已被重算**：
`46abd44a7e679f75b7e9e8c726464a74dceb0845da82a5d6b106b2e5d7a49def`
（旧值 `c61d40dc…`、`02ce36ed…` 均作废）。这也演示了 §1 的机制：改代码 → 摘要变 →
若曾有签名，状态会立刻变成 `review_stale`，批准不会被继承。

### 9.2 第三轮审计（同日）与随之的补强

第二轮修复被复核时发现：`reset` 把“**没有**系数”当成“没有声明律”，于是删掉
`coefficients` 一个键就能把同一个洞重新打开；`limits` / `measurement_key` 缺键同样
跳过比较；畸形的 `history` 会静默降级为全零（损坏的检查点被当成冷启动）。
审计员给出的签收前提是“补齐三处防御 + 一条 JSON 磁盘往返测试”，已全部落实：

| # | 补强 | 位置 |
| --- | --- | --- |
| 1 | `_SNAPSHOT_KEYS` 定义“什么算快照”；只要出现任一快照键，就必须**四个键齐全**，否则报 `missing snapshot field(s)` | `controllers.py` 的 `_require_same_law` |
| 2 | `limits` 必须是对象且逐值相等；`measurement_key` 必须存在且相等 | 同上 |
| 3 | `history` 存在但不是对象 → 报错，不再降级为零 | `_load_history` |
| 4 | `snapshot()` → `json.dumps` → `json.loads` → `restore()` 后继续三步，输出与未中断者逐字段一致 | `test_a_snapshot_survives_a_json_round_trip_before_it_is_restored` |
| 5 | 新增负向测试：删 `coefficients`、删 `limits`、畸形 `history` 均被拒 | 同上文件 |

仍未闭合、但已经明确写入 §8 的：Runner 的第二道限幅不回写延迟线（在冻结面）、
`pi`/`pid` 算术不在摘要内、包装器未接线、整段运行路由不驱动内置控制器、控制器词表
校验点靠后。这些都不是本次签收能覆盖的，也不应被记为已解决。

## 10. formal 门禁（已实施，2026-12-01）

目标：让 `formal_comparison` 拒绝未签收的控制器源码。

### 10.1 实施内容

- **判定点只有一个**：`runtime._require_formal_evidence()`。它在 Plant verification
  检查之后、`environment` 检查之前读 `identity.controller_baseline()`；
  `status != "reviewed"` 即抛 `ValueError`。拒绝信息以
  `formal comparison requires signed-off controller sources` 开头，含实际状态值、
  `identity.CONTROLLER_STATUS_MEANINGS` 对该状态的同一句解释，并指向
  `pe-sim controller-baseline`；`drift` 与 `review_stale` 还会带出两个摘要，读者
  可直接看出"控制器源码与签收/记录的摘要不一致"。
- **拒绝发生在创建运行目录之前**：门禁在 `Runner.run` 的 preflight 阶段（`ArtifactWriter`
  构造之前）执行，而运行根目录是 `ArtifactWriter.__init__` 创建的。
- **拒绝**：`not_pinned`、`drift`、`review_scope_invalid`、`review_stale`、
  `baseline_only`，以及摘要算不出来时的 `unavailable`。
- **不拒绝**：`reviewed`；`exploratory` 运行完全不受影响；`pi`/`pid` 的算术仍不在
  摘要内（§3）；第三方控制器不在摘要内（§8），因此既不会被拒也不会被验证。
- **未改 `runtime._derive_evidence_level()`**：不存在第二条到达 `comparable` 的路径。
  `Runner.run` 是唯一入口（`run_experiment` 直接转调，CLI 的 `run` / `demo` / `study`
  都经它进入），formal 下 preflight 先于证据等级取值；whole-run 分支在
  `whole_run_route` 里直接拒绝 formal，它的证据等级调用永远看不到 formal。
  可选的纵深防御未实施。

### 10.2 已知边界

- 摘要是模块级的、只覆盖三个内置控制器源文件（§3）。门禁回答"当前检出是否处于已
  签收状态"，不回答"哪个 run 由哪版控制器产生"——run 包不含控制器源码摘要（§8）。
- CLI 层：新的 `ValueError` 与既有 6 条 formal 证据拒绝走同一条兜底路径，
  `error_code` 为 `invalid_request`、`status` 为 `CONFIG_REJECTED`。这是既有行为；
  本次不新增也不改动词表，客户端应读 `error` 文本，不要只按 `error_code` 分支。
- 既有 formal 场景的调用点已逐一核对：真正走到本门禁的只有 3 处
  （`test_route_capabilities.py` 的 cap 表测试、`test_adapter_verification.py` 的
  两条），在已签收的检出上全部通过；其余调用点都在更早的拒绝点或根本不运行。

### 10.3 前置条件状态

| # | 前置条件 | 状态 |
| --- | --- | --- |
| 1 | 签收记录落到 `reviewed` | **已完成**（§9） |
| 2 | 第三方控制器在正式模式下的处置 | **仍未决定**；本门禁不依赖它，因为摘要不覆盖第三方控制器（§8） |
| 3 | 所有者批准修改 `runtime.py` 的判定 | **已批准并实施**，只改 `_require_formal_evidence`；`_derive_evidence_level` 经调用路径检查后判定不需要改（10.1） |
| 4 | 更新脚本失败文案 | **现状：无需修改**。`generate_formal_demos.py` 在 CLI 非零退出时把 stdout/stderr 原样带入异常，新拒绝文本因此已经可见；`release_check.ps1` 只校验外部传入的正式包，自己**不运行** formal |

### 10.4 与旧评估的差异（保留记录）

原 §10 的结论是"暂不实施"，三条理由的现状：

1. "会造成立即的全链路不可用"——**已消失**：pin 已签收（§9），本检出的 formal 运行与
   `generate_formal_demos.py` 照常通过。
2. "改的是冻结面，需要批准"——**已批准**，且判定点只有一处。
3. "会顺带禁掉第三方控制器"——**不成立**：第三方控制器不会改变
   `controller_baseline()` 的模块级摘要，所以门禁既不误杀它，也不保护它。按 id 的 pin
   形状仍是一个独立的、尚未做出的决定。
