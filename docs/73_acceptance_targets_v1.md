# 验收目标（acceptance spec）：把"效果好不好"变成机器可判的三态（v1）

**状态**：实现契约。本文描述 `pe-sim.acceptance-spec.v1`（用户编写的验收目标）
与 `pe-sim.acceptance-check.v1`（只读判定结果）。它不含物理结论，也不新增证据。

## 1. 为什么验收目标必须放在 run 目录之外

`ExperimentSpec` 回答的是"要仿真什么"，它**没有**"什么算好结果"的概念；
`schemas/experiment.schema.json` 是 `additionalProperties: false`，任何新键都会让
旧读者拒绝整份文档。因此验收目标是一个**独立文件**：

- 放进 `ExperimentSpec` 需要动 `schemas/` 两份副本、`contracts.py` 与 `docs/12`，
  还要设计版本迁移；旧包不认识新键只能整份拒绝，迁移成本远高于一个旁挂文件。
- 写进 run 目录会改变 `package_sha256`，等于篡改它想要描述的那份记录。验收目标
  必须**存放在 run 目录之外**（推荐约定：`<runs_root>/specs/<experiment_id>.json`）。

验收目标是**用户意图**，不是运行产物；它和 `claim` 一样属于读取侧，不属于证据侧。

## 2. 文件格式（`pe-sim.acceptance-spec.v1`）

```json
{
  "schema": "pe-sim.acceptance-spec.v1",
  "schema_version": 1,
  "experiment_id": "demo_buck",
  "analysis": {"kind": "C1"},
  "requirements": {"evidence_level": "limited", "qualification_level": "assessed", "claim_conclusion": "bounded"},
  "targets": [
    {"id": "enough_samples", "metric": "sample_count", "comparator": ">=", "value": 100, "unit": "1"},
    {"id": "overshoot", "metric": "overshoot_pct", "comparator": "<=", "value": 5.0, "unit": "%"}
  ]
}
```

**顶层与所有嵌套对象都是封闭键集**：出现本文未列出的键即拒绝，不忽略。

| 键 | 必需 | 规则 |
| --- | --- | --- |
| `schema` | 是 | 恒为 `pe-sim.acceptance-spec.v1` |
| `schema_version` | 是 | 恒为 `1` |
| `experiment_id` | 是 | 非空字符串；必须与 run 的 `experiment_id` 一致 |
| `analysis` | 否 | 仅 `{"kind"}`；`kind ∈ C1..C10`（词表来自 `docs/60` §2C）。省略 = 未声明分析类型 |
| `requirements` | 否 | 仅 `evidence_level` / `qualification_level` / `claim_conclusion` 三个键 |
| `targets` | 否 | 数组；每项仅 `id` / `metric` / `comparator` / `value` / `unit` / `tolerance` |

规则细节：

- `requirements.evidence_level` 取自 `pe_sim.time_model.RUNTIME_EVIDENCE_LEVELS`，
  `qualification_level` 取自 `pe_sim.checks.CHECK_LEVELS`，
  `claim_conclusion` 取自 `pe_sim.claim.CLAIM_CONCLUSIONS`。本模块导入这些阶梯，
  **不复制字符串元组**。
- `targets[].id` 唯一且匹配 `[a-z][a-z0-9_]*`；`metric` 同样匹配该模式。
- `comparator ∈ <= | < | >= | > | within`；`value` 必须是有限数。
- `unit` 是非空字符串，**逐字比较**（`µF` 与 `mF`、`V` 与 `v` 都不相等）。
- `within` 必须带 `tolerance`（有限且 ≥ 0）；其他比较器带 `tolerance` 会被拒绝
  （无意义的键不静默忽略）。
- `targets` 与 `requirements` 同时为空 → 拒绝（`empty_acceptance`）：一个不断言
  任何事情的验收目标没有意义。
- 文件用 `utf-8-sig` 读取：PowerShell 5.1 写出的 JSON 可能带 BOM，BOM 是合法输入。

`check-acceptance` 的输入被拒绝时，沿用 `pe-sim.rejection.v1`：`error_code` 为
`invalid_request`（spec 本身坏）或 `run_inspection_rejected`（不是 run 包），
`scope` 分别为 `acceptance_spec` / `acceptance_check`，并带 `reason`。

## 3. 检查结果（`pe-sim.acceptance-check.v1`）

```
pe-sim check-acceptance <spec.json> --run <run_dir> [--json]
```

`--json` 输出单行信封，键：

| 键 | 含义 |
| --- | --- |
| `schema` / `schema_version` | `pe-sim.acceptance-check.v1` / `1` |
| `is_evidence` | 恒 `false`。判定是读数，不是证据 |
| `spec` | `{path, digest, schema}`；`digest` 是对规范化 JSON 文档的 `stable_sha256` |
| `run_id` / `experiment_id` | 从包内 manifest 抄录，缺失即 `null` |
| `analysis` | `{"declared": bool, "kind": null|"C1".."C10"}` |
| `analysis_match` | `{declared, kind, verdict, reason, notes[]}`；第 9 节 |
| `sampling` | 采样充分性读数；第 8 节 |
| `requirements[]` | `{key, required, observed, verdict, reason}` |
| `targets[]` | `{id, metric, comparator, value, unit, observed, observed_unit, verdict, reason}` |
| `verdict` | `pass` / `fail` / `unknown` |
| `counts` | `{pass, fail, unknown}`，统计上面所有行 |
| `unknown_metrics[]` | 找不到提供者的 metric id，排序去重（含拼错的指标名）。按注册表静态计算，与 `experiment_id` 是否匹配无关 |
| `reason` | 整体判定被非行级条件约束时出现：`spec_experiment_id_mismatch` / `empty_acceptance` / `analysis_type_not_answerable` |

人类可读输出的第一行固定为 `verdict | pass=.. fail=.. unknown=.. | run_id`，
其后**只列**非 `pass` 的条目及其 `reason`，再列 `unknown_metrics`（若有）。

## 4. 判定矩阵

| 条件 | 行 verdict | 整体 |
| --- | --- | --- |
| `requirement` 观测值在阶梯上 ≥ 要求 | `pass` | 仍可能被其他行拉低 |
| `requirement` 观测值在阶梯上 < 要求 | `fail`（`below_required`） | 整体 `fail` |
| `target` 比较成立 | `pass` | 仍可能被其他行拉低 |
| `target` 比较不成立 | `fail`（`outside_target`） | 整体 `fail` |
| 观测值缺失 | `unknown`（`not_recorded`） | 整体最多 `unknown` |
| 观测值非有限（NaN/Inf） | `unknown`（`non_finite_observation`） | 整体最多 `unknown` |
| 提供者单位与声明单位不一致 | `unknown`（`unit_mismatch`） | 整体最多 `unknown` |
| 指标已登记但没有提供者 | `unknown`（`no_provider`） | 整体最多 `unknown` |
| 指标名不在词表 | `unknown`（`unknown_metric`） | 整体最多 `unknown` |
| 观测到的等级不在阶梯内 | `unknown`（`unrecognized_level`） | 整体最多 `unknown` |
| `experiment_id` 不一致（含 run 未记录） | 每一行 `unknown`（`spec_experiment_id_mismatch`），不得出现任何 `pass` | 整体 `unknown` |

聚合规则（**不得放宽**）：

1. 任一 `fail` → 整体 `fail`；
2. 否则任一 `unknown` → 整体 `unknown`；
3. 全部 `pass` 才是 `pass`。

**为什么 `unknown` 不是 `pass`**：`unknown` 的含义是"这次没有可用的权威读数"。
把它当 `pass` 会让一次拼错的指标名、一个缺失的 `metrics.json` 或一个单位错
（`µF ↔ mF`）悄悄变成"验收通过"。因此 `unknown` 也**永远不会是退出码 0**：
`&&` 链必须能停下。同理，`experiment_id` 不一致时逐条给出 `pass` 等于把别人的
验收目标套到这个 run 上，即使某些数值碰巧相同也毫无意义。

## 5. 指标词表与提供者现状

封闭词表登记在 `pe_sim.spec_check.METRIC_UNITS`；提供者注册表是
`METRIC_PROVIDERS = {metric_id: provider}`。后续阶段**只加提供者，不改判定逻辑**。

| metric | 单位 | 提供者 | 来源 |
| --- | --- | --- | --- |
| `sample_count` | `1` | 有 | 包内 `metrics.json` 的 `sample_count` |
| `duration_s` | `s` | 有 | `config.snapshot.json` 的 `timebase.duration_s` |
| `overshoot_pct` | `%` | 有 | `summary_metrics`（`pe-sim run-metrics`，`docs/72` C1） |
| `settling_time_s` | `s` | 有 | 同上 |
| `steady_state_error_v` | `V` | 有 | 同上 |
| `ripple_pp` | `V` | 有 | 同上（采样率不足时报 `sampled_below_nyquist` / `at_nyquist`，不影响峰峰值以外的判定） |
| `efficiency` | `1` | 无 | 等派生指标入口 |
| `duty_observed` | `1` | 无 | 等派生指标入口 |
| `phase_margin_deg` | `deg` | 无 | 等 `pe-sim capability` 的 AC 回路 |
| `gain_margin_db` | `dB` | 无 | 同上 |

没有提供者的指标在检查中一律 `unknown` + `no_provider`，并进入
`unknown_metrics`。拼错的指标名（不在词表）是 `unknown_metric`，同样进入
`unknown_metrics`——这是"拼写错误可见"的机器防线。

## 6. 退出码

| 退出码 | 含义 |
| --- | --- |
| `0` | `verdict == "pass"` |
| `1` | `verdict == "fail"` |
| `3` | `verdict == "unknown"`（**绝不能是 0**） |
| `2` | 输入被拒绝：坏 JSON / schema 违规 / run 目录不是包（`pe-sim.rejection.v1`） |

## 7. 与 `run-summary` 的接线

```
pe-sim run-summary <run_dir> [--spec <acceptance.json>] [--json]
```

- 未给 `--spec` 时按约定查找 `<run_dir>/../specs/<experiment_id>.json`；
  找不到 → `analysis.declared=false`，`reason` 以 `no_spec_declared:` 开头并写出
  **查过的确切路径**；
- `experiment_id` 来自包内 manifest，是**数据**而不是可信路径分量：写成
  `../../elsewhere` 或绝对路径时，默认查找**不会越出** `specs/` 目录，而是
  `analysis.declared=false`、`reason` 以 `no_spec_declared:` 开头并写明
  `not a safe path component`。显式 `--spec` 是调用者自己的选择，不受此限制；
- 给了或找到 → `analysis = {declared: true, kind: ...}`，并新增
  `acceptance` 键（`pe-sim.acceptance-check.v1` 对象）；
- spec 存在但校验失败 → `analysis.declared=false`、`reason` 以 `spec_rejected:`
  开头、`acceptance = null` 且 `acceptance_reason` 说明原因；包摘要本身仍然成功；
- 无论有没有 spec，摘要都带 `sampling` 与 `analysis_match` 两个键，且与
  `check-acceptance` 同源（同一函数、同一份文档）。未声明分析类型时
  `analysis_match` 为 `{"declared": false, "kind": null, "verdict": null,
  "reason": "no_analysis_declared", "notes": []}`；
- `acceptance.is_evidence` 与 `run-summary.is_evidence` 都恒为 `false`。

推荐布局：

```
runs/
  demo-buck/            # run 包（不可写入）
  specs/
    demo_buck.json      # 验收目标（run 目录之外）
```

## 8. 采样充分性（`sampling`）

`check-acceptance` 与 `run-summary` 都输出 `sampling`。它只**读数**，不改变任何
target 行的判定，也不产生证据：

| 键 | 含义 |
| --- | --- |
| `sample_count` | `samples.json` 中可读的行数 |
| `sample_interval_s` | 相邻 `time_s` **正差分**的中位数；不可测时 `null` + `sample_interval_reason` |
| `sample_rate_hz` | `1 / sample_interval_s`；间隔未知时 `null` |
| `switching_frequency_hz` | 只取自 `config.snapshot.json` 的 `plant_config["switching_frequency_hz"]`，必须是有限正数；读不到时 `null` + `switching_frequency_reason` |
| `samples_per_switching_period` | `(1/fsw) / sample_interval_s`；任一未知时 `null` |
| `samples_per_control_period` | `timebase.control_period_s / sample_interval_s`，**只报数、不出判定** |
| `resolved_harmonics_above_fundamental` | fsw 已知时 `max(0, floor(spp/2) - 1)`，否则 `null` |
| `nyquist_verdict` | `pass` / `fail` / `unknown` |
| `nyquist_reason` | `null` 或稳定原因 token |

判定规则（**不自造阈值**）：

| 条件 | `nyquist_verdict` | `nyquist_reason` |
| --- | --- | --- |
| fsw 未记录 | `unknown` | `switching_frequency_not_recorded` |
| 采样间隔不可测 | `unknown` | `sample_interval_not_measured` |
| `spp < 2` | `fail` | `below_nyquist` |
| `spp >= 2` | `pass` | `null` |

- **禁止用 `control_period_s` 猜开关频率**：平均模型本来就没有开关频率，
  一个 averaged buck 的 `sampling` 必须诚实报 `unknown`，而不是把控制周期当成开关周期；
- **Nyquist 只判混叠，不判"够不够"**：`spp >= 2` 只说明基波与其谐波不被折叠。
  "每开关周期 ≥20 个样本"之类的工程建议属于 `applicability` 的 advisory，
  `nyquist_verdict` **不重复、也不升级**它；
- 时间戳非单调不会崩溃：负差分与零差分被排除，中位数只取正差分。

## 9. 分析类型匹配（`analysis_match`）

`analysis_match` 回答"这份 run 包能不能回答 spec 声明的分析类型"。它**不重算**任何目标：
`fail` 只留给"真的没达标"，"这个包答不了"一律 `unknown`：

| `analysis.kind` | `verdict` | `reason` |
| --- | --- | --- |
| C1 时域瞬态 | 样本 ≥2 → `pass`，否则 `unknown` | `fewer_than_two_samples` |
| C2 解析稳态 | 有 `qualification.steady_state` finding 且 `severity != "warning"` → `pass` | `null` |
| C2 | 有该 finding 但 `severity == "warning"` → `unknown` | `steady_state_not_reached` |
| C2 | 无该 finding → `unknown` | `steady_state_rule_not_evaluated` |
| C3 PSS | `unknown` | `requires_study:pss_convergence` |
| C4 AC 小信号 / 环路增益 | `unknown` | `requires_capability_analysis:ac` |
| C5 阻抗扇帚 | `unknown` | `requires_capability_analysis:impedance` |
| C6 效率与损耗 | `unknown` | `requires_capability_analysis:loss` |
| C7 纹波频谱 / THD / PF | 直接采用 `sampling.nyquist_verdict` | `sampling:<nyquist_reason>` |
| C8 电热 / 热网络 | `unknown` | `out_of_scope:thermal_state_not_modelled` |
| C9 Monte Carlo / 容差 | `unknown` | `requires_study:monte_carlo` |
| C10 波形导出 | 样本 ≥2 → `pass`，否则 `unknown` | `fewer_than_two_samples` |

- findings 的**唯一来源**是 `inspection.summary["qualification"]`（即 manifest 的
  `qualification` 段落；读取顺序 `checks.findings` → `findings`，与 `run-summary` 一致）；
- C3/C4/C5/C6/C8/C9 带 `notes`：一句可执行指引（用 `pe-sim capability` 产出 AC /
  阻抗 / 损耗分析，用 `pe-sim study` 产出 PSS 或多点结果）。**`notes` 不参与判定**；
- 未声明 `analysis.kind` → `{"declared": false, "kind": null, "verdict": null,
  "reason": "no_analysis_declared", "notes": []}`。

### 封顶规则

在"任一 `fail` → 整体 `fail`"之上再加一条：

> 已声明分析类型且 `analysis_match.verdict != "pass"` 时，即使所有 target 都 `pass`，
> 整体 `verdict` 也**不得**为 `pass`，至多为 `unknown`，顶层
> `reason = "analysis_type_not_answerable"`。

- 封顶**不会**把 `fail` 变成 `unknown`：任一 target `fail` 仍然优先，整体 `fail`
  且不设该 `reason`；
- 一个 agent 声明 `C4`（AC 小信号）却拿一个时域 run 包"证明达标"，必须判不出来，
  而不是判通过——这就是封顶的意义；
- `analysis_match.verdict` 为 `fail`（C7 继承了 `below_nyquist`）时，整体同样至多为
  `unknown`：混叠说明这份包不能回答该问题，"至多"不含 `fail` 的传播。

## 10. 明确不做什么

- **不写任何文件**：不写 run 目录、不写缓存、不写临时文件；检查前后包内文件哈希
  必须逐一相同。写入会改变 `package_sha256`，让被描述的记录失真。
- **不升级证据等级**：`acceptance` 的 `pass` 不进入 `manifest`、不改变
  `evidence_level`、不改变 `qualification`，也不构成 `claim`。
- **不替代 `claim` 或 `qualification`**：`claim` 回答"这份记录能声称什么"，
  `qualification` 回答"配置的检查执行得多完整"，验收目标只回答"这次结果是否
  达到用户声明的数值目标"。三者可以互相矛盾，且都不许抬高对方。
- **不猜分析类型**：`analysis` 只来自 spec 的显式声明；没有 spec 就是未声明。
- **不为没有权威数据的指标编造读数**：没有提供者就是 `unknown`，不用 0、`false`
  或"看起来合理的值"填充。
- **不放宽既有门禁**：派生指标的资格门、`postprocess` 的 clean 要求、证据门都不因
  本命令而改变。

## 11. 指标定义（`pe-sim.summary-metrics.v1` / `pe-sim run-metrics`）

`pe-sim run-metrics <run_dir> [--json]` 从一个已发布包里读出四个数。它是**全仓唯一
公式来源**：`spec_check` 的指标提供者只委托它，别处不得复制公式。

| 指标 | 公式 | 口径键 | 何时为 `null` |
| --- | --- | --- | --- |
| `overshoot_pct`（`%`） | 有 vref：`(max(vout)-vref)/vref*100`；无 vref：`(max(vout)-vout_final)/|vout_final|*100` | `basis`（`vref` 或 `final`） | 分母为 0（`zero_denominator`）、无样本（`not_recorded`） |
| `settling_time_s`（`s`） | 最后一次离开 ±`band` 带之后**第一个样本的时刻**，减去 `since_time_s` | `band`（默认 `0.02`）、`reference_used`、`since`（`trace_start` / `input_schedule_last_step`）、`since_time_s`、`time_in_band_at_end_s` | 无参考值或无线迹（`not_recorded`）；**最后一个样本仍在带外**（`never_settled`） |
| `steady_state_error_v`（`V`） | `vout_final - vref`，**保留符号** | — | 无 vref（`reference_not_recorded`） |
| `ripple_pp_v`（`V`） | 只在 `qualification.steady_state` 记录的窗口上 `max-min` | `window` | `sampled_below_nyquist` / `at_nyquist` / `sampling_adequacy_unknown` / `steady_state_window_not_recorded` |

**`settling_time_s` 的方向必须正确**：它回答"多久之后进入带内并**再没有离开**"，
所以取的是最后一次越出带之后第一个样本的时刻；最后一个样本仍在带外时是 `null` +
`never_settled`，而不是一个很小的数——那种数字会让 `settling_time_s <= X` 的验收
目标**偏好**刚刚跌出带的最差运行。v1 报告的是 `t_end - t[last_outside]`，即"末端
已经在带内多久"，方向正好相反；该读数并未丢弃，而是改名保留为
`time_in_band_at_end_s`（它本身仍是一个真实事实，只是不是调节时间）。键的含义因此
改变，`schema_version` 由 `1` 升为 `2`，`schema` 标识不变。测量起点由 `since` /
`since_time_s` 记录：窗口内 `input_schedule` 有记录时取最后一个步进时刻
（`input_schedule_last_step`），否则取第一个样本（`trace_start`）。

**超调允许为负**（只有下冲、从未上冲），不取绝对值、不截断到 0。

**`ripple_pp_v` 的采样顺序**：先看采样判定，再看窗口。切换频率未知时返回
`sampling_adequacy_unknown` 而**不是**一个峰峰值——算术正确、语义错误的数字正是本项目
禁止的那类读数。阈值只存在于 `sampling` 一处：`spp < 2` → `below_nyquist`，
`spp == 2` → `at_nyquist`（严格 Nyquist 要求**高于**两倍），两者都是 `fail`；
`summary_metrics` 直接复用该判定而不重复阈值。

**`evidence_gate` 恒为 `"none"`、`is_evidence` 恒为 `false`**：这些数不是证据，不进包、
不参与 `claim`、不放宽 `postprocess` 的 clean 门。它们回答“这次跑出来什么形状”，
不回答“这份记录能声称什么”。

vref 的取法严格按 `docs/72` §3：`config.input_schedule[-1].vref` →
`config.plant_config.default_vref_v` → 都没有则 `null`（`reference_not_recorded`）。
`runs/demo-buck` 属于最后一种：它是平均模型、没有 `input_schedule`，所以
`steady_state_error_v` 诚实地为 `null`，`overshoot_pct` 退回 `basis: "final"`。

**`derive-report` 与 `run-metrics` 的分工**：两者读同一份包，但回答的问题不同。

```text
pe-sim derive-report <run_dir> <destination> [--signal NAME]... [--fundamental-hz HZ]
                     [--power-pair VOLTAGE:CURRENT] [--max-bytes N] [--json]
```

`derive-report` 委托 `pe_sim.derive.write_derived_report` 写出一份
`pe-sim.derived-report.v1` 派生报告（逐信号 ripple 统计、Hann 频谱、可选 THD 与
功率因数），**会写文件**；`run-metrics` 只读上面四个汇总指标、从不写任何文件。
前者回答“波形长什么样、频谱里有什么”，后者回答“四个汇总数是多少”。派生报告不是
新的证据等级：源包仍然是需要被 qualify 的那份记录。

**`derive-report` 的目标目录不得是 run 包**：目标本身是某个 run 包的根、位于某个
run 包内部（含源包），或**直接包含** run 包（例如 `runs/` 本身）时，命令以退出码 2
返回 `pe-sim.rejection.v1`，`reason` 为 `destination_is_a_run_package`。原因是任何
写入都会改变该包的 `package_sha256`，把一份已发布的记录变成另一份；既有的
`_assert_outside_run` 只比较源包与目标，挡不住“目标是**另一个** run 包”。
`--max-bytes` 必须为正整数、`--fundamental-hz` 必须为有限正数、`--power-pair` 必须
是 `VOLTAGE:CURRENT`，不符合时同样以退出码 2 拒绝（`reason`
`invalid_derive_report_option`），且不产生任何输出文件。

**`derive-report` 只对"干净树 + 已知来源"的包可用**：它经
`pe_sim.postprocess.load_run_evidence` 读取包，因此继承 Stage 10 的资格门——工作树非
`clean` 或来源不明时，命令以退出码 2 拒绝（`post-processing input rejected`）。这是
**设计行为，不是缺陷**：派生报告挂在证据链上，放宽这道门会让受限声明失真。

因此本地调参（脏树）时的正确路径是 `run-metrics` / `run-summary --json` 的
`metrics` 段：它们带 `evidence_gate: "none"`，能在脏树上给出形状读数，但**不**声称
是证据。两条路径的分界就是 `evidence_gate`，而不是"哪个命令更方便"。
