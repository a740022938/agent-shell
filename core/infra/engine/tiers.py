"""内置引擎「一进程一档」的映射与对账（#78）。

有些引擎（Strata 就是）一个进程只加载一个档：请求里的 model 名它**直接忽略**
——实测点名 `qwen4-35b-a3b-balanced`，回包仍写 compact。所以「换模型」只有一条
路：改 family/model、重启。这张表是这件事的**唯一**一份真相：

    TIER_MAP[引擎名] = {线上 model 名: (family, 档位名)}

手机换档（`core.phone.server`）、参数页存盘（`ui.dialogs.engine_center`）、引擎
真起起来之后的配置对账，三处都从这里取，谁也别再抄一张自己的表。

**边界**：这里只做「名字对名字」的换算和配置对齐，不起进程、不杀进程、不联网。
"""
from __future__ import annotations

from core.infra import config as _config

# 四条都用 `strata launch --plan --family X --model Y` 验过，且本机 model 全 present
TIER_MAP: dict = {
    "strata": {
        "qwen4-35b-a3b-compact": ("qwen4-35b-a3b", "Compact"),
        "qwen4-35b-a3b-balanced": ("qwen4-35b-a3b", "Balanced"),
        "inkling-2-mini-sq-10": ("inkling-2-mini", "SQ-10"),
        "inkling-2-mini-sq-15": ("inkling-2-mini", "SQ-15"),
    },
}

FAMILY_KEY = "family"
TIER_KEY = "model"


def has_tiers(engine: str) -> bool:
    """这台引擎是不是「一进程一档」（要重启才换得了）。"""
    return bool(TIER_MAP.get(str(engine or "")))


def family_tier(engine: str, mid: str) -> tuple:
    """线上 model 名 → (family, 档位)。没登记的给 ("", "")，不猜。"""
    return tuple(TIER_MAP.get(str(engine or ""), {}).get(str(mid or ""), ("", "")))


def model_id(engine: str, family: str, tier: str) -> str:
    """(family, 档位) → 线上 model 名。反查不到给空串。"""
    fam, name = str(family or ""), str(tier or "")
    for mid, (f, t) in (TIER_MAP.get(str(engine or ""), {}) or {}).items():
        if f == fam and t == name:
            return mid
    return ""


def of_params(values: dict, manifest=None) -> tuple:
    """从 `params.json` 那层的值读 (family, 档位)；缺的用清单里的默认补齐。"""
    vals = dict(values or {})
    for p in (getattr(manifest, "params", ()) or ()):
        if p.key in (FAMILY_KEY, TIER_KEY) and p.key not in vals:
            vals[p.key] = p.default
    return str(vals.get(FAMILY_KEY) or ""), str(vals.get(TIER_KEY) or "")


def apply_to_cfg(cfg: dict, engine: str, family: str, tier: str) -> str:
    """把配置里那家服务商的 model 名对齐到 (family, 档位)，**不落盘**。

    「那家服务商」= 名字等于引擎名、或 `engine` 字段等于引擎名的那一个；对不上
    就不动（这台引擎没在本机登记成服务商）。名字本来就一样也不动，返回 **""**；
    真换了就返回换上的 model 名。
    """
    mid = model_id(engine, family, tier)
    if not mid or not isinstance(cfg, dict):
        return ""
    prov = ""
    for name, p in (cfg.get("providers") or {}).items():
        if isinstance(p, dict) and (str(name) == str(engine)
                                    or str(p.get("engine") or "") == str(engine)):
            prov = name
            break
    if not prov:
        return ""
    p = cfg["providers"][prov]
    if str(p.get("model") or "") == mid:
        return ""
    p["model"] = mid
    models = [m for m in (p.get("models") or []) if m]
    if mid not in models:
        models.insert(0, mid)
    p["models"] = models[:40]
    _config.apply_model_ctx(cfg, prov, mid)   # 上下文窗口跟着这一档走
    return mid


def sync_provider(cfg: dict, engine: str, family: str, tier: str) -> str:
    """`apply_to_cfg` 之后真落盘。返回换上的 model 名（没动就是空串）。"""
    mid = apply_to_cfg(cfg, engine, family, tier)
    if mid:
        _config.save(cfg)
    return mid


def sync_provider_file(engine: str, family: str, tier: str) -> str:
    """同上，但自己现读一遍配置再改（界面用：手上的 cfg 可能是旧的）。

    界面那边拿着的 `self.cfg` 是开页时 load 出来的快照，直接拿它 save 会把手机
    刚改过的配置盖掉——所以这里宁可重读。
    """
    cfg = _config.load()
    return sync_provider(cfg, engine, family, tier)
