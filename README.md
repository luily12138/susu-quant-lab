# SUSU Quant Lab · 策略研究迭代工作台

三层模型 + SUSU 管理层的 A股策略研究 APP（网页版，手机可操作）。

- **管理层 SUSU**：指挥官面板调度三层模型、维护策略档案与迭代记录、执行回测与数据核查、整理判定项给 luily 拍板。接口契约见 `docs/SUSU_AGENT_API.md`，后续接任务桥真实联动。
- **Opus 想**：研究员+质疑者多空辩论出策略（结构化规则 JSON）
- **Sonnet 验**：风控校验、逻辑打回（另有结构硬校验兜底）
- **便宜模型跑腿**：DeepSeek/Qwen 采集与批量变体

## 冻结回测口径
1 万元/组独立账户、100 股整手、T+1、佣金万一单笔最低 5 元、历史印花税
（2023-08-28 前 0.1%/后 0.05%）、过户费 0.001% 双边、滑点双边 5/10bp、
前日收盘信号次日开盘成交、开盘涨停不买/跌停不卖/停牌不可成交、
分红到账+送转增股、红利税按持有期（≤30天20%/≤365天10%/>365天0）卖出时扣、
期末市值扣预估卖出费。开发集 2017–2022 双月 36 组；**封存集 2023–2025 锁定，
引擎不加载，策略冻结并经 luily 批准后才可开启。**

指标：逐组收益、最大回撤、成交笔数、费用、去最佳组收益、沪深300基准对比。

## 数据
十年 A股数据仓 `luily12138/a-share-10y-qfq`，本地目录默认
`~/workspace/a-share-unadjusted`（环境变量 `A_SHARE_DATA_DIR` 可改）。
8 项固定验收表在 APP「数据」页展示，缺失项明确标注不估填。
财报为最新修订值，禁止配首次公告日做 PIT 回测（因子库暂只用价量/市值字段）。

## 运行
```bash
pip install pandas pyarrow numpy
python backend/server.py 8765
# 打开 http://127.0.0.1:8765
```
静态预览（GitHub Pages）为演示模式：回测结果是真实引擎预计算数据
（`frontend/demo_data.json`），实时回测与模型调用需本地后端，
或在「三层模型」页填后端 API 地址。

## 模型接入
三层各自填 API Key 与模型名（OpenAI 兼容接口，预设 Opus 5.6 / Sonnet 5.6 /
DeepSeek，可改 Qwen 等）。Key 只存浏览器 localStorage，不上传、不进 git；
服务端随传随用不落盘。temperature 默认不传（Opus 5.6 不支持非默认 temperature）。
无 Key 时 mock 演示闭环，不产生付费调用。

## 策略 JSON
选股池 universe / 因子 factors（momentum, reversal, low_vol, ma_trend, breakout,
liquidity, turnover, small_cap, large_cap，带窗口与权重）/ top_n / 仓位 /
调仓周期 / 均线退出 / 滑点。调仓周期 <5 日直接拒绝（万元账户最低佣金吞噬）。
