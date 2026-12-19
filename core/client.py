"""模型客户端：OpenAI 兼容 /chat/completions，SSE 流式 + tool_calls 分片拼接。

只依赖标准库，不引入 openai SDK——防止 SDK 版本变动影响本地 server 兼容性。
顺带把 usage（token 用量）从流尾捞出来；服务商不认 stream_options 时自动降级重试一次。

思考模式（thinking）：OpenAI 兼容服务商这边统一用 {"thinking": {"type": "..."}}，
DeepSeek V4 / V3.2 认这个字段，推理内容从 delta.reasoning_content 流回来。
不认这个字段的服务（比如本地 llama.cpp）会自动去掉再试一次，不会直接失败。
"""
import json
import urllib.error
import urllib.request


class ModelError(RuntimeError):
    pass


class LLMClient:
    def __init__(self, cfg: dict):
        self.cfg = cfg

    def stream(self, messages, tool_schemas, on_delta=None, should_stop=None,
               on_usage=None, thinking=None, on_reasoning=None):
        """发一次请求，边流边回调。返回 (完整文本, tool_calls 列表)。

        每次调用都重新解析当前服务商，所以界面上切换服务商即时生效。
        on_usage(usage_dict) 在拿到用量时同步调用一次。
        thinking: True 开思考 / False 关 / None 不提（交给服务端默认）。
        on_reasoning(piece) 只在服务端返回推理内容时被调用。
        """
        from . import attach
        from . import config as cfgmod

        p = cfgmod.active(self.cfg)
        messages = attach.expand(messages)      # att:// → data URI，最后一刻才读盘
        if not p.get("base_url"):
            raise ModelError("没有配置接口地址，请到「设置」里填")
        if p["name"] != "local" and not p.get("api_key"):
            raise ModelError(
                f"{p['label']} 缺少 API Key，请到「设置」里填，"
                f"或设环境变量 {p['name'].upper()}_API_KEY")

        payload = {
            "model": p["model"],
            "messages": messages,
            "temperature": p["temperature"],
            "stream": True,
            "stream_options": {"include_usage": True},
        }
        if thinking is not None and p.get("thinking"):
            payload["thinking"] = {"type": "enabled" if thinking else "disabled"}
        if tool_schemas:
            payload["tools"] = tool_schemas
            payload["tool_choice"] = "auto"

        url = p["base_url"].rstrip("/") + "/chat/completions"
        headers = {
            "Content-Type": "application/json",
            "Authorization": f"Bearer {p['api_key'] or 'sk-local'}",
        }

        def post(body: dict):
            req = urllib.request.Request(
                url,
                data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
                headers=headers,
                method="POST",
            )
            return urllib.request.urlopen(req, timeout=p["request_timeout"])

        def explain(e, body: str) -> ModelError:
            hint = ""
            if e.code == 401:
                hint = "（API Key 无效或未填）"
            elif e.code == 402:
                hint = "（账户余额不足）"
            elif e.code == 404:
                hint = "（模型名或接口地址不对）"
            elif e.code == 429:
                hint = "（请求过频，等一会儿再试）"
            return ModelError(f"{p['label']} 返回 HTTP {e.code}{hint}：{body[:800]}")

        text_parts = []
        calls = {}
        usage = None
        reasoning_seen = False

        try:
            try:
                resp = post(payload)
            except urllib.error.HTTPError as e:
                body = e.read().decode("utf-8", "replace")
                low = body.lower()
                # 逐个降级：不认 stream_options 的老服务、不认 thinking 的服务
                if e.code == 400 and "stream_option" in low:
                    payload.pop("stream_options", None)
                if e.code == 400 and "thinking" in low and "thinking" in payload:
                    payload.pop("thinking", None)
                if e.code == 400 and ("stream_options" in payload
                                      or "thinking" in payload):
                    resp = post(payload)
                else:
                    raise explain(e, body) from None

            with resp:
                for raw in resp:
                    if should_stop and should_stop():
                        break
                    line = raw.decode("utf-8", "replace").strip()
                    if not line.startswith("data:"):
                        continue
                    data = line[5:].strip()
                    if data == "[DONE]":
                        break
                    try:
                        obj = json.loads(data)
                    except json.JSONDecodeError:
                        continue

                    if obj.get("usage"):
                        usage = obj["usage"]

                    choice = (obj.get("choices") or [{}])[0]
                    delta = choice.get("delta") or {}

                    # 推理内容（思考模式的副产品），不混进正文
                    think = (delta.get("reasoning_content")
                             or delta.get("reasoning"))
                    if think:
                        reasoning_seen = True
                        if on_reasoning:
                            on_reasoning(think)

                    piece = delta.get("content")
                    if piece:
                        text_parts.append(piece)
                        if on_delta:
                            on_delta(piece)

                    for tc in delta.get("tool_calls") or []:
                        slot = calls.setdefault(
                            tc.get("index", 0),
                            {"id": "", "type": "function",
                             "function": {"name": "", "arguments": ""}},
                        )
                        if tc.get("id"):
                            slot["id"] = tc["id"]
                        fn = tc.get("function") or {}
                        if fn.get("name"):
                            slot["function"]["name"] = fn["name"]
                        if fn.get("arguments"):
                            slot["function"]["arguments"] += fn["arguments"]

        except urllib.error.URLError as e:
            where = ("先确认 llama.cpp server 在运行"
                     if p["name"] == "local" else "检查网络或接口地址")
            raise ModelError(
                f"连不上 {p['label']}（{p['base_url']}）：{e.reason}，{where}") from None
        except TimeoutError:
            raise ModelError(
                f"请求超时（{p['request_timeout']}s），模型可能还在预填充") from None

        if usage and on_usage:
            on_usage(usage)

        self._last_reasoning = reasoning_seen
        ordered = [calls[k] for k in sorted(calls)]
        for n, c in enumerate(ordered):
            if not c["id"]:
                c["id"] = f"call_{n}"
        return "".join(text_parts), ordered
