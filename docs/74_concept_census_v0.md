# 概念普查 v0：等级词表与它们的"用户可见位置"

**状态：** 第一遍普查，只做最能影响决策的一张表——**哪些等级词表真的被用户看见**。
信封表与文档表是第二、三遍，依赖本表的消费者判定，故未列。

**方法：** 只读。判定"用户可见"的口径只含三处：`src/pe_sim/cli.py` 的输出、服务路由
`src/pe_sim/visualization_service.py`、前端 `examples/visualization_consumer/demo.js`
的渲染函数。内部中间变量不算（写 `—`）。

## 1. 词表 × 取值 × 渲染点

| # | 词表 | 定义处 | 取值 | 用户可见的渲染点 | 有消费者 |
| --- | --- | --- | --- | --- | --- |
| 1 | 证据等级 | `time_model.py:54` | `diagnostic_only / functional / limited / comparable` | 列表 chip（`demo.js:176`）、标题 chip（`demo.js:212`）、分组规则（`demo.js:25-26`、`169-170`）、`summary` 首行（`demo.js:590`）、`run-summary` 首行 | 是 |
| 2 | 结论等级 | `claim.py:45-50` | `no_claim / exploratory / bounded / comparison_eligible` | `summary` 首行（`demo.js:590`）、`review` 面板文本（`demo.js` 的 review 渲染）、`parameters` 的 claim 摘要（`demo.js:526-527`） | 是 |
| 3 | 合格性等级 | `checks.py:73` | `assessed / partial / failed` | 列表 meta（`demo.js:176`）、标题 chip（`demo.js:215`） | 是 |
| 4 | 运行状态 | `runtime.py` 的状态枚举 | `QUALIFIED / RUN_OK / …` | 标题 chip（`demo.js:213`）、`summary` 首行（`demo.js:590`） | 是 |
| 5 | 包完整性 | `inspection.py` 的 `status` | `ok / invalid` | 标题 chip（`demo.js:214`） | 是 |
| 6 | 工作树状态 | `dirty.py` | `clean / dirty` | 标题 chip（`demo.js:216`） | 是 |
| 7 | 预检门状态 | `runtime.py:1424-1462` | `pass / limited / not_applicable` | `summary` 例外清单（`demo.js:551-555`） | 是 |
| 8 | 分析类型判定 | `spec_check.py` 的 `analysis_match.verdict` | `pass / fail / unknown` | `summary` 例外清单（`demo.js:557-560`） | 是 |
| 9 | 验收判定 | `spec_check.py` 的 `verdict` | `pass / fail / unknown` | `summary` 第二句（`demo.js:593-595`） | 是 |
| 10 | 指标不可测原因 | `summary_metrics.py` 的 `*_REASON` 常量 | `reference_not_recorded / sampling_adequacy_unknown / …` | `summary` 例外清单（`demo.js:562-566`） | 是 |
| 11 | 控制器状态 | `identity.py` 的 `controller_baseline().status` | `not_pinned / drift / review_scope_invalid / review_stale / baseline_only / reviewed`（`review_scope_invalid` 与 `review_stale` 于 2026-12-01 加入，见 `docs/75`） | `summary` 例外清单（`demo.js:568-573`）与 `pe-sim controller-baseline` | 是 |
| 12 | 兼容性状态 | `compatibility.py:27` | `current / read_only / incompatible` | 仅机器：`inspect-run` 的 `summary.compatibility`、`parameter-view` 的 `package.compatibility` | 仅机器 |
| 13 | 证明锚点等级 | `attestation.py:49` | `none / L1_pending / L1_anchored` | 仅机器：`verify-attestation` 的 JSON 输出 | 仅机器 |
| 14 | 装置信任级别 | `plant_registry.py:52` | `reference / third-party / fixture` | 仅机器：`list-plants` 与 `manifest.plant.trust_level` | 仅机器 |
| 15 | 参数评审状态 | `model_claim.py:42` | `unreviewed / reviewed / not_applicable` | 仅机器：`parameter-view` 的逐参数 `review_status`（`parameter_view.py:101,133`） | 仅机器 |
| 16 | 可信度评估状态 | `credibility.py:48` | `pass / limited / fail / unknown` | 仅机器：`claim.inputs.credibility`（`claim.py:229`）；人的一侧只看到它生成的 `narrowed_by` 句子 | 仅机器 |

## 2. 已确认的三条结论（都可复核）

1. **UI 已经接近"三句话"了，没有 11 套词表那么糟。** 首屏真正出现的是 #1 #2 #9 三个
   （evidence / claim / acceptance），其余是标题 chip 与例外清单里的原因。
   所以"删冗余"的主战场不在前端，而在**文档与内部概念暴露**。

2. **有 5 套词表只出现在机器信封里，人看到的位置一处都没有**（#12–#16）。
   它们确实会出现在 CLI/服务的 **JSON** 里（agent 消费），但**没有任何策展位置展示它们**：
   没有 chip、没有 summary 行、没有例外清单项。后果是文档在向读者解释一堆他
   不会主动看到的概念——这正是"说不出哪里不融洽"的来源。

   **口径修正（2026-11-30）**：本表初版把这 5 套写成"零渲染点"，那是错的——
   `parameter-view` 的 `review_status`、`claim.inputs.credibility`、`inspect-run` 的
   `compatibility` 都在机器 JSON 里。正确的区分不是"有没有渲染"，而是
   **"人看的策展位置 / 只给机器读的信封"**。这个区分才是设计边界：人只看三句话，
   agent 照旧拿到全部字段。

3. **`limited` 一词至少 5 处含义不同**：证据封顶（#1）、可信度受限（#16）、
   预检门降级（#7）、环境不完整（`environment.py:289` 的 `partial` 相邻语义）、
   检查未完全评估（#3 的 `partial`）。同一个词在同一屏出现三次、含义各不相同时，
   读者只能猜。**这是"必须合并表达"的硬证据**，不是审美偏好。

## 3. 由本表直接得出的候选（不动代码）

| 动作 | 对象 | 证据 | 风险 |
| --- | --- | --- | --- |
| 下线展示位（保留代码） | 标题 chip 的 `qualification` 与 `工作树` | `demo.js:215-216`；两者已以句子形式出现在 `claim.narrowed_by`（`claim.py:262-298`） | 低。chip 还提供 hover 来源说明，需保留可展开的"依据" |
| 合并文档 | 所有把 #12–#16 当成"用户概念"解释的段落 | 这 5 套只出现在机器 JSON（§2 第 2 条） | 低。但 `docs/52`（授权）与 `docs/34`（pyspice）被测试/发布脚本直接引用，不可动 |
| 合并表达 | 把 `partial` / `limited` 在**用户可见处**统一成一句"这次检查没做完" | `checks.py:73`、`runtime.py:1424`、`timebase` 无关 | 中。需要先决定"哪一层负责说这句话"，否则只是换个词 |

## 4. 下一步

- 第二遍：信封表（41 个 `pe-sim.*.v1` × 生产模块 × 发出命令/路由 × 消费者）。
  判据：仅被 `SCHEMAS` 登记 = "仅测试"；有界面或 CLI 真读 = "有消费者"；两者皆无 = "无"。
- 第三遍：文档表（`docs/*.md` 非递归 × 唯一概念 × 被测试直接读取处）。
  注意机械约束：`release_check.ps1` 硬编码要求 `docs/27,28,29,31,32,40,41,42,53` + `adr/0002`
  存在；`docs/60,61,28,43,47,49,34` 与 `adr/0003` 被测试直接读取。**这些不能移动。**

## 5. 信封表：46 个 `pe-sim.*.v1` × 生产模块 × 发出面 × 消费者

**方法：** 只读。标签集逐个取自 `tests/test_full_module_scan.py::SCHEMAS`——它实际列了
**46 个**，不是 41 个。"有消费者"的口径只有三条：某个测试**断言了该信封的字段内容**
（只断言 `schema`／标签名不算）、`demo.js` 读取该载荷、或 `src/` 内另一个模块解析它。
被 `SCHEMAS` 登记本身不算消费。"由谁发出"指载荷第一次到达外界的出口；没有独立子命令或路由、
只嵌在别的信封里、或只由库函数返回的，写"无独立出口"并注明载体。

| 标签 | 生产模块（定义常量的 file:line） | 由谁发出（CLI 子命令 / 服务路由 / 库函数） | 消费者 | 判定 |
| --- | --- | --- | --- | --- |
| `pe-sim.ac-analysis.v1` | `ac_analysis.py:73` | 无独立出口；嵌在 `capability` 报告的 `results.frequency_response`／`loop_gain`／`stability_margins` | `tests/test_ac_analysis.py` | 有消费者 |
| `pe-sim.acceptance-check.v1` | `spec_check.py:77` | `check-acceptance --json`；嵌在 `run-summary` 的 `acceptance` 段 | `tests/test_spec_check.py`、`tests/test_run_summary.py` | 有消费者 |
| `pe-sim.acceptance-spec.v1` | `spec_check.py:74` | 输入文档：`check-acceptance <spec>` 与 `run-summary --spec` 读取；没有命令写出它 | `tests/test_spec_check.py`（`spec.experiment_id`） | 有消费者 |
| `pe-sim.adapter-verification.v1` | `identity.py:32` | 无独立出口；写进 manifest 的 `plant.identity.verification`／`controller.identity.verification` | `tests/test_adapter_verification.py` | 有消费者 |
| `pe-sim.attestation-anchor.v1` | `attestation.py:36` | `attest-run` 写入 `attestations/anchor-index.jsonl`（每行一条锚点记录） | `tests/test_attestation.py`（只断言索引行数，无字段断言） | 仅测试 |
| `pe-sim.attestation-verification.v1` | `attestation.py:40` | `verify-attestation`（stdout） | `tests/test_attestation.py`（`status`、`trust_level`） | 有消费者 |
| `pe-sim.attestation-write.v1` | `attestation.py:43` | `attest-run`（stdout 的写入结果信封） | `tests/test_attestation.py`（只断言 `schema` 与其为首键） | 仅测试 |
| `pe-sim.attestation.v1` | `attestation.py:35` | `attest-run` 写出的 `<run_id>.attestation.json` 的 `payload` 段 | `tests/test_attestation.py`（`manifest_sha256`、`package_sha256`、`package_status`） | 有消费者 |
| `pe-sim.capabilities.v1` | `capabilities.py:35` | `capabilities` | `tests/test_capabilities.py` | 有消费者 |
| `pe-sim.capability-analysis.v1` | `capability_analysis.py:42` | 输入文档：`capability <config>` 读取；没有命令写出它 | `tests/test_capability_cli.py`（只作为输入构造，断言的是 report 字段） | 仅测试 |
| `pe-sim.capability-report.v1` | `capability_analysis.py:43` | `capability`（stdout；`output.directory` 时另写 `capability-report.json`） | `tests/test_capability_cli.py` | 有消费者 |
| `pe-sim.change-set.v1` | `change_set.py:58` | `change-set --json`；服务 `GET /v1/runs/{id}/change-set` | `tests/test_change_set.py`、`tests/test_visualization_service_change_set.py` | 有消费者 |
| `pe-sim.circuit-devices.v1` | `circuit_devices.py:49` | `describe-devices`；也作为设备拒绝信封的 `issues_schema` | `tests/test_agent_topology_surface.py` | 有消费者 |
| `pe-sim.claim.v1` | `claim.py:39` | 无独立出口；嵌在 `parameter-view` 的 `claim` 段与 `run-summary` 的 `claim` 段 | `tests/test_claim_conclusion.py`、`demo.js:524-528` | 有消费者 |
| `pe-sim.compatibility.v1` | `compatibility.py:26` | 无独立出口；嵌在 `inspect-run` 的 `summary.compatibility` 与 `parameter-view` 的 `package.compatibility` | `tests/test_compatibility.py`、`tests/test_inspection.py` | 有消费者 |
| `pe-sim.derived-report.v1` | `derive.py:49` | `derive-report`（写 `derived-report.json`；`--json` 打印同一对象） | `tests/test_derived_metrics.py` | 有消费者 |
| `pe-sim.impedance-analysis.v1` | `impedance_analysis.py:46` | 无独立出口；嵌在 `capability` 报告的 `results.impedance`，`results.middlebrook` 读它的比值 | `tests/test_impedance_analysis.py` | 有消费者 |
| `pe-sim.model-capability.v1` | `model_capabilities.py:93` | 无独立出口；`SmallSignalModel.to_dict()`／`LossBreakdown.to_dict()`（`capability` 的 `results.loss_model` 带它） | `tests/test_model_capabilities.py` | 有消费者 |
| `pe-sim.parameter-confirmation-verification.v1` | `parameter_confirmation.py:55` | `verify-parameter-confirmation` | `tests/test_parameter_confirmation.py` | 有消费者 |
| `pe-sim.parameter-confirmation.v1` | `parameter_confirmation.py:53` | `confirm-parameters` 写出的确认文件（stdout 只打印摘要） | `tests/test_parameter_confirmation.py` | 有消费者 |
| `pe-sim.parameter-view.v1` | `parameter_view.py:26` | `parameter-view`；服务 `GET /v1/runs/{id}/parameters` | `demo.js:507-528`、`tests/test_parameter_view.py` | 有消费者 |
| `pe-sim.plant-catalog.v1` | `plant_registry.py:60` | `list-plants` | `tests/test_plant_registry.py` | 有消费者 |
| `pe-sim.plant-parameters.v1` | `plant_parameters.py:33` | `describe` | `tests/test_plant_parameters.py` | 有消费者 |
| `pe-sim.public-api.v1` | `public_api.py:38` | 仅库函数 `public_api()`，无 CLI 出口 | `tests/test_public_api.py` | 有消费者 |
| `pe-sim.rejection.v1` | `error_codes.py:30` | 所有退出码 2 的 CLI 拒绝（`_emit_rejection`） | `tests/test_capabilities.py`、`tests/test_change_set.py`、`tests/test_spec_check.py` | 有消费者 |
| `pe-sim.reviewed-identities.v1` | `identity.py:31` | 包内数据 `reviewed_identities.json:2`（库函数读取，无 CLI 出口） | `tests/test_reviewed_identities.py` | 有消费者 |
| `pe-sim.run-catalog.v1` | `catalog.py:28` | `list-runs` | `tests/test_run_catalog.py` | 有消费者 |
| `pe-sim.run-demo.v1` | `run_events.py:39` | `demo` | `tests/test_user_workflow.py`（`name` 等） | 有消费者 |
| `pe-sim.run-event.v1` | `run_events.py:33` | `run --progress`（stderr，每行一条；库侧是 `ProgressPolicy` 的 sink） | `tests/test_run_events.py` | 有消费者 |
| `pe-sim.run-inspection.v1` | `inspection.py:44` | `inspect-run` | `tests/test_inspection.py` | 有消费者 |
| `pe-sim.run-result.v1` | `run_events.py:36` | `run`（stdout；`demo` 的 `run` 段） | `tests/test_user_workflow.py`、`tests/test_end_to_end_matrix.py` | 有消费者 |
| `pe-sim.run-review.v1` | `review.py:29` | `review-run --json`；服务 `GET /v1/runs/{id}/review?format=json` | `tests/test_review.py`、`tests/test_review_cli.py` | 有消费者 |
| `pe-sim.run-summary.v1` | `run_summary.py:93` | `run-summary --json`；服务 `GET /v1/runs/{id}/summary` | `demo.js:585-601`、`tests/test_run_summary.py` | 有消费者 |
| `pe-sim.schema-registry.v1` | `schema_registry.py:26` | 仅库函数 `registry_document()`，无 CLI 出口 | `tests/test_schema_registry.py` | 有消费者 |
| `pe-sim.spec-validation.v1` | `spec_validation.py:40` | `validate`；也作为拒绝信封的 `validation` 键 | `tests/test_spec_validation.py` | 有消费者 |
| `pe-sim.spice-import.v1` | `spice_import.py:64` | `import-spice` | `tests/test_spice_import.py` | 有消费者 |
| `pe-sim.study-aggregate.v1` | `study.py:51` | 无独立出口；嵌在 `study` 报告的 `aggregate` 段 | `tests/test_study_plan.py`、`tests/test_study_runner.py` | 有消费者 |
| `pe-sim.study-report.v1` | `study.py:50` | `study` | `tests/test_study_runner.py` | 有消费者 |
| `pe-sim.study.v1` | `study.py:49` | 输入文档：`study <config>` 读取（`parse_study_document`） | `tests/test_study_plan.py` | 有消费者 |
| `pe-sim.summary-metrics.v1` | `summary_metrics.py:41` | `run-metrics --json`；嵌在 `run-summary` 的 `metrics` 段 | `tests/test_summary_metrics.py` | 有消费者 |
| `pe-sim.topology-samples.v1` | `cli.py:107` | `simulate-topology --output-dir` 写出的 `samples.json` | `tests/test_circuit_plant.py` | 有消费者 |
| `pe-sim.topology-simulation.v1` | `cli.py:106` | `simulate-topology`（含 FAILED 分支） | `tests/test_circuit_plant.py` | 有消费者 |
| `pe-sim.topology-validation.v1` | `topology_validation.py:55` | `validate-topology`；也作为 `compile-topology`／`simulate-topology` 拒绝的 `validation` 键 | `tests/test_topology_validation.py` | 有消费者 |
| `pe-sim.trace-contract.v1` | `time_model.py:49` | 无独立出口；由后端写进产物（`model_control_buck.py:823`、`whole_run_engine.py:654` 的 `trace_contract` 段） | `tests/test_time_model.py` | 有消费者 |
| `pe-sim.visualization-service.v1` | `visualization_service.py:23` | 服务 `/health`、`/v1/discovery` 与全部错误响应 | `tests/test_visualization_service.py`、`demo.js:141-146`（读 `error.code`／`error.message`） | 有消费者 |
| `pe-sim.waveform-metrics.v1` | `waveform_metrics.py:42` | 无独立出口；嵌在 `simulate-topology` 报告的 `metrics` 段 | `tests/test_waveform_metrics.py` | 有消费者 |

**小结。**

1. `有消费者` **43** 个、`仅测试` **3** 个、`无` **0** 个（合计 46）。
2. 判定为 `无` 的标签：**无**；最接近的是 3 个 `仅测试`：`pe-sim.attestation-write.v1`、
   `pe-sim.attestation-anchor.v1`、`pe-sim.capability-analysis.v1`。
3. 这 3 个仍被钉住，但**两个方向的强度不同**：`test_every_schema_the_source_writes_is_pinned`
   在"源码字面量 ↔ `SCHEMAS`"上做双向断言，`test_every_schema_is_documented` 只做
   "`SCHEMAS` → docs + README 全文语料"的单向断言（`docs/68` 正是该语料里的登记表）——
   所以删掉任何一个都要同时改源码常量、`SCHEMAS`、`docs/68` 三处，否则扫描测试立刻变红。

## 6. 文档表：`docs/*.md`（非递归，67 份）× 唯一概念 × 引用

**方法：** 只读。范围是 `docs/` 顶层的 67 个 `.md`，不含 `archive/`、`adr/`、`releases/`。
"被测试直接读取"只认 `tests/` 里真正打开该文件的位置（`Path(...).read_text`）；只在 docstring
里提到文件名不算。**`release_record.py` 实际在 `scripts/` 下，`src/pe_sim/release_record.py` 不存在**；
它硬编码要求 `docs/27`、`docs/28`、`docs/53`（`release_record.py:47-49`、`:388`）。
`scripts/release_check.ps1:180-189` 的 `Add-InputDigest` 要求 `docs/27,28,29,31,32,40,41,42,53`
存在（缺文件即记 fail）。另：`tests/test_full_module_scan.py:480`、`:812` 以 glob 读取**全部**
`docs/*.md` 作"标签是否被文档化"的语料——这是**全目录软依赖**，只有某标签仅见于被删文件时才变红，
故不逐行记入。自标 `SUPERSEDED` 的文件，概念列写 `—（→ docs/NN）`：接班权威按文件头所指，
本文件不再具权威性；这 9 份也都不是任何 `](…)` 链接的目标，归档不会触发
`test_every_markdown_link_resolves`。注：§3 称 `docs/52` 被测试直读，本次 grep 未复现。

| 文件 | 一句话职责 | 它唯一定义的概念 | 被测试直接读取 | 被发布脚本要求 | 建议 |
| --- | --- | --- | --- | --- | --- |
| `00_project_backlog_v0.md` | 16 阶段状态与待办快照 | —（→ docs/43、53） | — | — | 归档 |
| `01_architecture_contracts_v0.md` | v0 运行层对象与边界 | —（→ docs/24、12、41、47） | — | — | 归档 |
| `02_run_artifacts_and_state_machine_v0.md` | 运行目录产物与状态机 | —（→ docs/17、18、68） | — | — | 归档 |
| `03_agent_operating_policy_v0.md` | Agent 权限与证据纪律 | Agent 工作区权限边界 | — | — | 保留 |
| `06_constraint_assurance_v0.md` | 机器/人工/证据三层保障 | 三层约束保障模型 | — | — | 保留 |
| `08_ci_and_tested_environment_v0.md` | CI 工作流与已验证环境 | CI job 矩阵；重复：已验证工具链版本组合（docs/28） | — | — | 保留 |
| `09_license_and_git_baseline_scope_v0.md` | MIT 许可与基线迁移范围 | 许可范围与迁移排除 | — | — | 保留 |
| `12_public_contracts_stage3_v1.md` | 能力协商与多速率闸门 | —（→ docs/24） | — | — | 归档 |
| `13_stage4_reference_plants_v0.md` | 平均 Buck/Boost 测试夹具 | L1 平均夹具契约 | — | — | 保留 |
| `15_runner_modular_api_v1.md` | Runner 简化入口与策略面 | run_experiment 默认路径 | — | — | 保留 |
| `16_stage6_safety_validity_qualification_v1.md` | 三插件安全/合格性 | —（→ docs/40、45） | — | — | 归档 |
| `17_stage7_provenance_and_package_identity_v1.md` | manifest 身份与包摘要 | —（→ docs/53） | — | — | 归档 |
| `18_stage8_failure_recovery_v1.md` | 失败与恢复语义 | —（→ docs/44、45） | — | — | 归档 |
| `19_stage9_preparatory_reproducibility_v1.md` | 准备性复现与环境检查 | —（→ docs/53） | — | — | 归档 |
| `20_stage13_optional_learning_boundary_v0.md` | 学习组件接入边界 | 学习接入点与非目标 | — | — | 保留 |
| `21_stage10_restricted_metrics_export_v1.md` | 受限指标与导出切片 | 导出输入闸门；编号与 docs/21（stage5）重号 | — | — | 保留 |
| `21_stage5_preflight_and_state_protocol_v1.md` | 运行前预检与状态协议 | run_id 与输出目录预检 | — | — | 保留 |
| `22_stage12_evidence_levels_v1.md` | 证据定级分类器 | 重复：证据等级阶梯（docs/50）；独有分类器输入闸门 | — | — | 保留 |
| `23_stage15_l1_buck_boost_acceptance_v1.md` | L1 夹具验收切片 | L1 验收判据与证据移交 | — | — | 保留 |
| `24_stage11_contracts_v1.md` | 拓扑/轨迹/可视化契约 | TopologyDescriptor 与 Trace 契约 | — | — | 保留 |
| `26_stage11_consumer_and_service_v1.md` | OutputDataset 与本地服务 | OutputDataset 消费契约 | — | — | 保留 |
| `27_minimum_local_release_scope_v0.md` | 最小发布范围与支持矩阵 | 发布支持矩阵 | — | 是 | 保留 |
| `28_release_toolchain_policy_v0.md` | 发布工具链与双版本声明 | 重复：双版本声明（docs/32）、已验证工具链版本组合（docs/08） | `test_release_policy.py:96` | 是 | 保留 |
| `29_local_release_check_v0.md` | 本地发布检查流程 | release_check.ps1 门禁序列 | — | 是 | 保留 |
| `31_ngspice_backend_scope_v1.md` | ngspice 后端范围与验收 | 首个真实后端切片边界 | — | 是 | 保留 |
| `32_ngspice_environment_lock_v0.md` | ngspice 版本锁定 | 重复：双版本声明（docs/28）；独有发现顺序与已验证 SHA | — | 是 | 保留 |
| `33_backend_plugin_contract_v1.md` | 后端插件分层契约 | 仓库零二进制分层原则 | — | — | 保留 |
| `34_pyspice_optional_backend_v0.md` | PySpice 可选前端 | GPLv3 隔离理由与 pin 交接 | `test_release_policy.py:116` | — | 保留 |
| `35_backend_onboarding_v0.md` | 后端上手路径 | 无/有模拟器两种 onboarding | — | — | 保留 |
| `36_user_acceptance_v0.md` | 端到端用户验收演练 | 基础设施验收口径 | — | — | 保留 |
| `37_user_discovery_backlog_v1.md` | 新用户发现台账 | UD-* 台账编号 | — | — | 保留 |
| `38_kernel_review_v0.md` | 内核评审与浏览器面撤回 | workbench 撤回决定 | — | — | 保留 |
| `39_credibility_assurance_v0.md` | 可信度四问与缺口 | 完整性/来源/适用性/真实性四问 | — | — | 保留 |
| `40_validity_and_authenticity_v1.md` | 适用性层与真实性 L1 | 适用域声明与锚点等级 | — | 是 | 保留 |
| `41_kernel_compatibility_surface_v1.md` | 内核兼容面三增量 | 公共 API 三层与容差策略 | — | 是 | 保留 |
| `42_kernel_interface_topology_v1.md` | 内核接口拓扑评估 | 现有接口拓扑图 | — | 是 | 保留 |
| `43_kernel_roadmap_v1.md` | 阶段顺序与不变量权威 | T1–T7 门禁与 I1–I5 不变量 | `test_release_policy.py:97` | — | 保留 |
| `44_run_interaction_contract_v1.md` | run 启动/观察/取消契约 | 交互面四动作与终态 | — | — | 保留 |
| `45_error_and_rejection_codes_v1.md` | 拒绝码与失败类别 | 双词表（拒绝码/失败类别） | — | — | 保留 |
| `46_time_model_and_engine_boundary_v1.md` | 时间归属与引擎边界 | D1 双时间归属与证据上限 | — | — | 保留 |
| `47_compatibility_policy_v1.md` | 兼容判定与发现根 | 兼容三态与 0.1→0.2 迁移登记 | `test_release_policy.py:98` | — | 保留 |
| `48_user_workflow_v1.md` | 不看源码的三步流程 | 三步流程与各步权威 | — | — | 保留 |
| `49_optional_capabilities_v1.md` | 可选能力报告 | capability report 字段与启用动作 | `test_release_policy.py:99` | — | 保留 |
| `50_evidence_vocabulary_v2.md` | 一词一义的两条梯子 | 证据/合格性梯子（权威） | — | — | 保留 |
| `51_claim_conclusion_v1.md` | 单一读者结论 | 结论梯子与不可声称清单 | — | — | 保留 |
| `52_user_change_authorization_v1.md` | 变更授权计划（未实现） | 变更三问与 Phase E 顺序 | — | — | 保留 |
| `53_release_governance_v1.md` | 发布身份/证据/问责 | release record 三产物 | — | 是 | 保留 |
| `54_parameter_view_and_confirmation_v1.md` | 参数只读视图与确认记录 | 参数确认摘要绑定 | — | — | 保留 |
| `55_text_first_review_v1.md` | 文本优先 run 复核 | review 阅读层级 | — | — | 保留 |
| `56_full_flow_check_v1.md` | 端到端流程冒烟 | full-flow-check 记录契约 | — | — | 保留 |
| `57_frozen_bypass_surface_v1.md` | 冻结绕过面与修复政策 | 已冻结不再修复清单 | — | — | 保留 |
| `58_capability_boundary_v1.md` | 内核能/不能求解 | 重复：能力边界总述（docs/69）；独有三个 Buck 后端分类 | — | — | 保留 |
| `60_simulation_coverage_matrix_v1.md` | 工况覆盖台账 | 覆盖状态词表（封闭） | `test_coverage_matrix.py:28` | — | 保留 |
| `61_gap_closure_plan_v1.md` | 缺口收敛唯一顺序 | 补齐判据与施工顺序 | `test_coverage_matrix.py:243` | — | 保留 |
| `62_project_handover_v1.md` | 维护者交接快照 | —（→ docs/70） | — | — | 归档 |
| `63_agent_facing_spec_validation_v1.md` | Agent 参数声明与校验 | 结构化 findings 键 | — | — | 保留 |
| `64_circuit_topology_authoring_v1.md` | 电路拓扑编写面 | 描述符到网表的编译契约 | — | — | 保留 |
| `65_circuit_execution_v1.md` | 编译电路执行适配器 | CircuitPlant 窗口执行 | — | — | 保留 |
| `66_spice_netlist_import_v1.md` | SPICE 网表导入 | 网表到描述符单一翻译路径 | — | — | 保留 |
| `67_waveform_metrics_v1.md` | 窗口样本测量指标 | 测量而非建模与能量平衡 | — | — | 保留 |
| `68_envelope_registry_v1.md` | 信封标签登记表 | 信封标签总表（46 条） | — | — | 保留 |
| `69_scope_boundaries_v1.md` | 显式不支持清单 | 重复：能力边界总述（docs/58）；独有逐项拒绝映射 | — | — | 保留 |
| `70_visualization_handover_v1.md` | 可视化移交与工作令 | 可视化边界与待决事项 | — | — | 保留 |
| `71_human_visualization_requirements_v1.md` | 人向可视化接口需求 | R1–R8 接口与验收 | — | — | 保留 |
| `72_backend_gap_requirements_v1.md` | 后端缺口与接口需求 | G1–G5 缺口编号 | — | — | 保留 |
| `73_acceptance_targets_v1.md` | 验收目标三态判定 | 验收三态与 run 外落点 | — | — | 保留 |
| `74_concept_census_v0.md` | 概念普查（词表/信封/文档） | 可见性与消费者普查口径 | — | — | 保留 |

1. **建议计数：** 保留 **58** / 合并到 **0** / 归档 **9** / 未确认 **0**（合计 67）。归档集合为 `00`、`01`、`02`、`12`、`16`、`17`、`18`、`19`、`62`——全部自标 `SUPERSEDED`、无测试或发布脚本引用，其历史由 git 保留。
2. **`重复：` 清单（4 组）：** 证据等级阶梯（`22` ↔ `50`）；双版本声明·最小兼容与已验证（`28` ↔ `32`）；已验证工具链版本组合（`08` ↔ `28`，同一组 `3.12.7 / pytest 7.4.4 / jsonschema 4.23.0 / numpy 1.26.4`）；能力边界总述（`58` ↔ `69`）。
3. **不可动（15 个）：** 发布脚本要求 `27`、`28`、`29`、`31`、`32`、`40`、`41`、`42`、`53`；测试直读 `28`、`34`、`43`、`47`、`49`、`60`、`61`；并集为 `27`、`28`、`29`、`31`、`32`、`34`、`40`、`41`、`42`、`43`、`47`、`49`、`53`、`60`、`61`；范围外的 `adr/0002`（发布）与 `adr/0003`（测试）同样不可动。

## 7. 执行结果（2026-11-30）

本节记录本普查已经落实的减法，避免下一轮重复论证。

| 已执行 | 对象 | 机械检查 |
| --- | --- | --- |
| 归档 | `00`、`01`、`02`、`12`、`16`、`17`、`18`、`19`、`62` 共 9 份（`git mv` → `docs/archive/`） | 逐份检查"是否独占某个信封标签"→ 全部 `unique=[]`；"是否独占某个子命令"→ 仅 `00` 独占 `git-status`，已先补进 `README.md` |
| 补文档 | `git-status`、`audit-reproducibility`（别名 `reproducibility-audit`）、`cross-machine-evidence` | 归档后 `test_every_subcommand_is_documented` 检出这 3 个失去文档证据；已补进 `README.md` 相应小节 |
| 索引 | `docs/archive/README.md` | 9 行新增，逐份写"为什么归档 / 现行替代" |
| 加读者边界 | `docs/47`（兼容性）、`docs/39`（可信度）、`docs/54`（参数评审）、`docs/40`（证明锚点）、`docs/42`（装置信任） | 各加一段 `**Reader scope.**`：这些词表是机器判据，人看到的是 `claim` 一句话 |
| 修正悬挂引用 | 8 份文档中 10 处指向旧路径的引用改为 `docs/archive/…`；`docs/32` 删掉一句"待录入已验证版本"的过时断言（版本已录入） | `docs/32` 的句子与同文件上方 41 的版本表直接矛盾 |
| 扩词表（2026-12-01） | 控制器状态由 4 值扩为 6 值：新增 `review_scope_invalid`、`review_stale`（`docs/75`） | `tests/test_controller_signoff.py` 双向钉住：Python 词表 ↔ `demo.js` 的 `CONTROLLER_STATUS_TEXT`（`reviewed` 除外，面板从不展示它） |

**没有做的事**：0 个 `合并到` 建议（普查未发现两处定义同一权威概念），因此本轮**没有合并任何文档**；
信封层面 0 个无消费者，因此**没有下线任何信封**。

**仍未处理的 4 组概念重叠**（见 §6）：证据等级阶梯 `22↔50`、双版本声明 `28↔32`、
已验证工具链版本组合 `08↔28`、能力边界总述 `58↔69`。它们是"同一概念两处表述"，
但两份都还在被使用，合并需要先决定谁留下——这是**下一步**的事，不属于归档。

统计：16 套词表（11 有策展展示位 / 5 仅机器信封）/ 46 个信封（43 有消费者 / 3 仅测试 / 0 无）/ 67 份文档（保留 58 / 合并 0 / 归档 9 / 未确认 0）。
