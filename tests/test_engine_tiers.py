"""一进程一档的换档表与配置对账（#78）。

Strata 一个进程只加载一个档（请求里的 model 名它直接忽略），所以「换模型」=
改 family/档位 + 重启。这张表住在 `core.infra.engine.tiers`，参数页存盘、手机
换档、引擎起来后对账三处共用。这里验的是**换算与对账的账**，不起进程：

  · 线上 model 名 ↔ (family, 档位) 两个方向都对得上，没登记的不猜；
  · `params.json` 里缺的 family/档位从清单默认补；
  · 对账只改「这台引擎那一家」服务商：名字对齐、上下文窗口跟着走、别家不动；
  · 已经写着同一档就不写盘（免得每 2 秒探活一次就把配置重写一遍）。
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core.infra.engine import tiers                              # noqa: E402
from core.infra.engine import params as pm                      # noqa: E402

checks = []


def check(name: str, ok: bool, detail: str = "") -> None:
    checks.append(bool(ok))
    print(f"  {'OK  ' if ok else 'FAIL'} {name}" + (f" — {detail}" if detail and not ok else ""))


class _FakeCfg:
    """替掉 tiers 里的 config：记「读」和「存」各发生了几次，不碰真配置文件。"""

    def __init__(self, cfg: dict):
        self.cfg = cfg
        self.saved = []

    def load(self):
        return self.cfg

    def save(self, cfg):
        self.saved.append(cfg)

    def apply_model_ctx(self, cfg, name, model):
        cfg.setdefault("providers", {}).setdefault(name, {})["ctx_applied"] = model
        return True


def main() -> int:
    print("[1] 表本身")
    check("strata 是「一进程一档」", tiers.has_tiers("strata"))
    check("llama-server 不是（模型就是一个文件，不用重启换档）", not tiers.has_tiers("llama-server"))
    ok = True
    for eng, table in tiers.TIER_MAP.items():
        for mid, (fam, tier) in table.items():
            ok = ok and tiers.family_tier(eng, mid) == (fam, tier)
            ok = ok and tiers.model_id(eng, fam, tier) == mid
    check("四条档位正反两向都换得回去", ok)
    check("没登记的 model 名不猜", tiers.family_tier("strata", "gpt-4o") == ("", "")
          and tiers.model_id("strata", "qwen4-35b-a3b", "Ultra") == "")

    print("[2] params.json → (family, 档位)")
    mf = type("M", (), {"params": (pm.Param(key="family", default="qwen4-35b-a3b"),
                                   pm.Param(key="model", default="Compact"))})()
    check("缺的用清单默认补", tiers.of_params({"context": 32768}, mf) == ("qwen4-35b-a3b", "Compact"))
    check("存过的压住默认",
          tiers.of_params({"family": "inkling-2-mini", "model": "SQ-15"}, mf)
          == ("inkling-2-mini", "SQ-15"))
    check("没有清单也不炸", tiers.of_params({"model": "Balanced"}) == ("", "Balanced"))

    print("[3] 对账（只动这台引擎那一家）")
    cfg = {
        "providers": {
            "local": {"model": "qwen4-12b-a3b-vision", "models": ["qwen4-12b-a3b-vision"]},
            "strata": {"engine": "strata", "model": "qwen4-35b-a3b-compact",
                       "models": ["qwen4-35b-a3b-compact", "qwen4-35b-a3b-balanced"],
                       "model_ctx": {"inkling-2-mini-sq-10": {"max_tokens": 262144}}},
        }
    }
    got = tiers.apply_to_cfg(cfg, "strata", "inkling-2-mini", "SQ-10")
    check("换上的是新档名", got == "inkling-2-mini-sq-10", got)
    check("写进 providers.strata.model",
          cfg["providers"]["strata"]["model"] == "inkling-2-mini-sq-10")
    check("新档名排到模型清单最前 (不重复追加)",
          cfg["providers"]["strata"]["models"][0] == "inkling-2-mini-sq-10"
          and cfg["providers"]["strata"]["models"].count("inkling-2-mini-sq-10") == 1,
          str(cfg["providers"]["strata"]["models"]))
    check("上下文窗口跟着这一档走（记过的档才真改全局 window）",
          (cfg.get("context") or {}).get("max_tokens") == 262144, str(cfg.get("context")))
    check("别家服务商一个字节都没动",
          cfg["providers"]["local"] == {"model": "qwen4-12b-a3b-vision",
                                        "models": ["qwen4-12b-a3b-vision"]})

    print("[4] 不重复写盘")
    again = tiers.apply_to_cfg(cfg, "strata", "inkling-2-mini", "SQ-10")
    check("已经写着这一档就返回空串（调用方据此不 save）", again == "")
    only_name = {"providers": {"strata": {"model": "qwen4-35b-a3b-compact",
                                          "models": ["qwen4-35b-a3b-compact"]}}}
    check("没有 engine 字段、靠服务商名字也对得上",
          tiers.apply_to_cfg(only_name, "strata", "qwen4-35b-a3b", "Balanced")
          == "qwen4-35b-a3b-balanced"
          and only_name["providers"]["strata"]["model"] == "qwen4-35b-a3b-balanced")
    noprov = {"providers": {"local": {"model": "x"}}}
    check("本机没这家服务商就不动", tiers.apply_to_cfg(noprov, "strata", "qwen4-35b-a3b", "Ultra") == ""
          and noprov == {"providers": {"local": {"model": "x"}}})

    print("[5] 界面那条路：现读一遍配置再改")
    fake = _FakeCfg({"providers": {"strata": {"engine": "strata", "model": "qwen4-35b-a3b-compact"}}})
    real = tiers._config
    tiers._config = fake
    try:
        got = tiers.sync_provider_file("strata", "qwen4-35b-a3b", "Balanced")
        check("sync_provider_file 真换上了", got == "qwen4-35b-a3b-balanced", got)
        check("并且落盘了一次", len(fake.saved) == 1, str(len(fake.saved)))
        check("落盘的就是改过的同一份",
              fake.saved and fake.saved[0]["providers"]["strata"]["model"] == "qwen4-35b-a3b-balanced")
        again = tiers.sync_provider_file("strata", "qwen4-35b-a3b", "Balanced")
        check("第二遍不再写盘", again == "" and len(fake.saved) == 1, str(len(fake.saved)))
    finally:
        tiers._config = real

    print()
    okc = sum(1 for c in checks if c)
    print(f"{okc}/{len(checks)} 通过")
    return 0 if okc == len(checks) else 1


if __name__ == "__main__":
    sys.exit(main())
