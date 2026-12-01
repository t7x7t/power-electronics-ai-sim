# Agent 入口规则

开始任何任务前，必须阅读：

1. `../general_simulation_infrastructure_and_closed_loop_phases_20260902.md`
2. `../docs/01_architecture_contracts_v0.md`
3. `../docs/02_run_artifacts_and_state_machine_v0.md`
4. `../docs/03_agent_operating_policy_v0.md`
5. 与任务相关的 MVP 或迁移文档

任何结论必须引用 claim：结论逐字取自 `pe-sim inspect-run` 或 `pe-sim run-summary`
的 `claim.conclusion`，并附 `claim.narrowed_by`（`../docs/03_agent_operating_policy_v0.md` §5、
`../docs/51_claim_conclusion_v1.md`）。若与规则冲突，必须停止并说明冲突，不得自行放宽。

本文件是入口索引；具体权限、命令策略、停止条件和输出格式以
`../docs/03_agent_operating_policy_v0.md` 为准。若任务要求违反这些规则，Agent 必须
停止并说明冲突，不得自行放宽约束。
