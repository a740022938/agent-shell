"""外部本机端点：能切、不能替它启停、不在本机的别列。

跑法：& .\\venv\\Scripts\\python.exe tests\\test_external.py
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core import engine  # noqa: E402

ok = 0
bad = []


def chk(name, cond, got=""):
    global ok
    if cond:
        ok += 1
        print(f"  ok  {name}")
    else:
        bad.append(name)
        print(f"  BAD {name}  {got}")


def base_cfg():
    return {
        "provider": "local",
        "providers": {
            "local": {"base_url": "http://127.0.0.1:8686/v1"},
            "strata": {"label": "Strata", "managed": False, "engine": "external",
                       "base_url": "http://127.0.0.1:8080/v1"},
            "deepseek": {"base_url": "https://api.deepseek.com/v1"},
            "lan": {"managed": False, "base_url": "http://192.168.1.9:8080/v1"},
        },
    }


print("— 地址本地判定 —")
chk("127.0.0.1 算本机", engine.is_local_url("http://127.0.0.1:8080/v1"))
chk("localhost 算本机", engine.is_local_url("http://localhost:8080"))
chk("::1 算本机", engine.is_local_url("http://[::1]:8080"))
chk("局域网 IP 不算本机", not engine.is_local_url("http://192.168.1.9:8080"))
chk("公网域名不算本机", not engine.is_local_url("https://api.deepseek.com/v1"))
chk("空地址不算本机", not engine.is_local_url(""))

print("— 谁该出现在切换菜单 —")
cfg = base_cfg()
chk("只说 strata（本机、不归我管）", engine.external_names(cfg) == ["strata"],
    engine.external_names(cfg))
chk("local 归本机管，不在外部名单", "local" not in engine.external_names(cfg))
chk("deepseek 是远端，不在名单", "deepseek" not in engine.external_names(cfg))
chk("局域网里别人的服务不列进来", "lan" not in engine.external_names(cfg))

print("— 能切、不能启停 —")
chk("managed(strata) 为假", engine.managed(cfg, "strata") is False)
chk("managed(local) 为真", engine.managed(cfg, "local") is True)
r = engine.switch(cfg, "strata")
chk("对外部端点拒绝启停", r.get("ok") is False, r)
chk("拒绝理由说清是远端", "远端" in str(r.get("detail") or ""), r)

print("— 没跑就别切 —")
h = engine.health("http://127.0.0.1:9/v1")
chk("没人听的端口 -> down", h.get("state") == "down", h)

print("— 空配置不炸 —")
chk("空 providers 返回空名单", engine.external_names({}) == [])
chk("没写 base_url 不算本机", engine.external_names(
    {"providers": {"x": {"managed": False}}}) == [])

print()
print(f"全部 {ok} 项通过" if not bad else f"失败 {len(bad)} 项：{bad}")
sys.exit(1 if bad else 0)
