"""SUSU Quant Lab 后端: 标准库HTTP + 回测引擎 + 三层模型 + SUSU指挥官接口。

运行: python server.py [port]   (需 pandas/pyarrow/numpy)
数据目录: 环境变量 A_SHARE_DATA_DIR, 默认 ~/workspace/a-share-unadjusted
Key不落盘: 模型配置由前端localStorage保存, 请求随传随用。
SUSU agent接口契约见 docs/SUSU_AGENT_API.md (任务队列/状态回写, 后续接任务桥)。
"""
import json, os, sys, time, uuid, threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import engine, models, tools

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FRONTEND = os.path.join(ROOT, "frontend")
RUNS_DIR = os.path.join(ROOT, "runs")
os.makedirs(RUNS_DIR, exist_ok=True)

_mkt = None
_mkt_lock = threading.Lock()

# ---- SUSU指挥官状态(内存+落盘runs/susu_state.json, 不含任何Key) ----
STATE_PATH = os.path.join(RUNS_DIR, "susu_state.json")
_state_lock = threading.Lock()

def load_state():
    if os.path.exists(STATE_PATH):
        try:
            return json.load(open(STATE_PATH))
        except Exception:
            pass
    return {"tasks": [], "decisions": [], "layer_status": {
        "opus": "idle", "sonnet": "idle", "worker": "idle", "susu": "online"},
        "log": []}

def save_state(st):
    with _state_lock:
        json.dump(st, open(STATE_PATH, "w"), ensure_ascii=False, indent=1)

STATE = load_state()

def log_event(msg):
    STATE["log"] = ([{"ts": time.strftime("%Y-%m-%d %H:%M:%S"), "msg": msg}]
                    + STATE["log"])[:100]
    save_state(STATE)

def get_market():
    global _mkt
    with _mkt_lock:
        if _mkt is None:
            log_event("SUSU: 加载行情矩阵(2016-2022, 封存集不加载)")
            _mkt = engine.Market()
            log_event(f"SUSU: 数据就绪 {_mkt.coverage}")
    return _mkt


ACCEPTANCE_8 = [
    {"item": "1 每日昨收/涨跌停/无限制标志", "status": "已补(派生标注)",
     "detail": "pre_close_official覆盖99.95%(公式派生, 官方逐日昨收无免费源); 涨跌停97.35%; 无涨跌幅标志p0gaps按年文件"},
    {"item": "2 每日ST/*ST/停复牌/退市整理", "status": "已补大半",
     "detail": "is_st_any已知97.33%(深市简称变更+沪市巨潮公告推导); 停牌确认31,797行, 未覆盖只标疑似; 退市整理期文件已备"},
    {"item": "3 完整公司行为", "status": "已补",
     "detail": "corporate_actions统一事件表38,606条: 分红送转/配股82例/重整, 登记日/除权日/到账日/税基/公告来源"},
    {"item": "4 完整历史股票名单", "status": "已补大半",
     "detail": "stock_master 5,601行含退市276只行情; 科创板list_date补齐中; 代码变更探针文件已备"},
    {"item": "5 开盘集合竞价成交量", "status": "缺失(已标注)",
     "detail": "无合法免费源; 回测用保守开盘撮合假设(开盘价±滑点), 不是实际成交"},
    {"item": "6 2016-2022原始财报PIT", "status": "试点中",
     "detail": "东财三表为最新修订值禁止配首次公告日回测; 巨潮PDF原始值管线两家验证通过, 批量分批推进"},
    {"item": "7 历史行业/流通股本", "status": "探针/部分",
     "detail": "总股本市值覆盖98.67%; 历史行业分类与流通股本文件在p1/, 带生效日期口径核查中"},
    {"item": "8 ETF/沪深300全收益", "status": "已备",
     "detail": "p2/ ETF日线与分红、沪深300全收益指数文件已备; 本引擎基准暂用沪深300价格指数"},
]


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _json(self, obj, code=200):
        body = json.dumps(obj, ensure_ascii=False, default=str).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.end_headers()
        self.wfile.write(body)

    def do_OPTIONS(self):
        self._json({})

    def do_GET(self):
        path = urlparse(self.path).path
        if path == "/api/health":
            return self._json({"ok": True, "app": "susu-quant-lab",
                               "market_loaded": _mkt is not None})
        if path == "/api/data/coverage":
            m = get_market()
            return self._json({"coverage": m.coverage, "acceptance_8": ACCEPTANCE_8,
                               "sealed": {"range": "2023-2025", "locked": True,
                                          "note": "封存验证集: 策略冻结前不可开启, 引擎未加载该段数据"}})
        if path == "/api/tools/list":
            return self._json({"tools": tools.TOOL_DEFS})
        if path == "/api/presets":
            return self._json({"models": models.PRESETS, "factors": engine.FACTOR_DEFS,
                               "default_strategy": engine.DEFAULT_STRATEGY})
        if path == "/api/susu/state":
            return self._json(STATE)
        if path == "/api/runs":
            runs = []
            for f in sorted(os.listdir(RUNS_DIR), reverse=True):
                if f.startswith("run_") and f.endswith(".json"):
                    try:
                        d = json.load(open(os.path.join(RUNS_DIR, f)))
                        runs.append({"id": f[4:-5], "name": d.get("strategy", {}).get("name"),
                                     "summary": d.get("summary"), "ts": d.get("ts"),
                                     "decision": d.get("decision")})
                    except Exception:
                        pass
            return self._json({"runs": runs[:50]})
        # 静态前端
        rel = "index.html" if path in ("/", "") else path.lstrip("/")
        fp = os.path.join(FRONTEND, rel)
        if os.path.isfile(fp) and os.path.abspath(fp).startswith(FRONTEND):
            ctype = {"html": "text/html", "js": "text/javascript",
                     "css": "text/css", "json": "application/json"}.get(
                         rel.rsplit(".", 1)[-1], "application/octet-stream")
            self.send_response(200)
            self.send_header("Content-Type", ctype + "; charset=utf-8")
            self.end_headers()
            self.wfile.write(open(fp, "rb").read())
            return
        self._json({"error": "not found"}, 404)

    def do_POST(self):
        path = urlparse(self.path).path
        try:
            body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
        except Exception:
            return self._json({"error": "bad json"}, 400)

        if path == "/api/backtest":
            if body.get("dataset") == "sealed":
                return self._json({"error": "封存集2023-2025已锁定: 策略冻结并经luily批准后才可开启"}, 403)
            strat = body.get("strategy") or engine.DEFAULT_STRATEGY
            STATE["layer_status"]["susu"] = "backtesting"; save_state(STATE)
            r = engine.run_backtest(get_market(), strat)
            STATE["layer_status"]["susu"] = "online"; save_state(STATE)
            if r.get("ok"):
                rid = time.strftime("%Y%m%d%H%M%S") + "_" + uuid.uuid4().hex[:6]
                r["id"] = rid; r["ts"] = time.strftime("%Y-%m-%d %H:%M:%S")
                json.dump(r, open(os.path.join(RUNS_DIR, f"run_{rid}.json"), "w"),
                          ensure_ascii=False, default=str)
                log_event(f"SUSU: 回测完成 {strat.get('name')} 总盈亏{r['summary']['total_profit']}元")
            return self._json(r)

        if path == "/api/iterate":
            """一轮迭代闭环: Opus出策略 -> Sonnet校验 -> 回测 -> 结果回喂Opus点评。
            body: {configs:{opus,sonnet,worker}, brief:研究简报, prev_summary:上轮结果}"""
            cfgs = body.get("configs", {})
            brief = body.get("brief", "为1万元A股纯多头账户设计低换手、机制明确的策略")
            prev = body.get("prev_summary")
            steps = []
            STATE["layer_status"]["opus"] = "working"; save_state(STATE)
            sys_opus = ("你是量化研究员与质疑者的合体: 先多空辩论, 再给出最终策略。"
                        + models.STRATEGY_SCHEMA_HINT)
            user_opus = brief + (f"\n上轮回测结果: {json.dumps(prev, ensure_ascii=False)}"
                                 "\n请针对上轮问题改方向, 不要只调参数。" if prev else "")
            r1 = models.chat(cfgs.get("opus", {"mock": True}), sys_opus, user_opus)
            STATE["layer_status"]["opus"] = "idle"; save_state(STATE)
            if r1.get("error"):
                return self._json({"error": "Opus层失败: " + r1["error"], "steps": steps})
            steps.append({"layer": "opus", "mock": r1.get("mock", False), "raw": r1["content"][:2000]})
            try:
                strat = models.parse_strategy_json(r1["content"])
            except Exception as e:
                return self._json({"error": f"Opus输出非合法策略JSON: {e}", "steps": steps})
            errs = engine.validate_strategy(strat)
            STATE["layer_status"]["sonnet"] = "working"; save_state(STATE)
            r2 = models.chat(cfgs.get("sonnet", {"mock": True}),
                             "你是风控校验员, 审查策略的经济机制、换手成本、过拟合风险, "
                             "输出JSON {verdict: pass|reject, issues:[], note:''}",
                             json.dumps(strat, ensure_ascii=False))
            STATE["layer_status"]["sonnet"] = "idle"; save_state(STATE)
            steps.append({"layer": "sonnet", "mock": r2.get("mock", False), "raw": r2.get("content", "")[:2000]})
            if errs:
                return self._json({"verdict": "reject", "errors": errs,
                                   "strategy": strat, "steps": steps})
            bt = engine.run_backtest(get_market(), strat)
            steps.append({"layer": "backtest", "summary": bt.get("summary")})
            rid = time.strftime("%Y%m%d%H%M%S") + "_" + uuid.uuid4().hex[:6]
            bt["id"] = rid; bt["ts"] = time.strftime("%Y-%m-%d %H:%M:%S")
            json.dump(bt, open(os.path.join(RUNS_DIR, f"run_{rid}.json"), "w"),
                      ensure_ascii=False, default=str)
            STATE["decisions"] = ([{"id": rid, "name": strat.get("name"),
                                     "summary": bt.get("summary"), "status": "pending",
                                     "ts": bt["ts"]}] + STATE["decisions"])[:50]
            log_event(f"SUSU: 迭代一轮完成 {strat.get('name')}, 待luily判定")
            save_state(STATE)
            return self._json({"verdict": "pass", "strategy": strat,
                               "backtest": bt, "steps": steps})

        if path == "/api/tools/call":
            # 数据查询工具: 模型按需查, 只返回摘要统计
            return self._json({"result": tools.call_tool(body.get("name", ""),
                                                         body.get("args", {}))})
        if path == "/api/model/chat":
            cfg = body.get("config", {})
            return self._json(models.chat(cfg, body.get("system", ""), body.get("user", "")))

        # ---- SUSU agent接口(任务队列/状态回写) ----
        if path == "/api/susu/tasks":
            task = {"id": uuid.uuid4().hex[:8], "title": body.get("title", ""),
                    "kind": body.get("kind", "general"), "status": "queued",
                    "created": time.strftime("%Y-%m-%d %H:%M:%S"),
                    "payload": body.get("payload", {})}
            STATE["tasks"] = ([task] + STATE["tasks"])[:100]
            log_event(f"SUSU: 新任务入队 {task['title']}")
            save_state(STATE)
            return self._json(task)
        if path == "/api/susu/tasks/update":
            for t in STATE["tasks"]:
                if t["id"] == body.get("id"):
                    t["status"] = body.get("status", t["status"])
                    t["result"] = body.get("result")
                    t["updated"] = time.strftime("%Y-%m-%d %H:%M:%S")
                    log_event(f"SUSU: 任务{t['title']} -> {t['status']}")
                    save_state(STATE)
                    return self._json(t)
            return self._json({"error": "task not found"}, 404)
        if path == "/api/susu/decide":
            for d in STATE["decisions"]:
                if d["id"] == body.get("id"):
                    d["status"] = body.get("decision", "pending")  # approved|rejected|iterate
                    log_event(f"luily判定: {d['name']} -> {d['status']}")
                    save_state(STATE)
                    return self._json(d)
            return self._json({"error": "decision not found"}, 404)
        if path == "/api/susu/layer_status":
            STATE["layer_status"].update(body.get("status", {}))
            save_state(STATE)
            return self._json(STATE["layer_status"])

        self._json({"error": "not found"}, 404)


if __name__ == "__main__":
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8765
    print(f"SUSU Quant Lab http://0.0.0.0:{port}")
    ThreadingHTTPServer(("0.0.0.0", port), Handler).serve_forever()
