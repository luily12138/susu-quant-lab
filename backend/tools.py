"""数据查询工具: 供Opus/Sonnet辩论时按需调用(function calling)。
读本地parquet, 只返回摘要统计, 不返回全量原始行, 防烧token。
数据目录: 环境变量 A_SHARE_DATA_DIR, 默认 ~/workspace/a-share-unadjusted
封存集2023-2025不查(策略冻结前锁定), 查询年份自动截到2022。
"""
import os, json, glob

DATA_DIR = os.environ.get("A_SHARE_DATA_DIR",
                          os.path.expanduser("~/workspace/a-share-unadjusted"))
SEALED_FROM = 2023  # 封存集起始年, 工具不返回该段数据

TOOL_DEFS = [
    {"type": "function", "function": {
        "name": "list_fields",
        "description": "查可用数据字段清单与覆盖率(日线字段/公司行为/财报口径/缺失标注)",
        "parameters": {"type": "object", "properties": {}}}},
    {"type": "function", "function": {
        "name": "stock_summary",
        "description": "查某只股票某时段行情摘要(涨跌幅/波动率/成交额/换手/ST天数/涨跌停天数), 不返回逐日原始行",
        "parameters": {"type": "object", "properties": {
            "code": {"type": "string", "description": "6位股票代码, 如600030"},
            "start": {"type": "string", "description": "起始日期YYYY-MM-DD"},
            "end": {"type": "string", "description": "结束日期YYYY-MM-DD, 最晚2022-12-31"}},
            "required": ["code", "start", "end"]}}},
    {"type": "function", "function": {
        "name": "factor_distribution",
        "description": "查某因子在某年的横截面分布统计(分位数/均值/缺失率): turnover换手率/amount成交额/total_mkt_cap总市值/ret20近20日涨幅/vol60近60日波动",
        "parameters": {"type": "object", "properties": {
            "factor": {"type": "string", "enum": ["turnover", "amount", "total_mkt_cap", "ret20", "vol60"]},
            "year": {"type": "integer", "description": "2016-2022"}},
            "required": ["factor", "year"]}}},
    {"type": "function", "function": {
        "name": "backtest_results",
        "description": "查已有策略回测结果摘要(2017-2022双月36组: 趋势/成本门槛/反转/量价融合等已知结论)",
        "parameters": {"type": "object", "properties": {}}}},
    {"type": "function", "function": {
        "name": "corporate_actions",
        "description": "查某只股票公司行为事件摘要(分红/送转/配股/重整次数与最近事件)",
        "parameters": {"type": "object", "properties": {
            "code": {"type": "string", "description": "6位股票代码"}},
            "required": ["code"]}}},
]

# 已有回测结论(luily/刀盾36组双月独立账户结果, 非本工具现算)
BACKTEST_KNOWN = {
    "口径": "2017-2022共36组双月独立账户, 每组1万元, 扣费后, 非连续复利",
    "趋势策略": "累计盈利258.63元, 去掉最佳组即亏损",
    "成本门槛策略": "累计盈利149.91元, 36组仅交易一轮",
    "扩大候选池延长训练": "36组全部空仓",
    "量价融合": "亏183.29元, 仅交易一轮",
    "纯反转": "亏2291.79元; 改进退出后仍亏619.80元",
    "结论": "目前没有合格策略; 价量信号在万元账户+最低佣金下基本走不通",
}

FIELDS_INFO = {
    "日线(2016-2026, 5224只沪深+退市276只)": "open/high/low/close不复权, volume_shares, amount成交额, turnover换手率, pre_close_official昨收(派生99.95%), upper/lower_limit涨跌停(97.35%), is_st_star/is_st_other/is_st_any(已知97.33%), total_shares/total_mkt_cap(98.67%)",
    "公司行为": "分红送转38522事件/配股82例/重整, 含登记日除权日到账日税基",
    "财报": "东财三表为最新修订值, 禁止配首次公告日做历史选股; 原始PIT财报试点中",
    "缺失标注": "官方逐日昨收无免费源(公式派生); 集合竞价成交量无源(保守开盘撮合假设); 历史行业分类补齐中",
    "封存集": "2023-2025锁定, 工具不返回该段",
}


def _load_years(y0, y1, columns=None):
    import pandas as pd
    y1 = min(y1, SEALED_FROM - 1)
    frames = []
    for y in range(y0, y1 + 1):
        fp = os.path.join(DATA_DIR, "data_by_year", f"daily_unadjusted_{y}.parquet")
        if os.path.isfile(fp):
            frames.append(pd.read_parquet(fp, columns=columns))
    if not frames:
        return None
    return pd.concat(frames, ignore_index=True)


def _round(x, n=4):
    try:
        return round(float(x), n)
    except Exception:
        return None


def list_fields(args):
    return {"source": "本地parquet字段清单", "fields": FIELDS_INFO}


def stock_summary(args):
    code = str(args.get("code", "")).zfill(6)
    start, end = str(args.get("start", "2017-01-01")), str(args.get("end", "2022-12-31"))
    if end >= f"{SEALED_FROM}-01-01":
        end = f"{SEALED_FROM-1}-12-31"
    y0, y1 = int(start[:4]), int(end[:4])
    df = _load_years(y0, y1, ["date", "code", "close", "amount", "turnover",
                              "upper_limit", "lower_limit", "is_st_any", "total_mkt_cap"])
    if df is None:
        return {"error": "数据文件不存在", "data_dir": DATA_DIR}
    d = df[(df["code"].astype(str).str.zfill(6) == code) &
           (df["date"].astype(str) >= start) & (df["date"].astype(str) <= end)].sort_values("date")
    if d.empty:
        return {"code": code, "error": "该时段无数据(可能未上市/已退市/代码不对)"}
    ret = d["close"].pct_change()
    return {"code": code, "range": [str(d["date"].min())[:10], str(d["date"].max())[:10]],
            "交易日数": int(len(d)),
            "区间涨跌幅%": _round((d["close"].iloc[-1] / d["close"].iloc[0] - 1) * 100, 2),
            "日收益波动率%": _round(ret.std() * 100, 3),
            "最大单日涨幅%": _round(ret.max() * 100, 2),
            "最大单日跌幅%": _round(ret.min() * 100, 2),
            "日均成交额元": _round(d["amount"].mean(), 0),
            "平均换手率%": _round(d["turnover"].mean(), 3),
            "涨停天数": int((d["close"] >= d["upper_limit"] - 0.005).sum()),
            "跌停天数": int((d["close"] <= d["lower_limit"] + 0.005).sum()),
            "ST天数": int((d["is_st_any"] == 1).sum()),
            "最新总市值元": _round(d["total_mkt_cap"].iloc[-1], 0),
            "note": "摘要统计, 非逐日原始行; 封存集2023-2025未包含"}


def factor_distribution(args):
    factor, year = args.get("factor"), int(args.get("year", 2022))
    if year >= SEALED_FROM:
        return {"error": "封存集2023-2025锁定, 不可查"}
    if factor in ("turnover", "amount", "total_mkt_cap"):
        df = _load_years(year, year, ["date", "code", factor])
        if df is None:
            return {"error": "数据文件不存在"}
        # 取年末最后一个交易日横截面
        last = df["date"].max()
        s = df[df["date"] == last][factor].dropna()
        basis = f"{str(last)[:10]}横截面"
    elif factor in ("ret20", "vol60"):
        df = _load_years(year, year, ["date", "code", "close"])
        if df is None:
            return {"error": "数据文件不存在"}
        df = df.sort_values(["code", "date"])
        g = df.groupby("code")["close"]
        if factor == "ret20":
            df["f"] = g.pct_change(20)
        else:
            df["f"] = g.pct_change().groupby(df["code"]).rolling(60).std().reset_index(level=0, drop=True)
        last = df["date"].max()
        s = df[df["date"] == last]["f"].dropna()
        basis = f"{str(last)[:10]}横截面"
    else:
        return {"error": "未知因子"}
    if s.empty:
        return {"error": "无数据"}
    q = s.quantile([0.1, 0.25, 0.5, 0.75, 0.9])
    return {"factor": factor, "year": year, "basis": basis, "样本股数": int(len(s)),
            "p10": _round(q.iloc[0]), "p25": _round(q.iloc[1]), "中位数": _round(q.iloc[2]),
            "p75": _round(q.iloc[3]), "p90": _round(q.iloc[4]),
            "均值": _round(s.mean()), "note": "分布摘要, 非原始行"}


def backtest_results(args):
    return {"source": "已有研究记录(非现算)", **BACKTEST_KNOWN}


def corporate_actions(args):
    import pandas as pd
    code = str(args.get("code", "")).zfill(6)
    fp = os.path.join(DATA_DIR, "ex_div_events.parquet")
    if not os.path.isfile(fp):
        return {"error": "公司行为文件不存在"}
    df = pd.read_parquet(fp)
    d = df[(df["code"].astype(str).str.zfill(6) == code) &
           (df["ex_date"].astype(str) < f"{SEALED_FROM}-01-01")].sort_values("ex_date")
    if d.empty:
        return {"code": code, "事件数": 0, "note": "无分红送转等除权事件记录"}
    recent = d.tail(5)[["ex_date", "cash_per_share", "bonus_ratio", "event_type"]].copy()
    recent["ex_date"] = recent["ex_date"].astype(str).str[:10]
    return {"code": code, "事件数": int(len(d)),
            "累计每股现金分红元": _round(d["cash_per_share"].fillna(0).sum(), 3),
            "最近5次": recent.to_dict("records"),
            "note": "事件摘要; 配股/重整细节见统一事件表"}


TOOLS = {"list_fields": list_fields, "stock_summary": stock_summary,
         "factor_distribution": factor_distribution,
         "backtest_results": backtest_results, "corporate_actions": corporate_actions}


def call_tool(name, args):
    fn = TOOLS.get(name)
    if fn is None:
        return {"error": f"未知工具 {name}"}
    try:
        return fn(args or {})
    except Exception as e:
        return {"error": f"工具执行失败: {e}"}


if __name__ == "__main__":
    for name, args in [("list_fields", {}),
                       ("stock_summary", {"code": "600030", "start": "2021-01-01", "end": "2022-12-31"}),
                       ("factor_distribution", {"factor": "turnover", "year": 2022}),
                       ("factor_distribution", {"factor": "vol60", "year": 2022}),
                       ("backtest_results", {}),
                       ("corporate_actions", {"code": "600030"})]:
        print(name, json.dumps(call_tool(name, args), ensure_ascii=False)[:400])
