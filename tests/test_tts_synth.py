"""本地离线配音工具 `tts_speak`：sherpa-onnx VITS 文字 → wav。

和 test_av.py 对称：那边把声音转成文字，这边把文字合成成语音。
模型或缺 sherpa-onnx 时不炸，只退化成人话回执；模型在就真合成一句，
验 wav 落盘、音频卡片识别、产物标记行能被扫出来、不回灌模型。
"""
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core import artifacts, config, media, tts, tools  # noqa: E402
from core.tools import registry  # noqa: E402

checks = []


def check(name, ok, detail=""):
    checks.append(bool(ok))
    print(("  OK  " if ok else "  FAIL") + f" {name}" + (f" — {detail}" if detail else ""))


def call(name, args):
    try:
        return registry.call(name, args)
    except Exception as e:                    # noqa: BLE001
        return f"{type(e).__name__}: {e}"


def main():
    work = ROOT / "data" / "tts-test"
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True)
    config.DATA_DIR = work
    cfg = {"work_dir": str(work), "tools": {}, "provider": "local",
           "access": "full", "extra_roots": []}
    tools.configure(cfg)
    tools.load_all()

    # ---- 1. 登记与元信息 ----
    print("1. 工具登记")
    check("工具已注册", "tts_speak" in registry.REGISTRY)
    t = registry.REGISTRY.get("tts_speak")
    check("归音视频组、写档", bool(t) and t.group == "av" and t.mode == "write",
          (t.group, t.mode) if t else "未注册")
    from core.toolnames import ZH
    check("有中文名「配音」", ZH.get("tts_speak") == "配音", ZH.get("tts_speak"))

    # ---- 2. 文本清洗 ----
    print("2. 朗读文本清洗")
    clean = tts._clean
    check("加粗/反引号/链接/井号被剥",
          "你好" in clean("**你好** `x` [网](http://a) #标题"),
          clean("**你好** `x` [网](http://a) #标题"))
    check("代码块念「代码略」", "代码略" in clean("```\nprint(1)\n```"),
          clean("```\nprint(1)\n```"))
    check("列表星号剥掉", clean("* 第一项") == "第一项", clean("* 第一项"))
    check("图片链接只留说明", clean("![小猫](http://x/a.png)") == "小猫")
    check("空文本洗成空串", clean("") == "")

    # ---- 2b. 长稿切段 ----
    print("2b. 长稿切段")
    split = tts._split
    check("空文本切为空", split("") == [] and split("   ") == [], split(""))
    check("单句不拆", len(split("你好世界。")) == 1, split("你好世界。"))
    two = split("第一句。第二句！第三句？", max_chars=4)
    check("按句末标点切成三段", len(two) == 3, two)
    check("标点留在句尾", all(any(c in seg for c in "。！？") for seg in two), two)
    long = "我们一起去公园散步，看看湖边的风景，吹一吹晚风，再顺路买一杯喝的。"
    parts = split(long, max_chars=16)
    check("超长句按逗号折成多段", len(parts) >= 2, parts)
    check("每段不超上限", all(len(p) <= 16 for p in parts), [len(p) for p in parts])
    merged = split("短。也短。", max_chars=20)
    check("相邻短段合并", len(merged) == 1, merged)

    # ---- 3. 空文本退化（不抛栈）----
    print("3. 边界退化")
    r = call("tts_speak", {"text": ""})
    check("空文本回执人话", "空" in r or "不能为空" in r, r)
    r = call("tts_speak", {"text": "   "})
    check("纯空白也算空", "空" in r or "不能为空" in r, r)

    # ---- 4. 真合成（模型在才跑）----
    print("4. 合成音频")
    reason = tts.available()
    if reason:
        check("缺引擎时给人话原因", "模型" in reason or "sherpa" in reason or "TTS" in reason, reason)
        print(f"  -- 引擎不可用：{reason}；跳过真合成判据")
    else:
        r = call("tts_speak", {"text": "离线配音测试，今天天气不错。", "name": "配音测试"})
        check("回执带产物标记", artifacts.MARK.strip() in r, r)
        arts = artifacts.pick(r)
        check("扫出一张音频卡", len(arts) == 1 and arts[0]["kind"] == "audio", arts)
        if arts:
            p = Path(arts[0]["path"])
            check("音频真落盘", p.is_file(), p.name)
            check("文件非空", arts[0]["size"] > 0, arts[0]["size"])
            if media.missing() == "":
                check("本机有 ffmpeg：压成 mp3", p.suffix.lower() == ".mp3", p.suffix)
                check("同名 wav 已删", not p.with_suffix(".wav").exists(), p.with_suffix(".wav"))
            else:
                check("缺 ffmpeg：回落 wav", p.suffix.lower() == ".wav", p.suffix)

        r2 = call("tts_speak", {"text": "第二个测试。", 'name': 'a/b\\c:*?"<>'})
        arts2 = artifacts.pick(r2)
        check("非法文件名字符被剥、仍落盘",
              len(arts2) == 1 and "/" not in Path(arts2[0]["path"]).name
              and "\\" not in Path(arts2[0]["path"]).name, arts2)

    # ---- 5. 标记行不回灌模型 ----
    raw = "配音完成 → x.wav\n__ART__ x.wav"
    check("strip 剥掉标记行", "__ART__" not in artifacts.strip(raw))

    ok = all(checks)
    print(f"\n配音测试 {sum(checks)}/{len(checks)}:", "通过" if ok else "失败")
    shutil.rmtree(work, ignore_errors=True)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
