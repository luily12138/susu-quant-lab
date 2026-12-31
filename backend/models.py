"""三层模型接入: OpenAI兼容接口 + mock。

- Opus层(想): 研究员+质疑者多空辩论出策略
- Sonnet层(验): 风控校验/逻辑打回
- 便宜层(跑腿): DeepSeek/Qwen 采集与批量变体
Key由前端localStorage保存, 每次请求随传, 服务端不落盘不记日志。
temperature默认不传(Opus 5.6不支持非默认temperature)。
"""
import json, urllib.request, urllib.error

PRESETS = {
    "opus":   {"label": "Opus层 · 想(研究员+质疑者)", "model": "claude-opus-5-6",
               "base_url": "https://api.anthropic.com/v1"},
    "sonnet": {"label": "Sonnet层 · 验(风控校验)", "model": "claude-sonnet-5-6",
               "base_url": "https://api.anthropic.com/v1"},
    "worker": {"label": "便宜层 · 跑腿(DeepSeek/Qwen)", "model": "deepseek-chat",
               "base_url": "https://api.deepseek.com/v1"},
}

STRATEGY_SCHEMA_HINT = """策略必须是JSON对象, 字段:
name(字符串), rationale(经济机制说明), risk_notes(风险说明),
universe{exclude_st:bool, min_amount_20d:数字(元), min_listed_days:int, max_price:数字或null, boards:["main"]或["main","chinext","star"]},
factors[{type: momentum|reversal|low_vol|ma_trend|breakout|liquidity|turnover|small_cap|large_cap, window:2-250, weight:数字}],
top_n:1-20, position_pct_each:0-1, cash_reserve_pct:0-1, rebalance_days:>=5, exit_below_ma:int或null, slippage_bp:5或10。
约束: 1万元本金100股整手T+1, 佣金万一最低5元, 前日信号次日开盘, 涨跌停停牌不可成交。
只输出JSON, 不要解释文字。"""


def chat(cfg, system, user, timeout=120):
    """cfg: {base_url, api_key, model, temperature?}。mock模式cfg.mock=True。"""
    if cfg.get("mock"):
        return {"mock": True, "content": _mock_reply(system, user)}
    body = {"model": cfg["model"],
            "messages": [{"role": "system", "content": system},
                         {"role": "user", "content": user}]}
    # temperature: 默认不传; Opus 5.6不支持非默认temperature, 强制剥离
    temp = cfg.get("temperature")
    if temp is not None and "opus-5-6" not in cfg["model"]:
        body["temperature"] = temp
    req = urllib.request.Request(
        cfg["base_url"].rstrip("/") + "/chat/completions",
        data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json",
                 "Authorization": f"Bearer {cfg.get('api_key','')}"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            data = json.loads(r.read())
        return {"mock": False, "content": data["choices"][0]["message"]["content"],
                "usage": data.get("usage")}
    except urllib.error.HTTPError as e:
        return {"error": f"HTTP {e.code}: {e.read().decode(errors='ignore')[:300]}"}
    except Exception as e:
        return {"error": str(e)[:300]}


_MOCK_STRATEGIES = [
    {"name": "低波动大市值防御(mock)", "rationale": "低波动异象+大市值流动性, 适合万元账户低换手",
     "risk_notes": "牛市跑输, 风格切换回撤",
     "universe": {"exclude_st": True, "min_amount_20d": 100000000, "min_listed_days": 250,
                  "max_price": 100, "boards": ["main"]},
     "factors": [{"type": "low_vol", "window": 60, "weight": 1.0},
                 {"type": "large_cap", "window": 20, "weight": 0.5}],
     "top_n": 3, "position_pct_each": 0.3, "cash_reserve_pct": 0.1,
     "rebalance_days": 40, "exit_below_ma": None, "slippage_bp": 5},
    {"name": "中期动量+流动性(mock)", "rationale": "60日动量避开短期反转区, 流动性过滤降冲击成本",
     "risk_notes": "动量崩溃期回撤大",
     "universe": {"exclude_st": True, "min_amount_20d": 200000000, "min_listed_days": 250,
                  "max_price": 80, "boards": ["main"]},
     "factors": [{"type": "momentum", "window": 60, "weight": 1.0},
                 {"type": "liquidity", "window": 20, "weight": 0.3}],
     "top_n": 2, "position_pct_each": 0.35, "cash_reserve_pct": 0.3,
     "rebalance_days": 20, "exit_below_ma": 20, "slippage_bp": 5},
    {"name": "小市值低换手(mock)", "rationale": "小市值溢价, 低换手过滤投机盘",
     "risk_notes": "小盘流动性与退市风险, ST过滤后仍需警惕",
     "universe": {"exclude_st": True, "min_amount_20d": 50000000, "min_listed_days": 500,
                  "max_price": 50, "boards": ["main"]},
     "factors": [{"type": "small_cap", "window": 20, "weight": 1.0},
                 {"type": "turnover", "window": 20, "weight": -0.5}],
     "top_n": 4, "position_pct_each": 0.2, "cash_reserve_pct": 0.2,
     "rebalance_days": 40, "exit_below_ma": None, "slippage_bp": 10},
]
_mock_round = [0]


def _mock_reply(system, user):
    if "质疑者" in system or "研究员" in system:
        s = _MOCK_STRATEGIES[_mock_round[0] % len(_MOCK_STRATEGIES)]
        _mock_round[0] += 1
        return json.dumps(s, ensure_ascii=False)
    if "风控" in system:
        return json.dumps({"verdict": "pass", "issues": [],
                           "note": "mock校验: 结构合法, 换手与仓位在万元账户可承受范围"},
                          ensure_ascii=False)
    return "mock跑腿结果: 已整理候选变体清单(演示)"


def parse_strategy_json(content):
    text = content.strip()
    if text.startswith("```"):
        text = text.strip("`")
        text = text[text.find("{"):]
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end < 0:
        raise ValueError("模型输出中未找到JSON")
    return json.loads(text[start:end + 1])
