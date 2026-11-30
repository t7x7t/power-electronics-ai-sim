# 归档文档（Archive）

本目录保存 2026-11-30 归档的早期说明文档。归档的原因是这些文件描述的是
v0 阶段的设计意图、迁移计划或旧接口，其自述状态、路径与接口已被后续文档
取代；保留它们仅为追溯历史决策。

**归档文件不能作为实现或验收依据。** 现行契约、发布范围与验收标准以
`docs/` 顶层文档和 `docs/releases/` 中的版本证据为准；若归档文件与现行
文档冲突，一律以现行文档为准。

| 归档文件 | 原主题 | 为什么归档 | 现行替代 |
|---|---|---|---|
| `docs/archive/04_mvp_implementation_plan_v0.md` | 早期 MVP 路线 | 自述"不是当前发布范围唯一来源"；PSFB 仅为规划 | `docs/27` |
| `docs/archive/05_current_workspace_migration_map_v0.md` | 工作区迁移映射 | 自述"不是迁移许可"；实际零迁移 | 无（历史记录） |
| `docs/archive/07_git_baseline_provenance_v0.md` | Git 基线来源 | 零引用；基线事实已进 `docs/53` 与 releases | `docs/53` |
| `docs/archive/10_dirty_worktree_modes_v0.md` | 脏工作树模式 | 零引用；行为已由 `pe_sim.dirty` 与 `docs/57` 描述 | `docs/57` |
| `docs/archive/11_workspace_layout_and_cleanup_v0.md` | 目录布局与清理 | 零引用；已被发布门禁实践吸收 | `docs/28`、`docs/29` |
| `docs/archive/14_stage5_generic_runner_v1.md` | Stage 5 旧 API | 零引用；与 `docs/15`、`docs/44` 冲突 | `docs/15`、`docs/44` |
| `docs/archive/00_project_backlog_v0.md` | 早期 backlog | 已自标 `SUPERSEDED`；唯一提及的 `git-status` 已补进 `README.md` | `docs/37`、`docs/60` |
| `docs/archive/01_architecture_contracts_v0.md` | v0 架构契约 | 已自标 `SUPERSEDED`；无唯一概念 | 无（历史记录） |
| `docs/archive/02_run_artifacts_and_state_machine_v0.md` | 旧工件与状态机 | 已自标 `SUPERSEDED`；状态机以 `docs/44` 为准 | `docs/44` |
| `docs/archive/12_public_contracts_stage3_v1.md` | Stage 3 公共契约 | 已自标 `SUPERSEDED`；信封登记以 `docs/68` 为准 | `docs/68` |
| `docs/archive/16_stage6_safety_validity_qualification_v1.md` | Stage 6 安全/有效性/合格性 | 已自标 `SUPERSEDED` | 无（历史记录） |
| `docs/archive/17_stage7_provenance_and_package_identity_v1.md` | Stage 7 来源与包身份 | 已自标 `SUPERSEDED` | 无（历史记录） |
| `docs/archive/18_stage8_failure_recovery_v1.md` | Stage 8 失败恢复 | 已自标 `SUPERSEDED`；拒绝码以 `docs/45` 为准 | `docs/45` |
| `docs/archive/19_stage9_preparatory_reproducibility_v1.md` | Stage 9 预备可复现性 | 已自标 `SUPERSEDED` | 无（历史记录） |
| `docs/archive/62_project_handover_v1.md` | 项目移交档 | 已自标 `SUPERSEDED`；自述基线 0.19.0 与现行 v0.26.1 不符 | `README.md`、`docs/72`、`docs/74` |
