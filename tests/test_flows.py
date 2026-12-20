"""操作流程（存档 / 重放）的回归测试。

最要紧的一条在最后：**把窗口挪个位置，再跑同一个流程，还得点得准**——
这才是「窗口锚定坐标」的意义，也是这套东西敢存下来复用的前提。

跑法：venv\\Scripts\\python.exe tests\\test_flows.py
"""
from __future__ import annotations

import json
import subprocess
import sys
import time
from pathlib import Path
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from core import desktop, flows                        # noqa: E402
from core.tools.builtin import flows as ftools         # noqa: E402
from core import attach                                 # noqa: E402

# 截图 / 存图的测试要改道：不改的话每跑一次就往 data\attachments 落几张哈希命名的孤儿。
attach.DIR = tempfile.mkdtemp(prefix="attach-test-")   # 别往用户附件库里存图


def main() -> int:
    passed = failed = 0

    def check(name, cond, detail=""):
        nonlocal passed, failed
        if cond:
            passed += 1
            print(f"  ok   {name}")
        else:
            failed += 1
            print(f"  FAIL {name}  {detail}")

    tmp = Path(tempfile.mkdtemp(prefix="flows-test-"))
    saved_dir = flows.DIR
    flows.DIR = tmp
    flows.clear_notes()

    try:
        print("== 1. 存取与校验 ==")
        ok_steps = [{"do": "focus", "window": "记事本"},
                    {"do": "type", "text": "abc"},
                    {"do": "click", "window": "记事本", "dx": 10, "dy": 20}]
        p = flows.save("测试流程", ok_steps, "用来测试")
        check("存盘落地", p.exists() and p.suffix == ".json", p)
        back = flows.load("测试流程")
        check("读回来步骤数一致", back and len(back["steps"]) == 3, back)
        check("备注留住了", back and back.get("note") == "用来测试")
        check("名字里的斜杠被洗掉", flows._path("a/b").name == "a_b.json", flows._path("a/b"))
        check("空名字报错", _raises(lambda: flows._path("   "), ValueError))

        def bad(steps):
            return _raises(lambda: flows.save("x", steps), ValueError)

        check("不认识的 do 被拦", bad([{"do": "jump"}]), )
        check("点击缺坐标被拦", bad([{"do": "click"}]))
        check("focus 缺窗口被拦", bad([{"do": "focus"}]))
        check("超过上限被拦", bad([{"do": "wait", "seconds": 0}] * (flows.MAX_STEPS + 1)))
        check("绝对坐标的点击能存",
              not bad([{"do": "click", "x": 10, "y": 20}]))
        # 上一条会把 "x" 真的存进 data\flows，跑完得扫干净，
        # 不然用户流程列表里会无故多一个叫 x 的空壳
        flows.delete("x")

        check("列流程能列出", any(f["name"] == "测试流程" for f in flows.list_flows()))
        check("删除流程", flows.delete("测试流程") is True and flows.load("测试流程") is None)

        print("== 1b. 出厂示例：不列进列表，但叫得出名字 ==")
        # 示例躺在 tests/fixtures/flows，live 目录（用户自己的）里没有它们。
        # 面板上不该出现别人的流程，但 scripts/ 里那些长跑脚本还得叫得动。
        seeded = "记事本写一句"
        check("live 目录里确实没有这份", not (flows.DIR / f"{seeded}.json").exists())
        check("但按名字读得到", flows.load(seeded) is not None)
        check("读出来真的是那份", (flows.load(seeded) or {}).get("name") == seeded)
        check("列表里不出现", all(f["name"] != seeded for f in flows.list_flows()))
        check("瞎编的名字仍然读不到", flows.load("根本没有这个流程") is None)
        # live 目录里的同名文件优先：用户自己存过一份，就该用他那份
        flows.save(seeded, [{"do": "wait", "seconds": 0.1}], "用户自己那份")
        check("同名时 live 优先", (flows.load(seeded) or {}).get("note") == "用户自己那份",
              (flows.load(seeded) or {}).get("note"))
        flows.delete(seeded)
        check("删掉自己那份又退回示例", (flows.load(seeded) or {}).get("note") != "用户自己那份")

        print("== 2. 变量替换 ==")
        check("单个变量", flows.render("写{{字}}", {"字": "你好"}) == "写你好")
        check("多次出现都换", flows.render("{{a}}-{{a}}", {"a": "x"}) == "x-x")
        check("空格容忍", flows.render("{{ a }}", {"a": "1"}) == "1")
        try:
            flows.render("{{缺}}", {})
            check("缺变量明确报错", False, "没有抛异常")
        except flows.StepFail as e:
            check("缺变量明确报错", "缺" in str(e), str(e))

        print("== 3. 捕获：绝对坐标转成窗口偏移 ==")
        ws = desktop.windows()
        check("有窗口可锚", len(ws) > 0, len(ws))
        if ws:
            d = ws[0]
            x, y, w, h = d["rect"]
            px, py = x + w // 3, y + h // 3
            flows.clear_notes()
            flows.note(do="focus", window=d["title"])
            flows.note(do="click", x=px, y=py)
            flows.note(do="type", text="hi")
            cap = flows.captured()
            check("捕获三步", len(cap) == 3, cap)
            click = cap[1]
            check("点击转成了窗口锚定", "window" in click and "dx" in click, click)
            check("偏移量对得上", (click["dx"], click["dy"]) == (px - x, py - y), click)
            check("打字原样保留", cap[2] == {"do": "type", "text": "hi"}, cap[2])
            check("捕获里不夹带时间戳", all("_ts" not in s for s in cap), cap)
            flows.clear_notes()                   # 不然会被下一段当成「刚做的」

        print("== 4. 失败即停 ==")
        flows.save("会失败", [
            {"do": "note"},
            {"do": "focus", "window": "这个窗口不存在xyzzy"},
            {"do": "type", "text": "不该跑到这"},
        ])
        rep = flows.run("会失败")
        check("报出是第 2 步失败", "2. ✗" in rep, rep)
        check("说了后面没做", "没做" in rep, rep)

        print("== 5. 真机重放（记事本）+ 窗口挪位 ==")
        flows.save("记事本记一笔", [
            {"do": "shell", "command": "Start-Process notepad; Start-Sleep -Milliseconds 2400"},
            {"do": "focus", "window": "记事本"},
            {"do": "click", "window": "记事本", "dx": 320, "dy": 220},
            {"do": "type", "text": "{{内容}}"},
            {"do": "key", "keys": "ctrl+a"},
            {"do": "key", "keys": "ctrl+c"},
            {"do": "expect_clip", "contains": "{{内容}}"},
        ], "开记事本打一句话并核对")
        rep = flows.run("记事本记一笔", {"内容": "流程重放甲乙丙"})
        check("第一次跑通", "跑完" in rep, rep[-200:])
        check("剪贴板核对上了", "对上了" in rep, rep[-160:])

        # 把窗口挪到别处，再跑一次：如果坐标是死的，这里必然点空
        d = desktop.find_window("记事本")
        moved = False
        if d:
            x, y, w, h = d["rect"]
            moved = desktop.move_window(d["hwnd"], max(0, x - 300), max(0, y + 120))
            time.sleep(0.6)
        check("窗口挪位成功", moved, d)
        rep2 = flows.run("记事本记一笔", {"内容": "挪过之后还准"})
        check("挪位后第二次也跑通", "跑完" in rep2, rep2[-200:])
        check("挪位后剪贴板仍对", "对上了" in rep2, rep2[-160:])

        print("== 6. 工具层 ==")
        out = ftools.flow_list()
        check("flow_list 列出两份", "记事本记一笔" in out, out[:120])
        out = ftools.flow_list("记事本记一笔")
        check("带 name 展开步骤", "1." in out and "focus" in out, out[:150])
        out = ftools.flow_save("临时空流程")
        check("没动作时存空流程给出路", "先做一遍" in out, out[:100])
        out = ftools.flow_delete("记事本记一笔")
        check("删除报成功", "已删除" in out, out)
        out = ftools.flow_run("根本没有这个")
        check("跑不存在的流程给清单", "没有叫" in out, out[:120])

    finally:
        flows.DIR = saved_dir
        flows.clear_notes()
        subprocess.run(["taskkill", "/F", "/IM", "notepad.exe"],
                       capture_output=True, timeout=10)
        for f in tmp.glob("*"):
            f.unlink()
        try:
            tmp.rmdir()
        except OSError:
            pass

    print(f"\n{passed} 通过 / {failed} 失败")
    return 1 if failed else 0


def _raises(fn, exc) -> bool:
    try:
        fn()
        return False
    except exc:
        return True
    except Exception:                                  # noqa: BLE001
        return False


if __name__ == "__main__":
    sys.exit(main())
