"""Beer：虚拟酿酒车间的 MCP 插头。

把虚拟酒厂后端（FastAPI，默认 127.0.0.1:8000）的接口包成「人话工具」，
壳里的 AI 用这些工具当酿酒员工——看锅、看该测什么、看什么时候能出厂，
也能为三闸口（投料/出罐/出库）提申请单，但批准权只在人手里。

协议：stdio，每行一个 JSON-RPC 2.0 消息；日志走 stderr，stdout 只放协议消息。
启动（config.json → mcp.servers.beer）：
    D:\\agent-shell\\venv\\Scripts\\python.exe D:\\agent-shell\\mcp\\beer_server.py

环境变量：
    BEER_API    后端地址，默认 http://127.0.0.1:8000
    BEER_TIMEOUT 单次请求秒数，默认 15
    BEER_TOKEN  预留：已有令牌可直接填，省一次登录
    BEER_AI_USER AI 账号名，默认 assistant（角色必须是 assistant）
    BEER_AI_PASSWORD AI 账号口令；不配则只能看、提不了申请

自检：python beer_server.py --selftest 会把每个只读工具按当前库跑一遍。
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
AI_USER = os.environ.get("BEER_AI_USER") or "assistant"
AI_PASSWORD = os.environ.get("BEER_AI_PASSWORD") or ""

# 本机回环必须绕过系统代理，否则会被代理劫持成 503
_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))

# 登录态：口令换令牌，进程内缓存；遇到 401 自动重登一次
_SESSION = {"token": TOKEN}

STATUS_HINT = {
    "created": "待投料",
    "boiling": "煮沸中",
}


class ApiError(RuntimeError):
    pass


def _request(path, method="GET", payload=None, token=None):
    url = BASE + path
    data = None
    headers = {"Accept": "application/json"}
    if payload is not None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json"
    if token:
        headers["Authorization"] = "Bearer " + token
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


def api(path, method="GET", payload=None):
    """只读/常规调用：带当前令牌，401 时用 AI 账号口令重登一次再试。"""
    token = _SESSION.get("token") or ""
    try:
        return _request(path, method, payload, token)
    except ApiError as error:
        if "返回 401" not in str(error) or not AI_PASSWORD:
            raise
        token = login(force=True)
        return _request(path, method, payload, token)


def login(force=False):
    """用酿酒助手账号换令牌；令牌只在进程内存里，不落盘。"""
    if _SESSION.get("token") and not force:
        return _SESSION["token"]
    if not AI_PASSWORD:
        raise ApiError(
            "没配 AI 账号口令：请在插头环境变量里设 BEER_AI_USER / BEER_AI_PASSWORD"
            "（账号角色必须是 assistant，才能提申请、不能直接改库）。"
        )
    body = _request(
        "/api/auth/login", "POST", {"username": AI_USER, "password": AI_PASSWORD}
    )
    token = body.get("token") or ""
    if not token:
        raise ApiError("登录没拿到令牌，检查账号口令是否对。")
    _SESSION["token"] = token
    return token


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


def _recipe_brief(row):
    label = {
        "published": "在用",
        "draft": "草稿",
        "archived": "已归档",
        "legacy_unversioned": "历史未编号",
    }.get(row.get("status"), row.get("status"))
    return (
        f"#{row.get('id')}《{row.get('name')}》版本 {row.get('version_label') or '—'}"
        f"｜{label}｜{num(row.get('batch_volume_l'), 0)} L"
    )


def create_recipe(args):
    """新建一支新酒的草稿（新酒族）。发布权不在你手上。"""
    name = (args.get("name") or "").strip()
    style = (args.get("style") or "").strip()
    family = (args.get("family_key") or "").strip()
    if not name or not style or not family:
        raise ApiError("建配方要给 name（酒名）、style（风格）、family_key（族标识，小写字母/数字/短横线）")
    body = {"name": name, "style": style, "family_key": family}
    if args.get("batch_volume_l") is not None:
        body["batch_volume_l"] = args["batch_volume_l"]
    if args.get("template_recipe_id") is not None:
        body["template_recipe_id"] = int(args["template_recipe_id"])
    login()
    row = api("/api/production/recipes", "POST", body)
    return (
        f"草稿建好了：{_recipe_brief(row)}。\n"
        "现在它只是草稿，还没有进生产线；配料/糖化程序改了也只动这份草稿。"
        "要让下一锅用它，得老板在工程台点「发布」。"
        if row.get("status") == "draft"
        else f"建好了：{_recipe_brief(row)}。"
    )


def clone_recipe(args):
    """从一个已有版本克隆出下一版草稿——改在用配方的正道。"""
    recipe_id = args.get("recipe_id")
    if recipe_id is None:
        raise ApiError("克隆要给 recipe_id（拿哪一版当底子）")
    body = {}
    if args.get("version_label"):
        body["version_label"] = str(args["version_label"])
    login()
    row = api(f"/api/production/recipes/{int(recipe_id)}/clone", "POST", body)
    return (
        f"克隆出下一版草稿：{_recipe_brief(row)}。\n"
        "在用的那一版没动过——改配料就改这份草稿，改完请老板发布。"
    )


def set_recipe_grains(args):
    """替换一份草稿的麦芽单（整表覆盖）。"""
    recipe_id = args.get("recipe_id")
    grains = args.get("grains")
    if recipe_id is None or not isinstance(grains, list) or not grains:
        raise ApiError("要给 recipe_id 和 grains（[{name, weight_kg}] 整表，会覆盖原来全部）")
    items = []
    for grain in grains:
        if not isinstance(grain, dict) or not grain.get("name") or grain.get("weight_kg") is None:
            raise ApiError("每条麦芽要 {name: 麦芽名, weight_kg: 公斤}")
        items.append({"name": str(grain["name"]), "weight_kg": float(grain["weight_kg"])})
    login()
    row = api(f"/api/production/recipes/{int(recipe_id)}/grains", "PUT", {"grains": items})
    total = sum(grain.get("weight_kg") or 0 for grain in row.get("grains") or [])
    return (
        f"改好了：{_recipe_brief(row)}，麦芽 {len(items)} 行、合计 {num(total)} kg。\n"
        "只动了这份草稿；已发布的版本是写死的，改不了。"
    )


def set_recipe_materials(args):
    """替换一份草稿的酒花/酵母/辅料表（整表覆盖）。"""
    recipe_id = args.get("recipe_id")
    materials = args.get("materials")
    if recipe_id is None or not isinstance(materials, list) or not materials:
        raise ApiError(
            "要给 recipe_id 和 materials（[{name, category, quantity, unit, stage}] 整表，会覆盖原来全部）"
        )
    items = []
    for material in materials:
        if not isinstance(material, dict) or not material.get("name"):
            raise ApiError("每条物料至少要 name；category/quantity/unit/stage 尽量照抄原有口径")
        item = {"name": str(material["name"])}
        for key in ("category", "quantity", "unit", "stage"):
            if material.get(key) is not None:
                item[key] = material[key]
        items.append(item)
    login()
    row = api(f"/api/production/recipes/{int(recipe_id)}/materials", "PUT", {"materials": items})
    kinds = {}
    for material in row.get("materials") or []:
        kinds[material.get("category") or "其他"] = kinds.get(material.get("category") or "其他", 0) + 1
    tail = "、".join(f"{k} {v} 条" for k, v in kinds.items()) or "空表"
    return (
        f"改好了：{_recipe_brief(row)}，物料 {len(items)} 行（{tail}）。\n"
        "只动了这份草稿；要进生产线还得老板发布。"
    )


KIND_TEXT = {"consume": "投料", "packaging": "出罐", "ship": "出库"}


def _describe_payload(row):
    kind = row.get("kind")
    payload = row.get("payload") or {}
    if kind == "consume":
        return "整单领料（按配方扣库存，无额外参数）"
    if kind == "packaging":
        return (
            f"放出 {num(payload.get('tapped_volume_l'))} L、装出 "
            f"{num(payload.get('packaged_volume_l'))} L、"
            f"{payload.get('unit_count', '—')} 件"
        )
    if kind == "ship":
        return f"出库 {payload.get('units', '—')} 件，渠道「{payload.get('channel', '—')}」"
    return json.dumps(payload, ensure_ascii=False)[:80]


def pending_actions(limit=20):
    rows = api(f"/api/production/action-requests?status=pending&limit={int(limit)}")
    if not rows:
        return "现在没有等人点头的申请单。三闸口（投料/出罐/出库）都干净。"
    lines = [f"有 {len(rows)} 张单子等你点头（我只能提，批不了）："]
    for row in rows:
        who = "AI" if row.get("requested_kind") == "ai" else "人"
        line = (
            f"· #{row.get('id')} 批次 #{row.get('batch_id')}「{row.get('kind_label')}」"
            f"由{who}发起（{row.get('requested_by') or '匿名'}）：{_describe_payload(row)}"
        )
        if row.get("reason"):
            line += f"；理由：{row['reason']}"
        lines.append(line)
    lines.append("这些都要在工程台「待确认」页点批准才会真执行。")
    return "\n".join(lines)


def request_action(args):
    """提一张闸口申请单；真的改库要等人批准。"""
    kind = (args.get("kind") or "").strip()
    if kind not in KIND_TEXT:
        raise ApiError("kind 只能是 consume（投料）/ packaging（出罐）/ ship（出库）")
    batch_id = args.get("batch_id") or latest_batch_id()
    payload = {}
    if kind == "packaging":
        for key in ("tapped_volume_l", "packaged_volume_l", "unit_count"):
            if args.get(key) is None:
                raise ApiError(f"出罐申请要写 {key}（放出多少升、装出多少升、几件）")
        for key in ("tapped_volume_l", "packaged_volume_l", "unit_count"):
            payload[key] = args[key]
        for key in ("container_kind", "container_volume_l", "container_spec_id", "note"):
            if args.get(key) is not None:
                payload[key] = args[key]
    elif kind == "ship":
        if args.get("units") is None or not args.get("channel"):
            raise ApiError("出库申请要写 units（几件）和 channel（卖给谁/哪个渠道）")
        payload["units"] = args["units"]
        payload["channel"] = args["channel"]
        if args.get("note") is not None:
            payload["note"] = args["note"]

    login()  # 用 assistant 账号提，申请单上才留得下「谁提的」
    body = {"kind": kind, "payload": payload}
    if args.get("reason"):
        body["reason"] = str(args["reason"])[:200]
    row = api(f"/api/production/batches/{int(batch_id)}/action-requests", "POST", body)
    return (
        f"申请 #{row.get('id')} 已提交：批次 #{row.get('batch_id')}「{row.get('kind_label')}」，"
        f"{_describe_payload(row)}。现在状态是「{row.get('status_label')}」，"
        "等老板在工程台「待确认」页点头才会真的扣库存/发货；他要是驳回，就什么都不动。"
    )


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
    {
        "name": "create_recipe",
        "description": "新建一支新酒的草稿（新酒族）。只能建草稿，进生产线要老板发布。可拿现有配方当模板借配料。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "name": {"type": "string", "description": "酒名，2–60 字，不能重名"},
                "style": {"type": "string", "description": "风格，如 American IPA / 德式小麦"},
                "family_key": {
                    "type": "string",
                    "description": "族标识：小写字母、数字、短横线，如 american-ipa",
                },
                "batch_volume_l": {"type": "number", "description": "批次容量升，100–5000，默认沿用模板"},
                "template_recipe_id": {"type": "integer", "description": "拿哪一版当模板（只借配料，不借身份）"},
            },
            "required": ["name", "style", "family_key"],
        },
    },
    {
        "name": "clone_recipe",
        "description": "把某一版克隆成下一版草稿——想改在用配方的配料就走这条，原版不动。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "recipe_id": {"type": "integer", "description": "拿哪一版当底子"},
                "version_label": {"type": "string", "description": "新版本号，如 1.2；不填自动加一"},
            },
            "required": ["recipe_id"],
        },
    },
    {
        "name": "set_recipe_grains",
        "description": "整表替换一份草稿的麦芽单。已发布的版本改不了（会被拦），只能先克隆新版本。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "recipe_id": {"type": "integer", "description": "改哪份草稿"},
                "grains": {
                    "type": "array",
                    "description": "整表覆盖：每项 {name: 麦芽名, weight_kg: 公斤}",
                    "items": {
                        "type": "object",
                        "properties": {
                            "name": {"type": "string"},
                            "weight_kg": {"type": "number"},
                        },
                        "required": ["name", "weight_kg"],
                    },
                },
            },
            "required": ["recipe_id", "grains"],
        },
    },
    {
        "name": "set_recipe_materials",
        "description": "整表替换一份草稿的酒花/酵母/辅料。已发布版本同样改不了，先克隆。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "recipe_id": {"type": "integer", "description": "改哪份草稿"},
                "materials": {
                    "type": "array",
                    "description": "整表覆盖：每项 {name, category, quantity, unit, stage}",
                    "items": {
                        "type": "object",
                        "properties": {
                            "name": {"type": "string"},
                            "category": {"type": "string", "description": "hop / yeast / other 等，照原有口径"},
                            "quantity": {"type": "number"},
                            "unit": {"type": "string", "description": "g / kg / L 等"},
                            "stage": {"type": "string", "description": "投料阶段，如 boil / whirlpool / fermenter"},
                        },
                        "required": ["name"],
                    },
                },
            },
            "required": ["recipe_id", "materials"],
        },
    },
    {
        "name": "pending_actions",
        "description": "列出现在等着老板点头的闸口申请单（投料/出罐/出库）。你只能提申请，批准权在人手上。",
        "inputSchema": {
            "type": "object",
            "properties": {"limit": {"type": "integer", "description": "列几条，默认 20"}},
        },
    },
    {
        "name": "request_action",
        "description": "为某一锅提一张闸口申请单（投料 consume / 出罐 packaging / 出库 ship）。提了就等人批准，不会立刻改库；被驳回什么都不会变。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "kind": {
                    "type": "string",
                    "description": "consume=投料领料；packaging=出罐装罐；ship=成品出库",
                },
                "batch_id": {"type": "integer", "description": "批次号，不填用最新一锅"},
                "reason": {"type": "string", "description": "为什么现在要过这道闸口，一句话"},
                "tapped_volume_l": {"type": "number", "description": "出罐：罐里放出多少升"},
                "packaged_volume_l": {"type": "number", "description": "出罐：实际装进桶/瓶多少升"},
                "unit_count": {"type": "integer", "description": "出罐：几件"},
                "container_kind": {"type": "string", "description": "出罐：keg 或 bottle"},
                "container_volume_l": {"type": "number", "description": "出罐：单件容量升"},
                "units": {"type": "integer", "description": "出库：几件"},
                "channel": {"type": "string", "description": "出库：渠道（门店/批发/样品）"},
                "note": {"type": "string", "description": "备注"},
            },
        },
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
    if name == "create_recipe":
        return create_recipe(args)
    if name == "clone_recipe":
        return clone_recipe(args)
    if name == "set_recipe_grains":
        return set_recipe_grains(args)
    if name == "set_recipe_materials":
        return set_recipe_materials(args)
    if name == "pending_actions":
        return pending_actions(args.get("limit", 20))
    if name == "request_action":
        return request_action(args)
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
        if name in {"request_action", "create_recipe", "clone_recipe", "set_recipe_grains", "set_recipe_materials"}:
            print(f"\n===== {name} =====\n（自检跳过：会在真库里生成草稿或申请单）")
            continue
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
