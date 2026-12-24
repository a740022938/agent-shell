"""事件契约：内核往界面抛的全部事件名，只有这一份定义。

新增一种内核行为（比如“子任务开始”“审批请求”），先在这里加常量，
再在 agent 里 emit，界面按需处理——不用改内核其它地方。
"""

STATUS = "status"            # 状态栏文字：{"text": str}
DELTA = "delta"              # 流式文本片段：{"text": str}
TOOL_CALL = "tool_call"      # 开始调工具：{"name": str, "args": dict, "call_id": str}
TOOL_RESULT = "tool_result"  # 工具返回：{"name", "call_id", "ok", "output", "elapsed", "kind"}（kind=ok/失败类别）
DONE = "done"                # 一轮任务结束：{"reason": str}
ERROR = "error"              # 出错：{"message": str}
USAGE = "usage"              # token 用量：{"usage": 本次, "totals": 累计}
METRICS = "metrics"          # 这一轮的速度账：{"ttft","elapsed","completion","tps","final","estimated"}
                             # 流式里会反复来（节流 0.25s），final=True 那次是定稿
CONTEXT = "context"          # 上下文预算：{"tokens", "budget", "dropped", "total"}
REASONING = "reasoning"      # 思考模式的推理片段：{"text": str}
QUESTION = "question"        # 模型要用户拍板：{"call_id","question","options","multi","hint"}
PLAN = "plan"                # 任务计划：{"steps":[{text,state}], "progress":"1/3", "note"}
NOTE = "note"                # 一条留在会话里的提示（如收尾自检的结论）：{"text": str, "ok": bool}
PROGRESS = "progress"        # 工具执行中的进度（下载百分比等）：{"name", "text", "done", "total"}
ARTIFACT = "artifact"        # 落盘产物，界面出一张能点的卡：{"path", "name", "size", "tool"}
IMAGE = "image"              # 工具回传的附件图（出图/截图/抽帧）：{"images": [att_id]}

# 预留：未来加多步任务编排、人工审批、子 Agent 时的事件位
STEP = "step"                # 第几轮：{"index": int, "of": int}
APPROVAL = "approval"        # 需要用户确认：{"call_id", "name", "args"}
GRANT = "grant"               # 目录授权待确认：{"call_id", "path", "action"}

# ── 自治长程任务（Autonomous Long-horizon）──
TASK_PHASE = "task_phase"    # 状态流转：{"tid", "state", "round", "rework", "note"}
TASK_PLAN = "task_plan"      # 规划阶段模型给的计划与验收建议：{"tid", "plan", "steps":[{text,state}], "acceptance"}
ACCEPTANCE = "acceptance"    # 验收结果：{"tid", "ok", "bad", "evidence", "index"}
GUARD = "guard"              # 护栏触发 / 剩余：{"tid", "kind", "remaining", "note"}
TASK_DONE = "task_done"      # 终态：{"tid", "state", "summary", "artifacts"}
