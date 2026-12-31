# SUSU Quant Lab · 策略辩论与校验（极简版）

APP 只做两件事，其他（回测、数据、迭代管理、判定）在 SUSU 聊天窗口进行。

1. **Opus 想**：研究员提案 → 质疑者挑毛病 → 研究员修正定稿，输出结构化策略
   （选股池/信号/排序/仓位/持仓周期/退出/异常处理）。
2. **Sonnet 验**：风控清单校验（未来信息/成本/换手/仓位整手/异常处理/可执行性），
   通过/打回；打回自动退回 Opus 修正再验，循环到通过或达上限（默认 3 轮）。

结果一键复制（策略全文+校验结论），贴回聊天窗口让 SUSU 回测。

## 使用
打开预览页，填 Opus 与 Sonnet 的 API Key、模型名（预设 claude-opus-5-6 /
claude-sonnet-5-6）、接口地址（OpenAI 兼容，中转站改成中转站地址），
输入研究方向，点「开始辩论 + 校验」。

- Key 只存浏览器 localStorage，不上传、不进 git。
- 不传 temperature（Opus 5.6 不支持非默认 temperature）。
- 无 Key 时 mock 演示并标注，不产生付费调用。
- 纯静态单页 `frontend/index.html`，无后端。

旧复杂版（三层模型+指挥官+回测引擎）保留在 git 历史 commit cba17cf。

## 固定大前提
APP 内置固定系统提示（研究员/质疑者/Sonnet 校验共用底座，页面可查看全文，
每轮自动带入）：目标、现状失败结果、现实约束、数据口径、工具按需查询、
冻结规则输出格式、红线。不可在页面修改。

## 数据查询工具（按需查，不全量塞入）
辩论时模型可 function calling 调用：`list_fields` 字段与覆盖率、
`stock_summary` 个股时段摘要、`factor_distribution` 因子分布、
`backtest_results` 已有回测结论、`corporate_actions` 公司行为。
工具后端 `backend/tools.py` 读本地 parquet 只返回摘要统计；
封存集 2023-2025 不返回。启动：`python backend/server.py 8765`，
页面填后端地址 `http://127.0.0.1:8765`；留空则工具返回预置摘要并标注。
辩论过程展示每次工具调用记录。
