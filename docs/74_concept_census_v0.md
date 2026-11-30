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
| 11 | 控制器状态 | `identity.py` 的 `controller_baseline().status` | `not_pinned / drift / baseline_only / reviewed` | `summary` 例外清单（`demo.js:568-573`） | 是 |
| 12 | 兼容性状态 | `compatibility.py:27` | `current / read_only / incompatible` | — | **否** |
| 13 | 证明锚点等级 | `attestation.py:49` | `none / L1_pending / L1_anchored` | — | **否** |
| 14 | 装置信任级别 | `plant_registry.py:52` | `reference / third-party / fixture` | — | **否** |
| 15 | 参数评审状态 | `model_claim.py:42` | `unreviewed / reviewed / not_applicable` | —（只作为 applicability finding 的自由文本出现） | **否** |
| 16 | 可信度评估状态 | `credibility.py:48` | `pass / limited / fail / unknown` | —（已被折进 `claim.narrowed_by` 的句子） | **否** |

## 2. 已确认的三条结论（都可复核）

1. **UI 已经接近"三句话"了，没有 11 套词表那么糟。** 首屏真正出现的是 #1 #2 #9 三个
   （evidence / claim / acceptance），其余是标题 chip 与例外清单里的原因。
   所以"删冗余"的主战场不在前端，而在**文档与内部概念暴露**。

2. **5 套词表零渲染点**（#12–#16）。它们仍在代码里产生值，也可能出现在 JSON 信封里，
   但**没有任何界面显示它们**。后果是文档在向读者解释一堆他永远不会看到的概念——
   这正是"说不出哪里不融洽"的来源。

3. **`limited` 一词至少 5 处含义不同**：证据封顶（#1）、可信度受限（#16）、
   预检门降级（#7）、环境不完整（`environment.py:289` 的 `partial` 相邻语义）、
   检查未完全评估（#3 的 `partial`）。同一个词在同一屏出现三次、含义各不相同时，
   读者只能猜。**这是"必须合并表达"的硬证据**，不是审美偏好。

## 3. 由本表直接得出的候选（不动代码）

| 动作 | 对象 | 证据 | 风险 |
| --- | --- | --- | --- |
| 下线展示位（保留代码） | 标题 chip 的 `qualification` 与 `工作树` | `demo.js:215-216`；两者已以句子形式出现在 `claim.narrowed_by`（`claim.py:262-298`） | 低。chip 还提供 hover 来源说明，需保留可展开的"依据" |
| 合并文档 | 所有解释 #12–#16 的段落 | 零渲染点 | 低。但 `docs/52`（授权）与 `docs/34`（pyspice）被测试/发布脚本直接引用，不可动 |
| 合并表达 | 把 `partial` / `limited` 在**用户可见处**统一成一句"这次检查没做完" | `checks.py:73`、`runtime.py:1424`、`timebase` 无关 | 中。需要先决定"哪一层负责说这句话"，否则只是换个词 |

## 4. 下一步

- 第二遍：信封表（41 个 `pe-sim.*.v1` × 生产模块 × 发出命令/路由 × 消费者）。
  判据：仅被 `SCHEMAS` 登记 = "仅测试"；有界面或 CLI 真读 = "有消费者"；两者皆无 = "无"。
- 第三遍：文档表（`docs/*.md` 非递归 × 唯一概念 × 被测试直接读取处）。
  注意机械约束：`release_check.ps1` 硬编码要求 `docs/27,28,29,31,32,40,41,42,53` + `adr/0002`
  存在；`docs/60,61,28,43,47,49,34` 与 `adr/0003` 被测试直接读取。**这些不能移动。**

**统计：16 套词表 / 11 套有界面消费者 / 5 套零渲染点。**
