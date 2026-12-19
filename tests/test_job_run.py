"""第十八刀：后台跑命令（job_run）+ 装软件（install_app）的回归测试。

真起子进程、真跑超时、真收退出码——不 mock subprocess，因为这些正是要测的东西。
只把「装软件」那层换成桩，避免测试机上真装东西。

跑法：venv\\Scripts\\python.exe tests\\test_job_run.py
"""
from __future__ import annotations

import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from core import install, jobs                             # noqa: E402
from core.tools.builtin import install as itools           # noqa: E402
from core.tools.builtin import jobs as jtools              # noqa: E402

PY = sys.executable


def wait_state(jid: str, want: tuple, seconds: float = 30.0) -> dict:
    """轮询账本，直到该任务落到 want 里的某个状态。"""
    end = time.time() + seconds
    last = {}
    while time.time() < end:
        for it in jobs.load():
            if it.get("id") == jid:
                last = it
                if it.get("state") in want:
                    return it
        time.sleep(0.2)
    return last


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

    tmp = Path(tempfile.mkdtemp(prefix="jobrun-test-"))
    saved_file, saved_dir = jobs.FILE, jobs.LOG_DIR
    jobs.FILE = tmp / "jobs.json"
    jobs.LOG_DIR = tmp / "logs"
    events = []
    sc = jobs.Scheduler(on_event=lambda kind, title, text: events.append((kind, title, text)))

    try:
        print("== 1. 建 run 任务 ==")
        j = jobs.add("run", cmd=f'"{PY}" -c "print(123)"', timeout=60, title="打个数")
        check("id 是 j1", j["id"] == "j1", j)
        check("state=pending", j.get("state") == "pending", j.get("state"))
        check("日志路径落到 LOG_DIR", Path(j["log"]).parent == jobs.LOG_DIR, j.get("log"))
        check("next_ts 立刻就到点", abs(j["next_ts"] - time.time()) < 2, j.get("next_ts"))
        check("描述说准备跑", "准备" in jobs.describe(j) or "跑" in jobs.describe(j), jobs.describe(j))

        print("== 2. 起跑 → 跑完 ==")
        sc.tick()
        j = wait_state("j1", ("running",), 2) or {}
        check("tick 后进了 running", j.get("state") == "running", j.get("state"))
        check("线程记在 _runs 里", "j1" in sc._runs, list(sc._runs))
        done = wait_state("j1", ("done", "failed"), 30)
        check("跑完了 done", done.get("state") == "done", done)
        check("退出码 0", done.get("code") == 0, done.get("code"))
        check("last.ok 为真", (done.get("last") or {}).get("ok") is True, done.get("last"))
        check("收住了输出", "123" in ((done.get("last") or {}).get("text") or ""),
              (done.get("last") or {}).get("text"))
        check("日志文件真在", Path(done["log"]).exists() and Path(done["log"]).stat().st_size > 0,
              done.get("log"))
        check("报了个 run 事件", any(e[0] == "run" for e in events), events[-3:])
        check("跑完描述带『跑完了』", "跑完" in jobs.describe(done), jobs.describe(done))
        n_run = len([e for e in events if e[0] == "run"])
        sc.tick()
        sc.tick()
        check("跑完不会被 tick 再起一遍",
              len([e for e in events if e[0] == "run"]) == n_run and "j1" not in sc._runs,
              (n_run, len([e for e in events if e[0] == "run"]), list(sc._runs)))

        print("== 3. 跑失败 ==")
        events.clear()
        jobs.add("run", cmd=f'"{PY}" -c "import sys; print(1234); sys.exit(3)"',
                 timeout=60, title="故意失败")
        sc.tick()
        bad = wait_state("j2", ("done", "failed"), 30)
        check("失败落 failed", bad.get("state") == "failed", bad.get("state"))
        check("退出码 3 记下来了", bad.get("code") == 3, bad.get("code"))
        check("失败也把输出带回来了", "1234" in ((bad.get("last") or {}).get("text") or ""),
              (bad.get("last") or {}).get("text"))
        check("报的是 fail 事件", any(e[0] == "fail" for e in events), events[-3:])

        print("== 4. 装后验收 ==")
        events.clear()
        good = tmp / "装上了.txt"
        jobs.add("run", cmd=f'"{PY}" -c "open(r\'{good}\',\'w\').write(\'x\')"',
                 timeout=60, verify=f"file:{good}", title="验收通过")
        sc.tick()
        ok_job = wait_state("j3", ("done", "failed"), 30)
        check("验收通过 → done", ok_job.get("state") == "done", ok_job.get("state"))
        check("验收结果写进 last", "验收通过" in ((ok_job.get("last") or {}).get("text") or ""),
              (ok_job.get("last") or {}).get("text"))

        jobs.add("run", cmd=f'"{PY}" -c "pass"',
                 timeout=60, verify=f"file:{tmp / '根本没生成.exe'}", title="验收不过")
        sc.tick()
        ng = wait_state("j4", ("done", "failed"), 30)
        check("验收不过 → failed", ng.get("state") == "failed", ng.get("state"))
        check("说清是验收没过",
              "验收没通过" in ((ng.get("last") or {}).get("text") or ""),
              (ng.get("last") or {}).get("text"))
        check("验收没过时也保留退出码 0 的事实", ng.get("code") == 0, ng.get("code"))

        print("== 5. 超时 ==")
        jobs.add("run", cmd=f'"{PY}" -c "import time; time.sleep(30)"',
                 timeout=2, title="跑太久")
        sc.tick()
        to = wait_state("j5", ("done", "failed"), 40)
        check("超时落 failed", to.get("state") == "failed", to.get("state"))
        check("说明是超时", "超时" in ((to.get("last") or {}).get("text") or ""),
              (to.get("last") or {}).get("text"))
        check("超时的秒数记下来了", float(to.get("seconds") or 0) < 15, to.get("seconds"))

        print("== 5b. 多行命令 ==")
        # 多行「命令序列」要能跑：cmd 逐行执行，落成 bat 正好对
        seq = f'echo 第一行\r\necho 第二行\r\necho 收工'
        jobs.add("run", cmd=seq, timeout=60, title="多行命令序列")
        sc.tick()
        mj = wait_state("j6", ("done", "failed"), 40)
        mtext = (mj.get("last") or {}).get("text") or ""
        check("多行命令序列跑完了", mj.get("state") == "done", (mj.get("state"), mtext))
        check("三行都执行了", "第一行" in mtext and "第二行" in mtext and "收工" in mtext, mtext)
        check("落了 .bat 并说明", (tmp / "logs" / "j6.bat").exists(), list((tmp / "logs").glob("*")))
        check("日志头写了 bat 去向", "已存成" in mtext, mtext)

        # 多行代码塞进引号：cmd 装不下，必须明确失败 + 给出路，绝不能假成功
        bad_cmd = f'"{PY}" -X utf8 -c "import time\nfor i in range(3):\n    print(i)"'
        jobs.add("run", cmd=bad_cmd, timeout=60, title="多行塞引号")
        sc.tick()
        sj = wait_state("j7", ("done", "failed"), 30)
        stext = (sj.get("last") or {}).get("text") or ""
        check("多行塞引号 → 失败（不假成功）", sj.get("state") == "failed", (sj.get("state"), stext))
        check("说清为什么：引号里换行被拆断", "拆断" in stext or "装不下" in stext, stext)
        check("给出路：写文件再跑", "write_file" in stext, stext)
        check("没起进程（秒数≈0）", float(sj.get("seconds", 99)) < 1, sj.get("seconds"))

        r = jtools.job_run(bad_cmd)
        check("工具层提前拦下，不建任务", "write_file" in r and "已丢到后台" not in r, r)
        check("拦下后任务表没多这一条",
              not any(x.get("title") == "多行塞引号（工具层）" for x in jobs.load()),
              [x.get("title") for x in jobs.load()])

        print("== 6. 参数校验 ==")
        for kw, hint in ((dict(cmd=""), "cmd"), (dict(cmd="   "), "cmd")):
            try:
                jobs.add("run", **kw)
                check(f"空命令要报错（{hint}）", False, "没抛")
            except ValueError as e:
                check(f"空命令要报错（{hint}）", "cmd" in str(e).lower(), str(e))

        print("== 7. describe 的 run 五种状态 ==")
        base = {"id": "jx", "kind": "run", "title": "干活", "cmd": "x.exe",
                "enabled": True, "log": str(tmp / "jx.log")}
        for st, word in (("pending", "等着起跑"), ("running", "在跑"),
                         ("done", "跑完"), ("failed", "失败"), ("lost", "没接住")):
            d = jobs.describe(dict(base, state=st))
            check(f"state={st} 说到位", word in d, d)

        print("== 8. 工具层 job_run ==")
        r = jtools.job_run("")
        check("空命令给提示", "没给命令" in r, r)
        r = jtools.job_run(f'"{PY}" -c "print(7)"', title="工具起一条")
        check("工具返回带任务 id", "j" in r and "后台" in r, r)
        check("工具返回带日志路径", "日志在" in r, r)
        jid = r.split("（")[1].split("）")[0]
        sc.tick()
        wait_state(jid, ("done", "failed"), 30)
        r = jtools.job_run(f'"{PY}" -c "pass"', verify="file:" + str(tmp / "x"))
        check("带 verify 时返回里点名要说清", "还要核一遍" in r, r)
        long_cmd = f'"{PY}" -c "' + "x" * 120 + '"'
        r = jtools.job_run(long_cmd, title="长命令")
        check("长命令截断带省略号（别让人以为是原文）", "…" in r.split("\n")[0], r.split("\n")[0])
        r = jtools.job_run(f'"{PY}" -c "pass"', title="短命令")
        check("短命令不画蛇添足加省略号", "…" not in r.split("\n")[0], r.split("\n")[0])
        lst = jtools.job_list()
        check("job_list 能列出 run 任务", "工具起一条" in lst or "后台命令" in lst, lst[:200])

        print("== 9. install 内核 ==")
        check("认得 msi", install.kind_of("a.MSI") == "msi")
        check("认得 exe", install.kind_of("a.exe") == "exe")
        check("认得 msix", install.kind_of("a.msix") == "msix")
        check("不认识的给空", install.kind_of("a.zip") == "", install.kind_of("a.zip"))
        fake_msi = tmp / "假包.msi"
        fake_msi.write_bytes(b"x")
        cmd, note = install.build(str(fake_msi))
        check("msi 拼出 msiexec /i", cmd.startswith("msiexec /i") and "/qn" in cmd, cmd)
        check("msi 提醒会要管理员", "管理员" in note or "UAC" in note, note)
        cmd, note = install.build(str(fake_msi), silent="/quiet")
        check("给了 silent 就用给的", "/quiet" in cmd and "/qn" not in cmd, cmd)
        fake_exe = tmp / "假包.exe"
        fake_exe.write_bytes(b"x")
        cmd, note = install.build(str(fake_exe))
        check("exe 没静默参数就直说", "假包.exe" in cmd and "静默" in note, (cmd, note))
        cmd, note = install.build(str(fake_exe), silent="/S")
        check("exe 给了参数就拼上", "/S" in cmd, cmd)
        try:
            install.build(str(tmp / "没有.msi"))
            check("包不在要拦住", False, "没抛")
        except install.InstallError as e:
            check("包不在要拦住", "不在这里" in str(e), str(e))
        try:
            install.build(str(tmp / "a.zip"))
            check("类型不对要拦住", False, "没抛")
        except install.InstallError as e:
            check("类型不对要拦住", ".zip" in str(e) or "只接" in str(e), str(e))

        print("== 10. 退出码翻译 ==")
        check("0 是成功", "好" in install.explain(0, "msi"), install.explain(0, "msi"))
        check("3010 要重启", "重启" in install.explain(3010, "msi"))
        check("1603 说得具体", "权限" in install.explain(1603, "msi"))
        check("1618 是撞车", "进行" in install.explain(1618, "msi"))
        check("9009 是命令没找到", "不存在" in install.explain(9009, "win"),
              install.explain(9009, "win"))
        check("没见过的码也说实话", "没有对照表" in install.explain(4242, "msi"),
              install.explain(4242, "msi"))
        check("is_admin 不炸", isinstance(install.is_admin(), bool))

        print("== 11. 装后验收 check() ==")
        ok, why = install.check(f"file:{Path(__file__).resolve()}")
        check("file: 存在 → 过", ok and "通过" in why, why)
        ok, why = install.check(f"file:{tmp / '没有.exe'}")
        check("file: 不存在 → 不过", not ok and "没通过" in why, why)
        ok, why = install.check("cmd:cmd /c exit 0")
        check("cmd: 能跑 → 过", ok, why)
        ok, why = install.check("cmd:cmd /c exit 7")
        check("cmd: 非 0 → 不过", not ok and "7" in why, why)
        ok, why = install.check(f"file:{Path(__file__).resolve()}\ncmd:cmd /c exit 0")
        check("多行全满足才算过", ok, why)
        ok, why = install.check(f"file:{Path(__file__).resolve()}\nfile:{tmp/'没有.bin'}")
        check("多行有一条不过就不过", not ok and "没有.bin" in why, why)
        ok, why = install.check("reg:HKLM\\SOFTWARE\\Microsoft\\Windows NT\\CurrentVersion")
        check("reg: 读得到 → 过", ok, why)
        ok, why = install.check("reg:HKLM\\SOFTWARE\\根本没有这一项XYZ")
        check("reg: 读不到 → 不过", not ok, why)
        ok, why = install.check("瞎写的一行")
        check("没前缀的行要说清怎么用", not ok and "没写前缀" in why, why)
        ok, why = install.check("")
        check("空 verify 算过但要说清没验", ok and "没要求" in why, why)

        print("== 12. 工具层 install_app ==")
        r = itools.install_app(str(tmp / "没有.msi"))
        check("包不在 → 拦住并说清", "不在这里" in r, r)
        r = itools.install_app(str(tmp / "a.zip"))
        check("类型不对 → 拦住", "只接" in r or "不认识的安装包类型" in r, r)

        calls = []
        real = itools.job_run
        itools.job_run = lambda **kw: (calls.append(kw) or "已经丢到后台跑了（j99）：")
        try:
            r = itools.install_app(str(fake_msi))
            check("调了 job_run", len(calls) == 1, calls)
            check("命令是 msiexec", calls[0]["cmd"].startswith("msiexec /i"), calls[0])
            check("任务名默认叫『装 …』", calls[0]["title"].startswith("装 "), calls[0]["title"])
            check("msi 带安装器日志", "install.log" in calls[0]["cmd"], calls[0]["cmd"])
            check("没给 verify 会提醒", "没给 verify" in r, r)
            check("返回里带完整命令", "msiexec" in r, r)

            calls.clear()
            r = itools.install_app(str(fake_exe), silent="/S", verify="file:C:\\x.exe",
                                   title="装 某某")
            check("exe 带 silent", "/S" in calls[0]["cmd"], calls[0]["cmd"])
            check("verify 原样传下去", calls[0]["verify"] == "file:C:\\x.exe", calls[0]["verify"])
            check("自定义任务名生效", calls[0]["title"] == "装 某某", calls[0]["title"])
            check("给了 verify 就不再提醒", "没给 verify" not in r, r)
            check("exe 不带 msi 日志", "install.log" not in calls[0]["cmd"], calls[0]["cmd"])
        finally:
            itools.job_run = real

        print("== 13. 通知进对话（真 _on_job_done）==")
        import os
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6.QtWidgets import QApplication                   # noqa: E402
        from ui.main_window import MainWindow                        # noqa: E402

        app = QApplication.instance() or QApplication([])            # noqa: F841
        got = []

        class FakeChat:
            def append_notice(self, text, ok=True):
                got.append((text, ok))

        class FakeSelf:
            chat = FakeChat()

            def _poll_tasks(self):
                pass

            def _update_info(self):
                pass

        body = "$ ffmpeg -i a.mp4\n帧 1\n帧 2\n帧 3\n压完了：a-out.mp4 18MB"
        MainWindow._on_job_done(FakeSelf(), "run", "压 4K", body)
        text, ok = got[-1]
        check("run 通知带 ✅ 和任务名", "✅" in text and "压 4K" in text, text)
        check("run 取的是结尾几行（结论在最后）", "压完了" in text, text)
        check("run 不把开头的命令头塞给用户", "ffmpeg -i" not in text, text)
        check("通知里不重复 `$ 命令` 回显", "$ " not in text, text)
        check("run 成功用正常字色", ok is True, ok)

        MainWindow._on_job_done(FakeSelf(), "fail", "装 某某", "$ msiexec /i x.msi\n错误 1603：致命错误")
        text, ok = got[-1]
        check("fail 通知带 ⚠️ 且标红", "⚠️" in text and ok is False, (text, ok))
        check("fail 把结尾错误带上", "1603" in text, text)

    finally:
        jobs.FILE, jobs.LOG_DIR = saved_file, saved_dir

    print(f"\n{passed} 通过 / {failed} 失败")
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
