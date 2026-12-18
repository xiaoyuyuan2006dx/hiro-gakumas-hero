# 本地维护版本记录

- **当前版本号**：`my-v0.1.3-20261218.1`
- **更新时间**：`2026-12-18 12:04 +08:00`
- **上游基线**：`desktop-v0.1.3`（`c5359156d9abac02f09fe1a8570041251fbb1d6b`）
- **维护分支**：`my-main`

## 版本命名规范

采用 `my-v<上游基线>-<YYYYMMDD>.<当日序号>` 格式（例如 `my-v0.1.3-20261218.1`）：
- 避开上游 `desktop-v*` 标签前缀，避免误触发桌面打包 CI；
- 独立版本文件不改动上游 `pyproject.toml`、`src/hiro/version.py` 等文件，避免后续同步 `upstream` 时产生合并冲突。

## 变更记录

### `my-v0.1.3-20261218.1`（2026-12-18 12:04 +08:00）
- `7a1f05cb`：完成 P0/P1/P2 期末考试修复并补充单元测试（单测与实机验证通过）：
  - **P0**：修复 `ScreenTracker` / `from_screen` 在 `+1 turn` 牌后回合倒退与属性倍率错位，生成 `UIObs` 前强校验当前回合 `attr`，并在 `TowerGnrpa._align` 扩展追加回合的 `turn_types`。
  - **P1**：在 `transitions.py` 补齐直达 `HIF_EXAM` 合法跳转以消除 3 帧防抖丢倍率；在 `advisor.py` 修复 `exam_uinet_off` 下等帧重抓与退回规则，不再误报 `ExamUnsupported`。
  - **P2**：修复 `tools/viewer/build_exam_view.py` 从 `jobs/*/events.jsonl` 与录像器 `events.jsonl` 对齐真实结算分。
- `5da430f0`：基于 `desktop-v0.1.3` 导入本地运行环境改动（12 个源码文件）。
