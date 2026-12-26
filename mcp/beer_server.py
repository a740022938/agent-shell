"""Beer：虚拟酿酒车间的 MCP 插头（只读版）。

把虚拟酒厂后端（FastAPI，默认 127.0.0.1:8000）的接口包成「人话工具」，
壳里的 AI 用这些工具当酿酒员工——看锅、看该测什么、看什么时候能出厂。

协议：stdio，每行一个 JSON-RPC 2.0 消息；日志走 stderr，stdout 只放协议消息。
启动（config.json → mcp.servers.beer）：
    D:\\agent-shell\\venv\\Scripts\\python.exe D:\\agent-shell\\mcp\\beer_server.py

环境变量：
    BEER_API    后端地址，默认 http://127.0.0.1:8000
    BEER_TIMEOUT 单次请求秒数，默认 15
    BEER_TOKEN  预留：强制登录打开后填登录令牌（v1 只读，暂时不用）

自检：python beer_server.py --selftest 会把每个工具按当前库跑一遍。
"""
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request

BASE = (os.environ.get("BEER_API") or "http://127.0.0.1:8000").rstrip("/")
TIMEOUT = float(os.environ.get("BEER_TIMEOUT") or 15)
TOKEN = os.environ.get("BEER_TOKEN") or ""

# 本机回环必须绕过系统代理，否则会被代理劫持成 503
_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))

STATUS_HINT = {
    "created": "待投料",
    "boiling": "煮沸中",
}


class ApiError(RuntimeError):
    pass


def api(path, method="GET", payload=None):
    url = BASE + path
    data = None
    headers = {"Accept": "application/json"}
    if payload is not None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json"
    if TOKEN:
        headers["Authorization"] = "Bearer " + TOKEN
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with _OPENER.open(req, timeout=TIMEOUT) as resp:
            raw = resp.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", "replace")
        detail = raw
        try:
            body = json.loads(raw)
            if isinstance(body, dict) and isinstance(body.get("detail"), str):
                detail = body["detail"]
        except json.JSONDecodeError:
            pass
        raise ApiError(f"接口 {path} 返回 {exc.code}：{detail}") from exc
    except urllib.error.URLError as exc:
        raise ApiError(
            f"连不上虚拟酒厂后端（{BASE}）：{exc.reason}。先确认后端在跑（scripts\\start-dev.ps1）。"
        ) from exc
    if not raw.strip():
        return {}
    return json.loads(raw)


def num(value, digits=1, suffix=""):
    if value is None or value == "":
        return "—"
    try:
        return f"{round(float(value), digits)}{suffix}"
    except (TypeError, ValueError):
        return f"{value}{suffix}"


def status_label(row):
    return row.get("status_label") or row.get("status") or "未知"


def human_event(step, detail_raw):
    """批次事件里的 detail 是一坨 JSON，翻成一句人话。"""
    try:
        d = json.loads(detail_raw) if isinstance(detail_raw, str) else (detail_raw or {})
    except json.JSONDecodeError:
        return str(detail_raw)[:60]
    if not isinstance(d, dict):
        return str(detail_raw)[:60]
    bits = []
    if "temperature_c" in d:
        bits.append(f"温度 {num(d['temperature_c'])} °C")
    if "volume_l" in d:
        bits.append(f"体积 {num(d['volume_l'], 0)} L")
    if d.get("boil_elapsed_minutes"):
        bits.append(f"已沸腾 {num(d['boil_elapsed_minutes'])} 分钟")
    if d.get("elapsed_minutes"):
        bits.append(f"已进行 {num(d['elapsed_minutes'])} 分钟")
    if d.get("evaporation_l"):
        bits.append(f"蒸发 {num(d['evaporation_l'])} L")
    if d.get("power_on") and d.get("power_kw"):
        bits.append(f"加热 {num(d['power_kw'], 0)} kW 已开")
    elif d.get("heating") is False:
        bits.append("未加热")
    return f"{step}：" + "，".join(bits) if bits else step


def latest_batch_id():
    rows = api("/api/production/batch-index").get("rows") or []
    if not rows:
        raise ApiError("库里还没有批次。")
    return int(rows[0]["batch_id"])


def plant_status():
    health = api("/api/health")
    mode = "正式库" if health.get("data_mode") == "production" else "演示库"
    index = api("/api/production/batch-index")
    rows = index.get("rows") or []
    queue = api("/api/production/measurement-queue").get("items") or []
    buckets = {}
    for row in rows:
        buckets[status_label(row)] = buckets.get(status_label(row), 0) + 1
    if not rows:
        return f"后端在跑（{mode}），库里还没有批次。先新建配方，再建一锅。"
    lines = [f"后端在跑（{mode}），共 {len(rows)} 支批次。"]
    order = ["待投料", "煮沸中", "发酵中", "待出罐", "已出罐", "已出库"]
    seen = [k for k in order if k in buckets] + [k for k in buckets if k not in order]
    lines.append("按状态：" + "、".join(f"{k} {buckets[k]} 支" for k in seen))
    lines.append(f"现场待补测窗口共 {len(queue)} 条。")
    newest = rows[0]
    lines.append(
        f"最新一锅是 #{newest['batch_id']}「{newest.get('recipe_name')}」，{status_label(newest)}，"
        f"待测 {newest.get('pending_measures')}/{newest.get('total_windows')}。"
    )
    return "\n".join(lines)


def list_batches(limit=10):
    rows = api("/api/production/batch-index").get("rows") or []
    if not rows:
        return "库里还没有批次。"
    lines = []
    for row in rows[: max(1, int(limit))]:
        lines.append(
            f"#{row['batch_id']} · {row.get('recipe_name')} · {status_label(row)} · "
            f"{num(row.get('batch_volume_l'), 0)} L · 待测 {row.get('pending_measures')}/"
            f"{row.get('total_windows')} · {row.get('fermentation_note') or ''}"
        )
    if len(rows) > len(lines):
        lines.append(f"（还有 {len(rows) - len(lines)} 支更早的，用 limit 放开）")
    return "\n".join(lines)


def batch_overview(batch_id=None):
    bid = int(batch_id or latest_batch_id())
    detail = api(f"/api/production/batches/{bid}")
    activity = api(f"/api/production/batches/{bid}/activity")
    state_text = activity.get("status_label") or STATUS_HINT.get(detail.get("status")) or detail.get("status")
    lines = [
        f"#{bid}「{detail.get('recipe_name')}」（{detail.get('style')}）",
        f"状态：{state_text}",
        f"容量：{num(detail.get('batch_volume_l'), 0)} L　配方："
        f"{detail.get('recipe_family_key') or '—'} {detail.get('recipe_version_display') or ''}",
    ]
    stages = activity.get("stages") or []
    done = [s["label"] for s in stages if s.get("done")]
    todo = [s["label"] for s in stages if not s.get("done")]
    if done:
        lines.append("走过的阶段：" + "、".join(done))
    if todo:
        lines.append("还差：" + "、".join(todo[:6]) + ("…" if len(todo) > 6 else ""))
    events = detail.get("events") or []
    if events:
        lines.append("最近流水：")
        for event in events[-3:]:
            lines.append(f"  · {human_event(event.get('step'), event.get('detail'))}")
    hint = activity.get("next_hint")
    if hint:
        lines.append("下一步：" + hint)
    return "\n".join(lines)


def batch_next_steps(batch_id=None):
    bid = int(batch_id or latest_batch_id())
    activity = api(f"/api/production/batches/{bid}/activity")
    gate = api(f"/api/production/batches/{bid}/recipe-gate")
    queue = api("/api/production/measurement-queue").get("items") or []
    carbonation = api(f"/api/production/batches/{bid}/carbonation")
    lines = [f"#{bid} 现在该做什么："]
    step = 1
    if gate.get("message"):
        lines.append(f"{step}. {gate['message']}")
        step += 1
    if activity.get("next_hint"):
        lines.append(f"{step}. {activity['next_hint']}")
        step += 1
    mine = [item for item in queue if int(item.get("batch_id")) == bid]
    if mine:
        lines.append(f"{step}. 现场要量的（{len(mine)} 条）：")
        for item in mine[:4]:
            fields = "、".join(item.get("required_fields") or [])
            lines.append(
                f"   · {item.get('label')}（{item.get('stage')}）{item.get('action')}，"
                f"记 {fields}，用来反算「{item.get('constant_label')}」"
            )
        step += 1
    if carbonation.get("message"):
        lines.append(f"{step}. {carbonation['message']}")
    return "\n".join(lines)


def release_checklist(batch_id=None):
    bid = int(batch_id or latest_batch_id())
    gate = api(f"/api/production/batches/{bid}/recipe-gate")
    readiness = api(f"/api/production/batches/{bid}/acceptance-readiness")
    carbonation = api(f"/api/production/batches/{bid}/carbonation")
    lines = [f"#{bid} 出厂/验收检查："]
    lines.append(
        f"配方闸口：{gate.get('state_label')}（{'拦下' if gate.get('blocking') else '放行'}）——{gate.get('message')}"
    )
    records = carbonation.get("records") or []
    if records:
        lines.append(f"碳化记录：{len(records)} 条；{carbonation.get('message') or ''}")
    else:
        lines.append(f"碳化：{carbonation.get('message')}")
    lines.append(
        f"首锅验收：8 项里已满足 {readiness.get('met')}/{readiness.get('total')}，"
        f"{'已达标' if readiness.get('ready') else '未达标'}。"
    )
    for item in readiness.get("items") or []:
        if item.get("status") != "已满足":
            lines.append(f"  · 缺【{item.get('label')}】{item.get('detail')}")
    return "\n".join(lines)


def batch_cost(batch_id=None):
    bid = int(batch_id or latest_batch_id())
    cost = api(f"/api/production/batches/{bid}/cost")
    lines = [f"#{bid}「{cost.get('recipe_name')}」成本："]
    for section in cost.get("sections") or []:
        lines.append(f"  · {section.get('label')}：{num(section.get('subtotal'), 2)} 元")
    lines.append(
        f"合计 {num(cost.get('total'), 2)} 元；每升 {num(cost.get('cost_per_liter'), 3)} 元"
        f"（分母：{cost.get('volume_basis')} {num(cost.get('volume_l'), 0)} L）"
    )
    if cost.get("missing_count"):
        lines.append(f"有 {cost['missing_count']} 项还没单价（占位为待补，未计入小计）。")
    if not cost.get("complete"):
        lines.append("成本单未齐，先补单价再谈每升。")
    for note in cost.get("notes") or []:
        lines.append("注：" + str(note))
    return "\n".join(lines)


def list_recipes():
    recipes = api("/api/production/recipes")
    if not recipes:
        return "库里还没有配方。"
    families = {}
    for recipe in recipes:
        families.setdefault(recipe.get("family_key") or "（无族）", []).append(recipe)
    label = {
        "published": "在用",
        "draft": "草稿",
        "archived": "已归档",
        "legacy_unversioned": "历史未编号",
    }
    lines = []
    for key, versions in families.items():
        active = [r for r in versions if r.get("status") == "published"]
        head = key if not active else f"{key}｜在用：{active[0].get('name')}"
        lines.append(head)
        for recipe in sorted(versions, key=lambda r: (r.get("status") != "published", r.get("id"))):
            lines.append(
                f"  · #{recipe['id']} {recipe['name']}｜版本 {recipe.get('version_label') or '—'}｜"
                f"{label.get(recipe.get('status'), recipe.get('status'))}｜"
                f"{num(recipe.get('batch_volume_l'), 0)} L"
            )
        if not active:
            lines.append("  ! 这一族没有「在用」版本，新建这一款前要先发布一版。")
    return "\n".join(lines)


def measurement_queue(limit=8):
    payload = api("/api/production/measurement-queue")
    items = payload.get("items") or []
    if not items:
        return "现场没有待补测的窗口。"
    lines = [f"全厂待补测 {len(items)} 条（列前 {min(len(items), int(limit))} 条）："]
    for item in items[: int(limit)]:
        lines.append(
            f"· #{item.get('batch_id')} {item.get('label')}（{item.get('stage')}）："
            f"{item.get('status')} → {item.get('action')}，间隔 {item.get('sample_interval_min')} 分钟，"
            f"要记 {'、'.join(item.get('required_fields') or [])}"
        )
    return "\n".join(lines)


def finished_goods():
    payload = api("/api/production/finished-goods")
    rows = payload.get("rows") or []
    if not rows:
        return payload.get("summary") or "成品仓还是空的。"
    lines = [
        payload.get("summary") or "",
        f"库存 {payload.get('total_packaged_units')} 件 / 出库 {payload.get('total_shipped_units')} 件 /"
        f" 在库 {payload.get('total_remaining_units')} 件（{num(payload.get('total_remaining_volume_l'))} L）",
    ]
    for row in rows[:8]:
        lines.append(
            f"· #{row.get('batch_id')} {row.get('recipe_name')}｜{row.get('container_spec_label') or row.get('container_kind')}"
            f"｜在库 {row.get('remaining_units')} 件｜碳化 {row.get('carbonation_label') or '—'}"
        )
    return "\n".join(line for line in lines if line)


def constants_summary():
    payload = api("/api/production/model-constants")
    constants = payload.get("constants") or []
    if not constants:
        return "没有常数台账。"
    uncalibrated = [c for c in constants if not c.get("calibrated")]
    lines = [f"常数台账 {len(constants)} 项，其中 {len(uncalibrated)} 项还是参考值："]
    for constant in uncalibrated[:8]:
        lines.append(
            f"· {constant.get('label')}（{constant.get('key')}）= {constant.get('value')} "
            f"{constant.get('unit')}，管「{constant.get('applied_to')}」"
        )
    if len(uncalibrated) > 8:
        lines.append(f"（还有 {len(uncalibrated) - 8} 项）")
    return "\n".join(lines)


TOOLS = [
    {
        "name": "plant_status",
        "description": "整个酒厂现在什么情况：后端在跑吗、连的是正式库还是演示库、几支批次、多少条待补测。先看这个再决定下一步。",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "list_batches",
        "description": "列出最近几支批次：编号、酒名、状态、容量、待补测窗口数。",
        "inputSchema": {
            "type": "object",
            "properties": {"limit": {"type": "integer", "description": "列几支，默认 10"}},
        },
    },
    {
        "name": "batch_overview",
        "description": "某一锅的现状：状态、容量、配方版本、走过哪些阶段、还差哪些、最近三条流水、下一步该干嘛。",
        "inputSchema": {
            "type": "object",
            "properties": {"batch_id": {"type": "integer", "description": "批次号，不填用最新一锅"}},
        },
    },
    {
        "name": "batch_next_steps",
        "description": "这一锅眼下要做的几件事：配方闸口怎么说的、工艺下一步、现场要量哪几个窗口、碳化登记了什么。",
        "inputSchema": {
            "type": "object",
            "properties": {"batch_id": {"type": "integer", "description": "批次号，不填用最新一锅"}},
        },
    },
    {
        "name": "release_checklist",
        "description": "这锅能不能出厂、首锅验收还差什么：配方闸口、碳化、八项验收逐条说缺口。老板要签字前先看这个。",
        "inputSchema": {
            "type": "object",
            "properties": {"batch_id": {"type": "integer", "description": "批次号，不填用最新一锅"}},
        },
    },
    {
        "name": "batch_cost",
        "description": "这锅花了多少钱：物料、能耗、包装三段小计、合计、每升、还差几项单价。单价是参考价，不是采购实价。",
        "inputSchema": {
            "type": "object",
            "properties": {"batch_id": {"type": "integer", "description": "批次号，不填用最新一锅"}},
        },
    },
    {
        "name": "list_recipes",
        "description": "配方目录：按酒族列出每个版本、在用还是草稿、容量；哪一族没有在用版本会直接点出来。",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "measurement_queue",
        "description": "全厂现场还差哪些实测：哪一锅、量什么、间隔多久、要记哪几个数、用来反算哪个常数。",
        "inputSchema": {
            "type": "object",
            "properties": {"limit": {"type": "integer", "description": "列几条，默认 8"}},
        },
    },
    {
        "name": "finished_goods",
        "description": "成品仓：进了多少件货、出了多少、在库多少，按批次列容器与碳化状态。",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "constants_summary",
        "description": "模型常数台账：哪些还是参考值、各管什么。要判断预测准不准先看这里。",
        "inputSchema": {"type": "object", "properties": {}},
    },
]


def call_tool(name, args):
    args = args or {}
    if name == "plant_status":
        return plant_status()
    if name == "list_batches":
        return list_batches(args.get("limit", 10))
    if name == "batch_overview":
        return batch_overview(args.get("batch_id"))
    if name == "batch_next_steps":
        return batch_next_steps(args.get("batch_id"))
    if name == "release_checklist":
        return release_checklist(args.get("batch_id"))
    if name == "batch_cost":
        return batch_cost(args.get("batch_id"))
    if name == "list_recipes":
        return list_recipes()
    if name == "measurement_queue":
        return measurement_queue(args.get("limit", 8))
    if name == "finished_goods":
        return finished_goods()
    if name == "constants_summary":
        return constants_summary()
    raise KeyError(name)


def reply(mid, result=None, error=None):
    msg = {"jsonrpc": "2.0", "id": mid}
    if error is not None:
        msg["error"] = error
    else:
        msg["result"] = result
    sys.stdout.write(json.dumps(msg, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def serve():
    for stream in (sys.stdin, sys.stdout):
        try:
            stream.reconfigure(encoding="utf-8")
        except Exception:  # noqa: BLE001
            pass
    print(f"beer MCP server 起来了（后端 {BASE}）", file=sys.stderr, flush=True)
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except json.JSONDecodeError:
            continue
        mid = msg.get("id")
        method = msg.get("method")
        if method is None:
            continue
        if method == "initialize":
            reply(
                mid,
                {
                    "protocolVersion": msg.get("params", {}).get("protocolVersion") or "2025-06-18",
                    "capabilities": {"tools": {}},
                    "serverInfo": {"name": "beer", "version": "0.1"},
                },
            )
        elif method == "notifications/initialized":
            continue
        elif method == "ping":
            reply(mid, {})
        elif method == "tools/list":
            reply(mid, {"tools": TOOLS})
        elif method == "tools/call":
            params = msg.get("params") or {}
            name = params.get("name")
            try:
                text = call_tool(name, params.get("arguments") or {})
            except KeyError:
                reply(mid, error={"code": -32602, "message": f"没有这个工具：{name}"})
            except ApiError as exc:
                reply(mid, {"content": [{"type": "text", "text": str(exc)}], "isError": True})
            except Exception as exc:  # noqa: BLE001
                reply(mid, {"content": [{"type": "text", "text": f"{type(exc).__name__}: {exc}"}], "isError": True})
            else:
                reply(mid, {"content": [{"type": "text", "text": text}], "isError": False})
        else:
            reply(mid, error={"code": -32601, "message": f"不支持的方法：{method}"})


def selftest():
    for stream in (sys.stdout,):
        try:
            stream.reconfigure(encoding="utf-8")
        except Exception:  # noqa: BLE001
            pass
    for tool in TOOLS:
        name = tool["name"]
        print(f"\n===== {name} =====")
        try:
            print(call_tool(name, {}))
        except Exception as exc:  # noqa: BLE001
            print(f"[失败] {type(exc).__name__}: {exc}")


if __name__ == "__main__":
    if "--selftest" in sys.argv:
        selftest()
    else:
        serve()
