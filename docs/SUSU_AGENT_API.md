# SUSU Agent 接口契约

SUSU 作为 APP 的管理层 agent：调度三层模型（派活、收结果、质检汇总、异常上报、进度汇报）、
维护策略档案与迭代记录、执行回测与数据核查、把判定项整理给 luily 拍板。
MVP 实现面板 + 本接口契约；真实联动后续接任务桥（task-bridge），SUSU 通过以下接口读写状态。

## 状态查询
`GET /api/susu/state`
返回 `{tasks:[], decisions:[], layer_status:{susu,opus,sonnet,worker}, log:[]}`

## 任务队列
- 派活：`POST /api/susu/tasks` `{title, kind, payload}` → 任务对象（status=queued）
- 状态回写：`POST /api/susu/tasks/update` `{id, status: running|done|failed, result}`
- SUSU 侧消费方式（后续任务桥）：轮询 state 中 status=queued 的任务，执行后回写状态与结果；
  异常时 status=failed 并在 result 写明原因，面板日志自动记录。

## 待判定事项
- 迭代/回测完成自动登记 decisions（status=pending）
- luily 判定：`POST /api/susu/decide` `{id, decision: approved|rejected|iterate}`
- SUSU 只整理判定项，不代替 luily 拍板；approved 的策略才可申请开启封存集验证。

## 各层工作状态
`POST /api/susu/layer_status` `{status:{opus:"working"}}`
取值：idle / working / online / backtesting / error

## 安全边界
- 接口不传输、不存储任何模型 API Key（Key 只在浏览器 localStorage，请求随传随用）
- 封存集 2023–2025：引擎不加载，`/api/backtest` 传 dataset=sealed 返回 403
- 真实付费模型调用只在 luily 填 Key 并主动点击时发生
