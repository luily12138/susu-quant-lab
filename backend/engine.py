"""A股万元账户回测引擎（冻结口径）。

口径: 本金10000, 100股整手, T+1, 佣金万一(0.01%)单笔最低5元,
印花税卖出 2023-08-28前0.1%/后0.05%(历史税费), 过户费0.001%双边,
滑点双边可配(默认5bp), 前日收盘信号/次日开盘成交,
开盘涨停不买/跌停不卖/停牌(无行情行)不可成交,
分红现金到账+送转增股, 红利税按持有期在卖出时扣(<=30天20%, <=365天10%, >365天0)。
开发集2017-2022双月36组独立账户; 封存集2023-2025不在本引擎加载范围内。
"""
import os, json, math
import numpy as np
import pandas as pd

DATA_DIR = os.environ.get("A_SHARE_DATA_DIR", os.path.expanduser("~/workspace/a-share-unadjusted"))
YEARS = list(range(2016, 2023))  # 2016仅作因子预热; 封存集不加载

FACTOR_DEFS = {
    "momentum": "动量: 过去N日复权收益",
    "reversal": "反转: 过去N日复权收益取负",
    "low_vol": "低波动: 过去N日日收益波动取负",
    "ma_trend": "均线趋势: 复权价/MA(N)-1",
    "breakout": "突破: 复权价/过去N日最高复权价",
    "liquidity": "流动性: 过去N日平均成交额对数",
    "turnover": "换手: 过去N日平均换手率",
    "small_cap": "小市值: 总市值对数取负",
    "large_cap": "大市值: 总市值对数",
}

DEFAULT_STRATEGY = {
    "name": "低换手趋势动量(示例)",
    "universe": {"exclude_st": True, "min_amount_20d": 100_000_000,
                 "min_listed_days": 250, "max_price": 100.0, "boards": ["main"]},
    "factors": [{"type": "momentum", "window": 20, "weight": 1.0},
                {"type": "ma_trend", "window": 20, "weight": 0.5}],
    "top_n": 2, "position_pct_each": 0.35, "cash_reserve_pct": 0.30,
    "rebalance_days": 20, "exit_below_ma": 20,
    "slippage_bp": 5, "rationale": "", "risk_notes": "",
}


class Market:
    """日期 x 股票 矩阵化行情。"""
    def __init__(self):
        cols = ["date", "symbol", "open", "close", "amount", "turnover",
                "upper_limit", "lower_limit", "is_st_any", "total_mkt_cap", "adjust_factor"]
        frames = []
        for y in YEARS:
            frames.append(pd.read_parquet(
                os.path.join(DATA_DIR, "data_by_year", f"daily_unadjusted_{y}.parquet"),
                columns=cols))
        df = pd.concat(frames, ignore_index=True)
        self.dates = sorted(df["date"].unique().tolist())
        self.symbols = sorted(df["symbol"].unique().tolist())
        self.date_idx = {d: i for i, d in enumerate(self.dates)}
        self.sym_idx = {s: i for i, s in enumerate(self.symbols)}
        T, N = len(self.dates), len(self.symbols)
        di = df["date"].map(self.date_idx).to_numpy()
        si = df["symbol"].map(self.sym_idx).to_numpy()
        def mat(col, fill=np.nan):
            m = np.full((T, N), fill, dtype=np.float64)
            m[di, si] = df[col].to_numpy(dtype=np.float64)
            return m
        self.open = mat("open"); self.close = mat("close")
        adj = df["close"].to_numpy() * df["adjust_factor"].fillna(1.0).to_numpy()
        self.adj_close = np.full((T, N), np.nan); self.adj_close[di, si] = adj
        self.amount = mat("amount"); self.turnover = mat("turnover")
        self.upper = mat("upper_limit"); self.lower = mat("lower_limit")
        self.is_st = mat("is_st_any"); self.mkt_cap = mat("total_mkt_cap")
        self.listed_days = np.cumsum(~np.isnan(self.close), axis=0)
        # 前向填充收盘价用于停牌估值
        self.close_ff = pd.DataFrame(self.close).ffill().to_numpy()
        self.adj_ff = pd.DataFrame(self.adj_close).ffill().to_numpy()
        # 公司行为: (date_idx, sym_idx) -> (cash_per_share, bonus_ratio, pay_date_idx)
        self.actions = {}
        ca_path = os.path.join(DATA_DIR, "p0gaps", "corporate_actions.parquet")
        if os.path.exists(ca_path):
            ca = pd.read_parquet(ca_path)
            for r in ca.itertuples():
                if r.symbol not in self.sym_idx or r.ex_date not in self.date_idx:
                    continue
                cash = 0.0 if pd.isna(r.cash_per_share) else float(r.cash_per_share)
                bonus = 0.0 if pd.isna(r.bonus_transfer_total_ratio) else float(r.bonus_transfer_total_ratio)
                if cash == 0 and bonus == 0:
                    continue
                pay = r.cash_pay_date if isinstance(r.cash_pay_date, str) else r.ex_date
                # 到账日取不早于除权日的首个交易日
                pay_idx = next((i for i, d in enumerate(self.dates)
                                if d >= max(pay, r.ex_date)), self.date_idx[r.ex_date])
                self.actions.setdefault(self.date_idx[r.ex_date], []).append(
                    (self.sym_idx[r.symbol], cash, bonus, pay_idx))
        # 沪深300基准
        hs = pd.read_csv(os.path.join(DATA_DIR, "index_hs300.csv"), dtype={"date": str})
        self.hs300 = {r.date: float(r.close) for r in hs.itertuples()}
        # 股票名单(板块/名称)
        sm = pd.read_csv(os.path.join(DATA_DIR, "stock_master.csv"), dtype=str)
        self.meta = {r.symbol: {"name": r.name, "board": r.board}
                     for r in sm.itertuples() if isinstance(r.symbol, str)}
        self.coverage = {"rows": int(len(df)), "symbols": N,
                         "start": self.dates[0], "end": self.dates[-1],
                         "trading_days": T}


def validate_strategy(s):
    """结构化规则校验, 返回错误列表。模型输出必须过此关(Sonnet校验的硬底线)。"""
    errs = []
    if not isinstance(s, dict):
        return ["策略必须是JSON对象"]
    facs = s.get("factors") or []
    if not facs:
        errs.append("factors不能为空")
    for f in facs:
        if f.get("type") not in FACTOR_DEFS:
            errs.append(f"未知因子类型: {f.get('type')}")
        w = f.get("window", 20)
        if not (2 <= int(w) <= 250):
            errs.append(f"因子窗口须在2-250: {w}")
    top_n = int(s.get("top_n", 2))
    if not (1 <= top_n <= 20):
        errs.append("top_n须在1-20")
    pct = float(s.get("position_pct_each", 0.35))
    if pct * top_n > 1.0:
        errs.append("单只仓位x持仓数超过100%")
    if int(s.get("rebalance_days", 20)) < 5:
        errs.append("调仓周期<5日: 万元账户最低佣金5元将吞噬收益, 拒绝")
    return errs


def _rank_pct(x):
    """横截面百分位排名, NaN保持NaN。"""
    out = np.full_like(x, np.nan, dtype=np.float64)
    ok = ~np.isnan(x)
    if ok.sum() < 10:
        return out
    order = np.argsort(np.argsort(x[ok]))
    out[ok] = order / max(ok.sum() - 1, 1)
    return out


def factor_values(mkt, t, ftype, window):
    """t为信号日索引, 只用<=t数据。"""
    adj = mkt.adj_ff
    if ftype in ("momentum", "reversal"):
        if t < window:
            return np.full(adj.shape[1], np.nan)
        ret = adj[t] / adj[t - window] - 1
        return ret if ftype == "momentum" else -ret
    if ftype == "low_vol":
        seg = adj[max(0, t - window):t + 1]
        rets = np.diff(np.log(seg), axis=0)
        return -np.nanstd(rets, axis=0)
    if ftype == "ma_trend":
        ma = np.nanmean(adj[max(0, t - window + 1):t + 1], axis=0)
        return adj[t] / ma - 1
    if ftype == "breakout":
        hi = np.nanmax(adj[max(0, t - window + 1):t + 1], axis=0)
        return adj[t] / hi
    if ftype == "liquidity":
        return np.log1p(np.nanmean(mkt.amount[max(0, t - window + 1):t + 1], axis=0))
    if ftype == "turnover":
        return np.nanmean(mkt.turnover[max(0, t - window + 1):t + 1], axis=0)
    if ftype == "small_cap":
        return -np.log(mkt.mkt_cap[t])
    if ftype == "large_cap":
        return np.log(mkt.mkt_cap[t])
    return np.full(adj.shape[1], np.nan)


def _board_ok(mkt, sym, boards):
    if not boards or "all" in boards:
        return True
    code = sym[2:]
    board = mkt.meta.get(sym, {}).get("board", "")
    if "main" in boards and (code.startswith(("60", "00")) and not code.startswith(("688", "300", "301"))):
        return True
    if "chinext" in boards and code.startswith(("300", "301")):
        return True
    if "star" in boards and code.startswith("688"):
        return True
    return board in boards


def select(mkt, t, strat):
    u = strat.get("universe", {})
    score = np.zeros(len(mkt.symbols)); wsum = 0.0
    for f in strat["factors"]:
        v = _rank_pct(factor_values(mkt, t, f["type"], int(f.get("window", 20))))
        w = float(f.get("weight", 1.0))
        score = score + np.where(np.isnan(v), 0.5, v) * w
        wsum += abs(w)
    score = score / max(wsum, 1e-9)
    amt20 = np.nanmean(mkt.amount[max(0, t - 19):t + 1], axis=0)
    ok = np.ones(len(mkt.symbols), dtype=bool)
    ok &= ~np.isnan(mkt.close[t])
    if u.get("exclude_st", True):
        ok &= ~(mkt.is_st[t] == 1)
    ok &= amt20 >= float(u.get("min_amount_20d", 0))
    ok &= mkt.listed_days[t] >= int(u.get("min_listed_days", 0))
    if u.get("max_price"):
        ok &= mkt.close[t] <= float(u["max_price"])
    boards = u.get("boards", ["main"])
    if boards and "all" not in boards:
        ok &= np.array([_board_ok(mkt, s, boards) for s in mkt.symbols])
    idx = np.where(ok)[0]
    if len(idx) == 0:
        return []
    order = idx[np.argsort(-score[idx])]
    return [(int(i), float(score[i])) for i in order[:int(strat.get("top_n", 2)) * 3]]


def _fees(value, side, date_str):
    commission = max(value * 0.0001, 5.0)          # 万一, 最低5元
    transfer = value * 0.00001                      # 过户费0.001%
    stamp = value * (0.001 if date_str < "2023-08-28" else 0.0005) if side == "sell" else 0.0
    return commission + transfer + stamp


def run_group(mkt, strat, start_idx, end_idx, capital=10000.0):
    slip = float(strat.get("slippage_bp", 5)) / 10000.0
    rebalance = int(strat.get("rebalance_days", 20))
    pct_each = float(strat.get("position_pct_each", 0.35))
    cash = capital
    holdings = {}   # sym_idx -> {shares, buy_idx, div_cash_pending_tax}
    pending_cash = []  # (pay_idx, amount, sym_idx)
    trades, fees_total, equity_curve = [], 0.0, []
    signal_days = set(range(start_idx - 1, end_idx, rebalance))
    exit_ma = strat.get("exit_below_ma")

    for t in range(start_idx, end_idx + 1):
        date = mkt.dates[t]
        # 分红到账
        still = []
        for pay_idx, amt, si in pending_cash:
            if pay_idx <= t:
                cash += amt
            else:
                still.append((pay_idx, amt, si))
        pending_cash = still
        # 公司行为(除权日): 持仓增股/登记分红
        for si, cash_ps, bonus, pay_idx in mkt.actions.get(t, []):
            if si in holdings:
                h = holdings[si]
                if bonus:
                    h["shares"] = int(h["shares"] * (1 + bonus))
                if cash_ps:
                    amt = cash_ps * h["shares"] / (1 + bonus) if bonus else cash_ps * h["shares"]
                    pending_cash.append((pay_idx, amt, si))
                    h["div_received"] = h.get("div_received", 0.0) + amt
        # 调仓执行: 信号日t-1
        if (t - 1) in signal_days:
            targets = select(mkt, t - 1, strat)
            target_set = {i for i, _ in targets[:int(strat.get("top_n", 2))]}
            # 卖出不在目标内/跌破均线者(T+1: 买入日<t)
            for si in list(holdings):
                h = holdings[si]
                sell = si not in target_set
                if not sell and exit_ma:
                    ma = np.nanmean(mkt.adj_ff[max(0, t - int(exit_ma)):t, si])
                    if mkt.adj_ff[t - 1, si] <= ma:
                        sell = True
                if not sell or h["buy_idx"] >= t:
                    continue
                px = mkt.open[t, si]
                if np.isnan(px) or (not np.isnan(mkt.lower[t, si]) and px <= mkt.lower[t, si] + 0.005):
                    continue  # 停牌/跌停不可卖, 顺延
                px_exec = px * (1 - slip)
                value = px_exec * h["shares"]
                fee = _fees(value, "sell", date)
                hold_days = t - h["buy_idx"]
                div = h.get("div_received", 0.0)
                tax_rate = 0.20 if hold_days <= 30 else (0.10 if hold_days <= 365 else 0.0)
                div_tax = div * tax_rate
                cash += value - fee - div_tax
                fees_total += fee + div_tax
                trades.append({"date": date, "symbol": mkt.symbols[si], "side": "sell",
                               "shares": h["shares"], "price": round(px_exec, 3),
                               "fee": round(fee + div_tax, 2)})
                del holdings[si]
            # 买入目标(按排序, 100股整手, 涨停/停牌跳过顺延下一候选)
            equity_now = cash + sum(h["shares"] * mkt.close_ff[t - 1, si]
                                    for si, h in holdings.items())
            bought = len(holdings)
            for si, _score in targets:
                if bought >= int(strat.get("top_n", 2)):
                    break
                if si in holdings:
                    continue
                px = mkt.open[t, si]
                if np.isnan(px) or (not np.isnan(mkt.upper[t, si]) and px >= mkt.upper[t, si] - 0.005):
                    continue
                px_exec = px * (1 + slip)
                budget = min(equity_now * pct_each, cash * 0.99)
                shares = int(budget / px_exec / 100) * 100
                if shares < 100:
                    continue
                value = px_exec * shares
                fee = _fees(value, "buy", date)
                if value + fee > cash:
                    shares -= 100
                    if shares < 100:
                        continue
                    value = px_exec * shares; fee = _fees(value, "buy", date)
                cash -= value + fee
                fees_total += fee
                holdings[si] = {"shares": shares, "buy_idx": t, "div_received": 0.0}
                bought += 1
                trades.append({"date": date, "symbol": mkt.symbols[si], "side": "buy",
                               "shares": shares, "price": round(px_exec, 3),
                               "fee": round(fee, 2)})
        equity = cash + sum(h["shares"] * mkt.close_ff[t, si] for si, h in holdings.items())
        equity_curve.append((date, equity))
    # 期末按收盘市值结算, 扣预估卖出费用
    end_date = mkt.dates[end_idx]
    est_fee = 0.0
    for si, h in holdings.items():
        est_fee += _fees(h["shares"] * mkt.close_ff[end_idx, si], "sell", end_date)
    final = equity_curve[-1][1] - est_fee
    eq = np.array([e for _, e in equity_curve])
    peak = np.maximum.accumulate(eq)
    max_dd = float(np.max(1 - eq / peak)) if len(eq) else 0.0
    return {"start": mkt.dates[start_idx], "end": end_date,
            "final_equity": round(final, 2), "profit": round(final - capital, 2),
            "return_pct": round((final / capital - 1) * 100, 2),
            "max_drawdown_pct": round(max_dd * 100, 2),
            "trades": len(trades), "fees": round(fees_total + est_fee, 2),
            "trade_list": trades,
            "equity_curve": [(d, round(e, 2)) for d, e in equity_curve]}


def bimonthly_groups(mkt):
    groups = []
    for year in range(2017, 2023):
        for m in (1, 3, 5, 7, 9, 11):
            start = f"{year}-{m:02d}-01"
            end_m, end_y = (m + 2, year) if m <= 10 else (1, year + 1)
            end = f"{end_y}-{end_m:02d}-01"
            idx = [i for i, d in enumerate(mkt.dates) if start <= d < end]
            if idx:
                groups.append((idx[0], idx[-1]))
    return groups


def run_backtest(mkt, strat):
    errs = validate_strategy(strat)
    if errs:
        return {"ok": False, "errors": errs}
    results = []
    for s, e in bimonthly_groups(mkt):
        r = run_group(mkt, strat, s, e)
        hs = [mkt.hs300.get(mkt.dates[i]) for i in (s, e)]
        r["hs300_return_pct"] = round((hs[1] / hs[0] - 1) * 100, 2) if all(hs) else None
        results.append(r)
    profits = [r["profit"] for r in results]
    total = sum(profits)
    return {"ok": True, "strategy": strat, "groups": results,
            "summary": {
                "total_profit": round(total, 2),
                "profit_ex_best_group": round(total - max(profits), 2),
                "win_groups": sum(1 for p in profits if p > 0),
                "groups": len(results),
                "total_trades": sum(r["trades"] for r in results),
                "total_fees": round(sum(r["fees"] for r in results), 2),
                "worst_drawdown_pct": max(r["max_drawdown_pct"] for r in results),
                "avg_group_return_pct": round(float(np.mean([r["return_pct"] for r in results])), 2),
                "hs300_avg_group_return_pct": round(float(np.mean(
                    [r["hs300_return_pct"] for r in results if r["hs300_return_pct"] is not None])), 2),
            },
            "caliber": "1万元/组独立账户, 100股整手, T+1, 佣金万一最低5元, 历史印花税, "
                       f"滑点{strat.get('slippage_bp',5)}bp双边, 前日信号次日开盘, "
                       "涨停不买/跌停不卖/停牌不可成交, 分红到账+红利税按持有期, 期末市值扣预估卖出费"}
