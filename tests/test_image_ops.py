"""image_ops：裁切 / 水印 / 拼图 / 马赛克 / 模糊，含尺寸与错误分支。

造纯色图来跑：核裁切后尺寸、拼图宽高、水印前后有差异、打码不改变整图尺寸，
最后过一遍产物台账。
"""
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from PIL import Image, ImageChops  # noqa: E402

from core import config, tools, verify  # noqa: E402
from core.tools import registry  # noqa: E402
from core.tools.builtin import fs  # noqa: E402

checks = []


def check(name, ok, detail=""):
    checks.append(ok)
    print(("  OK  " if ok else "  FAIL") + f" {name}" + (f" — {detail}" if detail else ""))


def call(name, args):
    try:
        return registry.call(name, args)
    except Exception as e:                    # noqa: BLE001
        return f"{type(e).__name__}: {e}"


def make(path: Path, w: int, h: int, color):
    Image.new("RGB", (w, h), color).save(str(path))


def main():
    work = ROOT / "data" / "img-test"
    bak = ROOT / "data" / "img-test-bak"
    shutil.rmtree(work, ignore_errors=True)
    shutil.rmtree(bak, ignore_errors=True)
    work.mkdir(parents=True)
    fs.BACKUP_ROOT = bak

    cfg = config.load()
    cfg["work_dir"] = str(work)
    cfg["access"] = "full"
    tools.configure(cfg)
    tools.load_all()

    make(work / "a.png", 200, 120, (200, 80, 80))
    make(work / "b.png", 160, 100, (80, 120, 200))

    # ---- 1. 裁切 ----
    print("1. 裁切")
    r = call("image_ops", {"action": "crop", "path": "a.png", "box": [20, 10, 120, 80]})
    print("  ", r)
    ia = Image.open(work / "a.png")
    check("裁切后 100×70", ia.size == (100, 70), ia.size)
    check("回执报尺寸", "100×70" in r, r)

    # ---- 2. 水印 ----
    print("2. 水印")
    make(work / "w.png", 200, 120, (80, 120, 200))
    before = Image.open(work / "w.png").convert("RGB")
    r2 = call("image_ops", {"action": "watermark", "path": "w.png", "text": "样例",
                            "pos": "center", "size": 24, "opacity": 0.8})
    after = Image.open(work / "w.png").convert("RGB")
    diff = ImageChops.difference(before, after)
    bbox = diff.getbbox()
    check("水印改变了画面", bbox is not None, r2)
    check("水印居中", bbox is not None and 70 < bbox[0] < 110 and 50 < bbox[1] < 70, bbox)
    check("尺寸没变", after.size == before.size, after.size)

    # ---- 3. 横向拼图 ----
    print("3. 横向拼图")
    make(work / "c.png", 100, 60, (30, 30, 30))
    make(work / "d.png", 80, 50, (200, 200, 200))
    r3 = call("image_ops", {"action": "stitch", "images": ["c.png", "d.png"],
                            "direction": "h", "gap": 10, "out": "h.png"})
    ic = Image.open(work / "h.png")
    check("横拼宽=两宽+间距", ic.width == 100 + 80 + 10, ic.size)
    check("横拼高=最大高", ic.height == 60, ic.size)

    # ---- 4. 纵向 / 网格 ----
    print("4. 纵向 / 网格")
    r4 = call("image_ops", {"action": "stitch", "images": ["c.png", "d.png"],
                            "direction": "v", "gap": 10, "out": "v.png"})
    iv = Image.open(work / "v.png")
    check("纵拼宽=最大宽", iv.width == 100, iv.size)
    check("纵拼高=两高+间距", iv.height == 60 + 50 + 10, iv.size)
    r4g = call("image_ops", {"action": "stitch", "images": ["c.png", "d.png", "c.png"],
                            "direction": "grid", "cols": 2, "gap": 10, "out": "g.png"})
    ig = Image.open(work / "g.png")
    check("网格两列", ig.width == 100 * 2 + 10, ig.size)
    check("网格两行", ig.height == 60 * 2 + 10, ig.size)

    # ---- 5. 马赛克 ----
    print("5. 马赛克")
    make(work / "m.png", 120, 80, (10, 10, 10))
    r5 = call("image_ops", {"action": "mosaic", "path": "m.png", "box": [0, 0, 60, 40], "block": 10})
    im5 = Image.open(work / "m.png")
    check("马赛克不改整图尺寸", im5.size == (120, 80), im5.size)
    check("回执报块边长", "块 10" in r5, r5)

    # ---- 6. 模糊 ----
    print("6. 模糊")
    make(work / "f.png", 120, 80, (10, 10, 10))
    r6 = call("image_ops", {"action": "blur", "path": "f.png", "radius": 10})
    im6 = Image.open(work / "f.png")
    check("模糊不改整图尺寸", im6.size == (120, 80), im6.size)
    check("回执报半径", "半径 10" in r6, r6)

    # ---- 7. 错误分支 ----
    print("7. 错误分支")
    check("stitch 缺 images", "images" in call("image_ops", {"action": "stitch"}))
    check("watermark 缺文字", "水印文字" in call("image_ops", {"action": "watermark", "path": "b.png"}))
    check("源不存在", "不存在" in call("image_ops", {"action": "crop", "path": "没这个.png"}))
    check("坏 action", "取值须是" in call("image_ops", {"action": "擦亮"}))
    check("拼图少于两张", "两张" in call("image_ops", {"action": "stitch", "images": ["c.png"]}))

    # ---- 8. 台账 ----
    print("8. 台账")
    ledger = []
    verify.note(ledger, "image_ops", {"action": "crop", "path": "a.png"})
    v = verify.check(ledger, str(work), answer="裁好了")
    check("产物记进账", any("a.png" in x for x in v["lines"]), v["lines"])

    ok = all(checks)
    print(f"\nimage_ops 测试 {sum(checks)}/{len(checks)}:", "通过" if ok else "失败")
    shutil.rmtree(work, ignore_errors=True)
    shutil.rmtree(bak, ignore_errors=True)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
