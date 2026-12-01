# 人向可视化：后端缺口说明与接口需求（v1）

**Status:** 需求文档，面向后端实现 agent。基线 `3c7bcf5`（R1/R2/R8 已落地，R3/R4/R5/R6/R7 未做）。

**来源：** 对第 1 轮交付的独立核实结论。核实方式是读代码 + 跑 `tests/test_visualization_consumer_demo.py`（72 项通过）+ 端到端监管一次真实运行。

**用途：** 说明"为什么这几件事现在做不到"以及"后端需要补什么接口，前端才能把它们显示出来"。**不是**范围批准：涉及冻结面的改动仍需项目所有者单独批准。

---

## 0. 一句话

缺的不是界面，是**把已经存在的数据算成"人能读的东西"的那一层**。数据几乎都在包里，但今天没有任何一条路径把它交给前端。

## 1. 动手前必须知道的三件事

| # | 事实 | 证据 |
| --- | --- | --- |
| 1 | 前端能看到的只有：只读服务的 7 条路由 + 启动器现算的 `/catalog.json`、`/live.json`。**读不到 `manifest.json`、`config.snapshot.json`、`topology.json`。** | `src/pe_sim/visualization_service.py` 路由表；`examples/visualization_consumer/launch.py` |
| 2 | 派生指标有**资格门**：`postprocess._check_package` 要求 `status==QUALIFIED` ∧ `working_tree_status=="clean"` ∧ `source_commit` 为完整 hex ∧ `provenance.status=="known"` ∧ 环境 known/partial ∧ plant 在受限切片且 class 匹配 ∧ `qualification.passed` ∧ `safety.passed` ∧ `.run-state.json=="PUBLISHED"` ∧ artifact 索引一致。**其中 `working_tree_status=="clean"` 是当前 demo 全部 run 被挡住的原因。** | `src/pe_sim/postprocess.py:257-350` |
| 3 | 加字段只有两条路，**都要动冻结面**：① `ExperimentSpec`（`src/pe_sim/contracts.py`）；② 写 manifest（`src/pe_sim/runtime.py` 的 `_build_run_manifest`，见 `:1704-1722`）。没有第三条。 | `docs/70` §4.5 冻结清单 |

> 推论：**所有"人向视图"都卡在同一个地方——后端没有产出"人向文档"的接口。** 下面五个缺口是它的五种表现。

## 2. G1｜变更视图：「agent 改了什么」

**前端需求（人看到什么）**：选中一次 run，自动与"上一次"对比，显示
`电容 470 µF → 220 µF（−53%）`、`新增组件 snubber`、`控制周期 10 µs → 20 µs`、`新增一条负载阶跃调度`。

**为什么现在做不到**
- 数据**存在**：`config.snapshot.json` 就是完整 `ExperimentSpec`（`runtime.py:1133`），实测含 `plant_config`/`controller_config`/`timebase`/`input_schedule`/`initial_state`/`seed`。
- 但**前端拿不到**：只读服务不暴露包内文件，导出器只产三份契约；页面只能 HTTP GET。
- 而且**没人算**：仓库里没有任何"两份配置做差异"的函数或命令。

**后端最小能力**
1. 新模块 `src/pe_sim/change_set.py`，纯函数：
   `build_change_set(new_run_dir, previous_run_dir) -> dict`（信封 `pe-sim.change-set.v1`）。
2. 输出必须含：
   - `from` / `to`：`run_id`、`experiment_id`、`config_digest`（对 `config.snapshot.json` 的规范化哈希）；
   - `parameters[]`：`{section: "plant"|"controller"|"timebase", name, before, after, delta, ratio}`；
   - `components`：`{added[], removed[], changed[{component_id, changed_fields[]}]}`（结构来源优先用 `TopologyDescriptor`；不可用时置 `null` 并给 `reason`）；
   - `nets`：`{added[], removed[]}`；
   - `schedule`：`{changed, events_before, events_after}`；
   - `pairing`：`{rule, search_root, candidates_examined, candidates_unreadable, selected_run_id, reason}`，说明 `from` 侧是显式给的还是自动配对的（见第 3 条）；
   - `unsupported: null | {reason}`。
3. CLI：`pe-sim change-set <new_run_dir> [--previous <previous_run_dir>] [--json]`；省略 `--previous` 时只在 `<new_run_dir>` 的父目录里按同一 `experiment_id` + 严格更早的 `created_at` 自动配对，并列即拒绝，绝不按目录名猜。
4. 登记：`pe-sim.change-set.v1` 进 `docs/68` 与 `tests/test_full_module_scan.py::SCHEMAS`。

**验收（机械）**
- 只改一个参数 → `parameters` 恰好一条，`delta`/`ratio` 与手算一致；
- 同一对 run 两次调用 → 逐字节相同；
- 任一侧缺 `config.snapshot.json` → `unsupported.reason`，**不得**返回"空 diff"；
- 增删组件 → 出现在 `added`/`removed`，且 `changed` 不为空时不重复列同一 id。

**边界**
- 只能读包，不得写包（写入会改变 `package_sha256`）；
- 不得用 `TopologyDescriptor.fingerprint` 当"改了什么"的答案——改参数也会改指纹，必须指出**哪个组件哪个参数**。

## 3. G2｜结果视图：「好不好」

**前端需求**：显示超调量、调节时间、纹波、稳态误差，并说明每个数的口径；没有参照值时显示"无参照"，而不是空白或 0。

**为什么现在做不到**
- 超调 / 调节时间 / 以 vref 为基准的稳态误差：**没有任何实现**。
- 有实现的（效率、纹波、观测占空比、相位裕度、增益裕度）不在默认指标集，且**派生指标的资格门把脏工作树上的 run 全部拒掉**（见 §1 第 2 条）。这意味着：你在本地调参时跑的 run，恰好是拿不到指标的那一类。
- 纹波还有物理问题：kernel 路线每个控制窗口只有一个样本，`derive.py` 自己声明 `boundary_samples_only: true`（`derive.py:602-614`），用它算峰峰值得到的是混叠。`waveform_metrics` 的 `evidence_level` 默认也是 `limited`。

**后端最小能力**
1. 新模块 `src/pe_sim/summary_metrics.py`（**唯一公式来源**，不得在别处复制公式）：
   - `overshoot(vout, basis)`：`basis = "vref" | "final"`，结果里必须记 `basis`；
   - `settling_time(vout, t, band=0.02)`：定义为"最后一次离开 ±2% 带到 `t_end` 的时长"，结果里记 `band`；
   - `steady_state_error(vout_final, vref)`：`vref` 取 `input_schedule[-1].vref` → `plant_config.default_vref_v` → 都没有则 `null`；
   - `ripple_pp`：当 `2·fsample <= fsw` 时返回 `{"value": null, "reason": "sampled_below_nyquist"}`。
2. 所有未定义值返回 `{"value": null, "reason": "..."}`，**不得**返回 0 或省略键。
3. 与 Stage 10 受限切片分开：新入口带 `evidence_gate: "none"`，其输出**不标注为证据**；`postprocess` 的资格门保持原样，不放宽。
4. CLI：`pe-sim run-summary <run_dir> [--json]`。

**验收（机械）**
- 对 `runs/demo-buck`（脏树、`functional`）能算出四个指标或给出 `reason`，**且 `evidence_gate == "none"`**；
- 对同一包两次计算逐字节相同；
- `vref` 缺失时 `steady_state_error.value is None` 且 `reason` 非空；
- 人为构造低于 Nyquist 的波形 → `ripple_pp.reason == "sampled_below_nyquist"`；
- **不得**修改 `postprocess` 的资格条件来"让 demo 能算"。

**边界**
- 不得把派生指标写成"证据"或"可比"；
- 不得为了演示放宽 clean 门——那会让 Stage 10 的受限声明失真。

## 4. G3｜分析类型：「这是哪种分析」

**前端需求**：一行说明"瞬态阶跃 / 小信号与环路 / 阻抗 / 效率 / 参数扫描 / 蒙特卡洛"，并显示是**声明**还是**推定**。

**为什么现在做不到**
- run 文档**没有**任何分析类型字段（`contracts.py:487-504`），且 experiment schema 是 `additionalProperties: false`（`schemas/experiment.schema.json:6`）。
- 现有三套 `kind` 互不相通：study（`parameter_sweep`/`monte_carlo`/`periodicity`）、capability（`ac`/`impedance`/`loss`）、run（无）。
- 词表本身可用：`docs/60` 的 C1–C10（C4 同时覆盖小信号与环路增益，**不能拆成两类**）。

**后端最小能力（两个方案，二选一，都要 owner 批准）**
| 方案 | 改哪里 | 迁移 | 推荐度 |
| --- | --- | --- | --- |
| **A. manifest 附加键** `analysis: {kind: "C1".."C10", question?: str, declared_by: "user"|"agent"}` | `runtime.py` 的 `_build_run_manifest` + `cli.py` 的 `run` 参数 | 无（manifest schema `additionalProperties: true`） | **推荐**：改动最小，旧包兼容 |
| B. `ExperimentSpec.analysis` | `schemas/experiment.schema.json` 两份副本 + `contracts.py` + `docs/12` | 需要版本策略（`additionalProperties:false` 会拒绝旧读者不认识的键） | 更"正确"，但代价高 |

**验收（机械）**
- 未声明时 `analysis.declared == false`，且 `reason` 非空；**不得**用 plant_id 猜类型；
- 声明后该值原样出现在 `run-summary.analysis`；
- 旧包（无该键）仍可 `inspect-run`。

**边界**
- 界面不得把 C 编号当能力声明（`docs/60` 的覆盖状态不随包导出）。

## 5. G4｜血缘：「跟谁比」

**前端需求**："这次是相对哪一次改的"，并且能显示"无血缘信息"而不是瞎猜。

**为什么现在做不到**
- `manifest.recovery.source.run_id` 只记录 **resume** 来源（`runtime.py:1718`、组装 `:1937`、注入 `:682-689`），不是"同实验的上一条"。
- `catalog` 有 `experiment_id` + `created_at`，可以推出"上一条"，但推出来的是**规则**不是**声明**，必须标注。
- 前端读不到 manifest（§1 第 1 条）。

**后端最小能力**
- 在 `run-summary.lineage` 里给出三档，逐档标注来源：
  `{parent_run_id: null, resume_source: {...}|null, previous_by_experiment: "demo-buck"|null, derived_by: "same experiment_id, older created_at"}`。
- `previous_by_experiment` 用 `catalog.scan_runs()` 计算，确定性排序（`created_at` 升序取次新）。

**验收（机械）**
- 同 `experiment_id` 有两条时，新的一条指向旧的一条；
- 只有一条时 `previous_by_experiment == null` 且 `derived_by` 说明原因；
- 不同 `experiment_id` 之间不得自动配对。

## 6. G5｜意图与改动归因

**前端需求**："这次为什么做"。以及"哪些文件被改过"——但必须明确它**不是**权限。

**为什么现在做不到**
- 意图：spec / experiment schema / manifest **三处都没有**自由文本字段。
- 归因：`docs/52` 的变更授权**未实现**（`docs/52:3`），`src/` 里没有任何授权代码；`dirty.analyze_git_worktree` 描述的是"仓库现在有多脏"，**不是"这次 run 期间改了什么"**（`dirty.py:86`）。

**后端最小能力**
- 意图，两条路：
  - **A（需批准）**：manifest 加 `intent: {text, source, recorded_at}`；
  - **B（不需批准，但非证据）**：在 runs 根目录**之外**写旁挂 `intent/<run_id>.json`。注意：**绝不能写进 run 目录**——那会改 `package_sha256`，让整包失效。
- 归因：**建议本期不做**。若要做，只能在 `run-summary` 里给
  `change_visibility: {working_tree_status, source_commit, attribution: "worktree_snapshot", not_authorization: true}`，
  并在界面固定标注"工作区快照，不是本次 run 的改动清单，也不代表有权改动"。

**验收（机械）**
- 意图缺失时界面不出现空壳区块；
- 旁挂文件存在时，`run-summary.intent.source == "sidecar"`，且 `is_evidence == false`；
- 任何与"权限"相关的字样，除非有对应字段，否则不得出现。

## 7. 建议的产物与交付顺序

| 顺序 | 产物 | 信封 | 生产者 | 解锁的前端视图 |
| --- | --- | --- | --- | --- |
| **P0** | `pe-sim run-summary` | `pe-sim.run-summary.v1` | 新模块 + CLI | 结果视图（G2）、分析类型（G3）、血缘（G4） |
| **P1** | `pe-sim change-set` | `pe-sim.change-set.v1` | 新模块 + CLI | 变更视图（G1）——**最直接回答"改了什么"** |
| **P2** | manifest 三键（`analysis` / `intent` / 基线） | 非信封（附加键） | `runtime.py` | 让 P0/P1 从"推定"变成"声明" |

每一份新信封都必须：进 `docs/68` 表格 + `tests/test_full_module_scan.py::SCHEMAS`，否则全包扫描失败。

**前端侧（不需要后端）**：
- `panels/change.js` 等**示例面板**——目前 `panels.json` 的六个内置面板都没有 `entry`，动态 `import()` 这条路径**从未被真实页面走过**；
- 实时通道的失败原因透传：子进程被拒时（`pe-sim.rejection.v1`）当前只留下 `exit_code`，原因被丢掉。

## 8. 总验收

```powershell
python -m pytest -q tests/test_full_module_scan.py
python -m pytest -q --basetemp .tmp\pytest-backend
pe-sim run-summary .\runs\demo-buck --json
pe-sim change-set .\runs\demo-boost --previous .\runs\demo-buck --json
pe-sim change-set .\runs\demo-boost --json
```

手工三条：
1. 改一个 `capacitance_f` 再跑一次 → `change-set` 恰好报一条参数差异；
2. `run-summary` 在脏树 run 上给出 `evidence_gate: "none"` 且四个指标齐全或带 `reason`；
3. 把 `config.snapshot.json` 从这个包里删掉（只在副本上删）→ `change-set` 返回 `unsupported`，不抛异常。

## 9. 不要做

- 不要给只读服务加"运行中/未发布/任意文件"路由（`docs/70` §12.4 的裁定）。
- 不要放宽 `postprocess` 的资格门来"让指标能算"——那会让 Stage 10 的受限声明失真。
- 不要把派生指标、旁挂意图、工作区快照标注成证据。
- 不要写 run 目录（会破坏 `package_sha256`）。
- 不要为了让测试通过而修改既有测试；只能新增断言。
- 未获批准前，不要改 `src/pe_sim/runtime.py` / `contracts.py` / `runner/**` / `topology.py` / `public_api.py`。

## 10. 交付记录（2026-11-30）

按 A→B→C→D 推进后的实际状态。除 §11 列出的遗留项外，本文 §2–§5 的后端最小能力均已交付。

| 阶段 | 交付 | 命令 / 信封 | 测试 |
| --- | --- | --- | --- |
| A1（G1） | `src/pe_sim/change_set.py` | `pe-sim change-set <new> [--previous <old>] [--json]` / `pe-sim.change-set.v1` | `tests/test_change_set.py` |
| A2（G2/G3/G4/G5 的读侧） | `src/pe_sim/run_summary.py` | `pe-sim run-summary <run> [--spec PATH] [--json]` / `pe-sim.run-summary.v1` | `tests/test_run_summary.py` |
| B1 | `src/pe_sim/spec_check.py` | `pe-sim check-acceptance <spec> --run <run> [--json]` / `pe-sim.acceptance-spec.v1` + `pe-sim.acceptance-check.v1`；退出码 `0/1/3/2` | `tests/test_spec_check.py` |
| B2 | `src/pe_sim/sampling.py` | `run-summary.sampling` / `analysis_match` | 同上 |
| C1 | `src/pe_sim/summary_metrics.py` | `pe-sim run-metrics <run> [--json]` / `pe-sim.summary-metrics.v1`（`evidence_gate: "none"`） | `tests/test_summary_metrics.py` |
| C2 | `derive.py` 接出 CLI + 安全门 | `pe-sim derive-report <run> <dest>` / `pe-sim.derived-report.v1` | `tests/test_derive_report_cli.py` |
| D1（读侧） | `run-summary.controller` | `{"pinned": true, "reviewed": false, "status": "baseline_only"}` + `code` 源码摘要 | 同上 |
| D2 | **决定不实现**：阶跃判据不进 `qualification`，按 run 由验收目标的 `targets[]` 判定 | — | — |

关于 D2 的理由：把 `overshoot`/`settling` 写进 qualification 会产生**第二套阈值口径**，与
验收目标冲突，且会改变既有 `claim` 的输入语义。正确的位置是"用户声明的目标"——
`check-acceptance` 已能让同一批指标按每个 run 的目标判定，而 `qualification` 继续只回答
"配置的检查执行得多完整"。

## 11. 仍未交付（需要 owner）

1. **控制器评审签收（D1 的剩余部分）**。已经交付的是**源码基线 + 漂移告警**：
   `reviewed_identities.json` 增加 `controller_module` 段（模块级，因为所有内置控制器
   共用同一组源文件；按 id 分别报会把“改了 type3”读成“pi 漂移”），`identity.controller_baseline()`
   把它与**当前检出**比对，`run-summary.controller` 区分三件事：
   - `declared_hash`：这个 run 记录的控制器**配置身份**（类 + 参数），**不含源码**；
   - `code.digest / baseline_sha256`：当前检出的源码摘要与基线摘要；
   - `reviewed`：是否有**人**签过这个基线。

   状态词：`not_pinned`（无基线）、`drift`（源码已偏离基线）、`baseline_only`（与基线一致但
   无人签收）、`reviewed`（一致且已签收）。实测：给 `controllers.py` 追加一行，
   `run-summary` 立刻变成 `controller sources changed since the recorded baseline`；
   恢复后回到基线。

   **为什么它不能替代评审**：摘要只能回答“当前检出与写下的值是否一致”，
   而 run 包里**没有**控制器源码摘要，所以它无法回溯旧 run 是用哪版代码跑的。
   它是漂移闹钟，不是批准。

   **两件事都已完成（2026-12-02 复核）**：
   - 人签：流程与记录形状见 `docs/75_controller_signoff_v1.md`。2026-12-01 已把签名
     绑定到摘要：`review.digest`（人签的）与 `implementation_sha256`（机器记的）分开
     存放，重算基线会把状态打到 `review_stale`，批准不会被继承；`pi` / `pid` 的算术在
     `runtime.FakePIController` 里，不在摘要范围内，因此 `scope` 不得包含它们
     （`review_scope_invalid`）。`pe-sim controller-baseline --json` 现在报
     `status = "reviewed"`、`signed = true`、`missing_for_signoff = []`，
     签收摘要 `46abd44a7e679f75…`，`reviewed_at = 2026-12-01`。
   - 执行：`runtime._require_formal_evidence` 在 formal 分支里拒绝**不是** `reviewed`
     的控制器来源，并且在 run 目录创建之前就拒绝；新增的门禁测试在
     `tests/test_controller_signoff.py`。`_derive_evidence_level` 未被改动——拦截点
     只有一处，级别推导仍只看已记录的包。完整评估（含第三方控制器与发布链的影响）
     见 `docs/75` §10。
2. **manifest 三键（`analysis` / `intent` / 基线）**：被旁挂方案覆盖，**建议无限期延后**。
   `run-summary.analysis` 从验收目标读取，`intent` 恒为"未声明"。
3. **授权体系（`docs/52`）**：未实现，且不建议做（管不住"结论"这一类幻觉）。
4. **C7 的 `thd`/`pf` 提供者**：需要 `fundamental_hz` 与电压/电流配对，属每个 run 的
   输入参数；提供者签名目前是 `(run_dir) -> Observation`，没有位置放这些参数。
   在加入"每个 target 的附加参数"之前，保持 `no_provider` 是诚实的。
