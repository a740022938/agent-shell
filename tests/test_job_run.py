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

        print("== 2b. 周期命令跑完回 pending，排下一次 ==")
        events.clear()
        pj = jobs.add("run", cmd=f'"{PY}" -c "print(123)"',
                      when={"type": "every", "seconds": 3600}, timeout=60, title="周期")
        sc.tick()
        wait_state(pj["id"], ("running",), 5)
        pend = wait_state(pj["id"], ("pending",), 30)
        check("周期跑完回 pending", pend.get("state") == "pending", pend.get("state"))
        check("周期任务仍启用", pend.get("enabled") is True, pend.get("enabled"))
        check("下次排在一小时后", float(pend.get("next_ts") or 0) > time.time() + 300,
              pend.get("next_ts"))
        jobs.remove(pj["id"])  # 复位序号，避免占掉后面 j2 的位置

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

        # 桩住清理/额度链路：核对超时走 kill_tree（杀透孙进程）、退出后 close_job
        from core import execproc as ep  # noqa: E402
        kill_pids, closed_jobs = [], []
        orig_kill, orig_attach, orig_close = ep.kill_tree, ep.attach_memory_limit, ep.close_job
        ep.kill_tree = lambda pid: (kill_pids.append(pid), True)[1]
        ep.attach_memory_limit = lambda p, mb: ("job-h", mb)
        ep.close_job = lambda j: closed_jobs.append(j)
        try:
            jk = jobs.add("run", cmd=f'"{PY}" -c "import time; time.sleep(30)"',
                          timeout=1, title="超时杀树核对")
            sc.tick()
            sk = wait_state(jk["id"], ("done", "failed"), 40)
            check("桩链路任务落 failed", sk.get("state") == "failed", sk.get("state"))
            check("超时按进程树杀透", len(kill_pids) >= 1, kill_pids)
            check("退出后关闭 Job 句柄", len(closed_jobs) >= 1, closed_jobs)
        finally:
            ep.kill_tree, ep.attach_memory_limit, ep.close_job = orig_kill, orig_attach, orig_close

        print("== 5b. 多行命令 ==")
        # 多行「命令序列」要能跑：cmd 逐行执行，落成 bat 正好对
        seq = f'echo 第一行\r\necho 第二行\r\necho 收工'
        mjob = jobs.add("run", cmd=seq, timeout=60, title="多行命令序列")
        sc.tick()
        mj = wait_state(mjob["id"], ("done", "failed"), 40)
        mtext = (mj.get("last") or {}).get("text") or ""
        check("多行命令序列跑完了", mj.get("state") == "done", (mj.get("state"), mtext))
        check("三行都执行了", "第一行" in mtext and "第二行" in mtext and "收工" in mtext, mtext)
        check("落了 .bat 并说明", (tmp / "logs" / f"{mjob['id']}.bat").exists(),
              list((tmp / "logs").glob("*")))
        check("日志头写了 bat 去向", "已存成" in mtext, mtext)

        # 多行代码塞进引号：cmd 装不下，必须明确失败 + 给出路，绝不能假成功
        bad_cmd = f'"{PY}" -X utf8 -c "import time\nfor i in range(3):\n    print(i)"'
        bjob = jobs.add("run", cmd=bad_cmd, timeout=60, title="多行塞引号")
        sc.tick()
        sj = wait_state(bjob["id"], ("done", "failed"), 30)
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

        print("== 5c. cwd 起前围栏 ==")
        # 越界 cwd 不起进程、按失败写账；合法 cwd（工作目录内）照常跑。
        from core.tools import registry as reg  # noqa: E402
        out_dir = str(ROOT)  # 工程根在例外根内，合法
        outside = "C:\\Windows\\Temp\\__no_such_dir__"
        obad = jobs.add("run", cmd=f'"{PY}" -c "print(1)"',
                        cwd=outside, timeout=30, title="越界目录")
        sc.tick()
        ob = wait_state(obad["id"], ("done", "failed"), 30)
        check("越界 cwd 落 failed", ob.get("state") == "failed", ob.get("state"))
        check("说明目录越界", "越界" in ((ob.get("last") or {}).get("text") or ""),
              (ob.get("last") or {}).get("text"))
        check("越界没起进程（秒数≈0）", float(ob.get("seconds", 99)) < 1, ob.get("seconds"))

        ogood = jobs.add("run", cmd=f'"{PY}" -c "print(99)"',
                         cwd=out_dir, timeout=30, title="合法目录")
        sc.tick()
        og = wait_state(ogood["id"], ("done", "failed"), 30)
        check("合法 cwd 照常 done", og.get("state") == "done", og.get("state"))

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

        # 校验子进程走最小化 env：密钥类不下放；超长输出被截断
        import os as _os  # noqa: E402
        _os.environ["AGENT_VERIFY_TEST_KEY"] = "sk-secret-xyz"
        try:
            code, out = install._run_verify(f'"{PY}" -c "import os;print(os.environ.get(\'AGENT_VERIFY_TEST_KEY\',\'gone\'))"')
            check("校验子进程不下放密钥", "gone" in out, out)
            code2, out2 = install._run_verify(
                f'"{PY}" -c "print(\'x\'*800)"')
            check("校验输出超长被截断", len(out2) <= install._VERIFY_KEEP + 1,
                  f"len={len(out2)}")
        finally:
            _os.environ.pop("AGENT_VERIFY_TEST_KEY", None)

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

        print("== 14. 看跑到哪了：tail / peek_progress / job_tail ==")
        big = tmp / "big.log"
        big.write_text("\n".join(f"第 {i} 行" for i in range(1, 5001)), encoding="utf-8")
        t = jobs.tail(big, 5)
        check("tail 取最后 5 行", t.splitlines() == [f"第 {i} 行" for i in range(4996, 5001)],
              t.splitlines()[:2])
        check("大文件不整份读进来", len(t) < 120, len(t))
        check("要的比有的多就给全部", len(jobs.tail(big, 99999, max_bytes=10**7).splitlines()) == 5000)
        check("文件不在给空串", jobs.tail(tmp / "没有.log") == "")
        check("路径为空给空串", jobs.tail("") == "")

        # 从中间截开的那一行是半截，必须丢掉——不然会报半条命令或半个进度
        split = tmp / "split.log"
        split.write_bytes(b"AAAA\nBBBB\nCCCC\nDDDD\n")
        check("截断处的半行被丢掉",
              all(len(x) == 4 for x in jobs.tail(split, 10, max_bytes=9).splitlines()),
              jobs.tail(split, 10, max_bytes=9).splitlines())

        check("抓百分比取最后一个", jobs.peek_progress("10% 42%")["pct"] == 42.0,
              jobs.peek_progress("10% 42%"))
        check("百分比带小数点也认", jobs.peek_progress("已下载 87.5%")["pct"] == 87.5,
              jobs.peek_progress("已下载 87.5%"))
        check("超过 100% 不算进度", jobs.peek_progress("压缩比 150%") == {},
              jobs.peek_progress("压缩比 150%"))
        r = jobs.peek_progress("正在处理 3/10 个文件")
        check("抓「3/10」这种", r.get("i") == 3 and r.get("n") == 10, r)
        check("比例取最后一个", jobs.peek_progress("1/5 … 4/5").get("i") == 4,
              jobs.peek_progress("1/5 … 4/5"))
        check("抓不到就返回空（不猜）", jobs.peek_progress("版本 1.2.3 编译中") == {},
              jobs.peek_progress("版本 1.2.3 编译中"))
        check("空文本返回空", jobs.peek_progress("") == {})

        # 真起一条 12 秒的，跑的中途看一次、跑完再看一次
        slow = ("import time\n" if False else
                "import time;[ (print(f'复制文件 {i*10}%', flush=True), time.sleep(1.5)) for i in range(1, 6) ];"
                "print('装完啦')")
        jobs.add("run", cmd=f'"{PY}" -X utf8 -c "{slow}"', timeout=60, title="慢慢装")
        sc.tick()
        time.sleep(2.2)
        # 找这条任务的 id（前面测试已用掉若干编号）
        sid = [j["id"] for j in jobs.load() if j.get("title") == "慢慢装"][0]
        out = jtools.job_tail(sid, lines=5)
        check("在跑时说是「在跑」", "在跑" in out, out)
        check("在跑时给「已跑多久」", "已跑" in out, out)
        check("在跑时带进度线索并标明是抄日志的", "进度线索" in out and "不一定准" in out, out)
        check("带日志末尾几行", "复制文件" in out, out)
        check("标出日志在哪", ".log" in out, out)

        done_j = wait_state(sid, ("done", "failed"), 60)
        out = jtools.job_tail(sid)
        check("跑完说「跑完了」", "跑完了" in out, out)
        # 这条命令不是安装包，别把退出码 0 说成"装好了"——普通命令说"正常结束"
        check("跑完给退出码和翻译", "退出码 0" in out and "正常结束" in out, out)
        check("普通命令不冒装软件的话", "装好了" not in out, out)
        check("跑完说跑了多少秒", "跑了" in out, out)
        check("跑完结论在日志尾里", "装完啦" in out, out)

        out = jtools.job_tail("j999")
        check("id 不存在要说清现有的", "没有 j999" in out and "现有的" in out, out)

        jobs.add("flow", flow="假流程", when={"type": "every", "seconds": 60}, title="流程任务")
        fid = [j["id"] for j in jobs.load() if j.get("kind") == "flow"][0]
        out = jtools.job_tail(fid)
        check("非 run 任务明确说只用于 job_run", "只用于" in out or "不是后台命令" in out, out)

        # 不给 id：没有在跑的时候应给出路，而不是空
        # 先等干净的现场：前面几条可能还在跑（甚至有还没 tick 的 pending），
        # 那会走「在跑」那条分支。pending 的先 tick 起来再等它落账。
        for _ in range(3):
            pend = [j for j in jobs.load()
                    if j.get("kind") == "run" and j.get("state") in ("pending", "running")]
            if not pend:
                break
            sc.tick()
            for j in pend:
                wait_state(j["id"], ("done", "failed", "lost"), 60)
        out = jtools.job_tail()
        check("没在跑时不留空", len(out) > 6, out)
        check("没在跑时直接把最近跑完的那条展开（别让人再问一遍）",
              "最近跑完的是" in out and "跑了" in out, out)

        # 两条同时在跑：不给 id 就得先问要哪个，别瞎猜
        short = f'"{PY}" -X utf8 -c "import time;time.sleep(6)"'
        jobs.add("run", cmd=short, timeout=60, title="并跑甲")
        jobs.add("run", cmd=short, timeout=60, title="并跑乙")
        sc.tick()
        time.sleep(1.5)
        out = jtools.job_tail()
        check("两个在跑时列出来问要哪个", "同时有 2 个在跑" in out, out)
        check("列出来的带任务名", "并跑甲" in out and "并跑乙" in out, out)
        wait_state("j14", ("done", "failed"), 40)
        wait_state("j15", ("done", "failed"), 40)

        print("== 14b. 失败了：第一处像错的地方 ==")
        # 用 Path 不用 os：本函数后面第 15 节里有 `import os`，会把 os 变成局部变量
        d = Path(tempfile.mkdtemp(prefix="errscan-"))

        def log_of(name, text):
            p = d / name
            p.write_text(text, "utf-8")
            return str(p)

        check("文件不在就返回空", jobs.scan_error(str(d / "没有.txt")) == {}, "")
        check("空路径返回空", jobs.scan_error("") == {}, "")
        check("干净的日志不误报",
              jobs.scan_error(log_of("ok.log", "$ echo hi\nhi\n全部完成\n")) == {}, "")

        # 「0 errors」是在报平安
        p = log_of("safe.log", "编译完成\n0 errors, 0 warnings\n")
        check("0 errors 不算错", jobs.scan_error(p) == {}, jobs.scan_error(p))

        # 命令回显里带 error 字样，不算（那是命令本身）
        p = log_of("echo.log", '$ python -c "raise error"\n好了\n')
        check("命令回显行不算错", jobs.scan_error(p) == {}, jobs.scan_error(p))

        # 真正的错：python 的 traceback
        body = "\n".join([
            "$ python 坏脚本.py",
            "开始跑",
            "加载配置",
            "Traceback (most recent call last):",
            '  File "坏脚本.py", line 3, in <module>',
            "ModuleNotFoundError: No module named 'foo'",
            "后面还有一堆连锁反应",
            "又一条 Error: 这是第二处，不该报它",
        ]) + "\n"
        p = log_of("py.log", body)
        hit = jobs.scan_error(p)
        check("Traceback 本身不作答案，翻到异常那一行",
              bool(hit) and "ModuleNotFoundError" in str(hit.get("text")), hit)
        check("行号是异常行的行号（第 6 行）", hit.get("line") == 6, hit)
        check("只报第一处，不报后面那条 Error", "第二处" not in str(hit.get("text")), hit)
        check("翻成人话带行号", "第一处像错的地方（第 6 行）" in jobs.explain_error(hit),
              jobs.explain_error(hit))

        # Traceback 后面要是没有顶格行（日志被截断），就退回报 Traceback 那行
        p = log_of("cut.log", "跑起来\nTraceback (most recent call last):\n  File \"x.py\", line 1\n")
        hit = jobs.scan_error(p)
        check("Traceback 被截断时退回报它自己",
              bool(hit) and hit.get("line") == 2, hit)

        # 中文错误也要认（cmd / 中文系统的典型话）
        p = log_of("zh.log", "开始\n'某某' 不是内部或外部命令，也不是可运行的程序\n")
        hit = jobs.scan_error(p)
        check("认得 cmd 的「不是内部或外部命令」", bool(hit) and hit.get("line") == 2, hit)

        p = log_of("zh2.log", "开始\n复制文件：拒绝访问。\n")
        check("认得「拒绝访问」", bool(jobs.scan_error(p)), jobs.scan_error(p))

        # 只读前 max_bytes：截断之后的不看（不然一个几百 MB 的日志扫到天荒地老）
        many = "\n".join([f"正常第 {i} 行" for i in range(1, 200)])
        p = log_of("big.log", many + "\nError: 在后面很远的地方\n")
        check("超过 max_bytes 就不再往后读",
              jobs.scan_error(p, max_bytes=200) == {},
              jobs.scan_error(p, max_bytes=200))
        check("没限量时能找到那条", bool(jobs.scan_error(p, max_bytes=10 ** 6)),
              jobs.scan_error(p, max_bytes=10 ** 6))

        check("没找到时如实说没找到", "没找到像错的行" in jobs.explain_error({}),
              jobs.explain_error({}))

        # job_tail 在失败时把这一行带出来
        jf = jobs.add("run", cmd='"cmd.exe" /c exit 3', timeout=60, title="故意失败")
        fj = jf["id"]
        flog = jobs.LOG_DIR / f"{fj}.log"
        jobs.LOG_DIR.mkdir(parents=True, exist_ok=True)
        flog.write_text("开始\nModuleNotFoundError: No module named 'foo'\n结尾\n", "utf-8")
        jobs.patch(fj, state="failed", code=3, seconds=0.2,
                   log=str(flog), started=time.time() - 1, ended=time.time())
        out = jtools.job_tail(fj)
        check("失败时 job_tail 带出第一处错", "第一处像错的地方（第 2 行）" in out, out)
        check("带上原文", "No module named" in out, out)
        jobs.patch(fj, state="failed", code=-1, log=str(log_of("empty.log", "跑着跑着被掐了\n")))
        out = jtools.job_tail(fj)
        check("日志里没错误行就明说没找到", "没找到像错的行" in out, out)
        jobs.patch(fj, state="done", code=0)
        out = jtools.job_tail(fj)
        check("成功时不加这句（没坏就别吓人）", "第一处像错的地方" not in out, out)
        jobs.remove(fj)

        # 14c failure_brief：把「这条挂了」整理成一段能直接发给模型的话
        blog = jobs.LOG_DIR / "brief-src.log"
        blog.write_text("开始跑\n" + "".join([f"正常第 {i} 行\n" for i in range(1, 60)])
                        + "Traceback (most recent call last):\n"
                          '  File "x.py", line 3, in <module>\n'
                          "ModuleNotFoundError: No module named 'foo'\n", "utf-8")
        bj = {"id": "j9", "title": "装依赖", "cmd": 'python  -c   "import foo"',
              "code": 1, "seconds": 2.5, "log": str(blog)}
        said = jobs.failure_brief(bj)
        first = said.splitlines()[0]
        check("开头就说清是哪条", first == "后台任务 j9「装依赖」跑失败了。", first)
        check("带上命令（空白已压平）", '命令：python -c "import foo"' in said, said.splitlines()[1])
        check("带上退出码和耗时", "退出码 1，跑了 2.5 秒" in said, said)
        check("带上第一处错行", "ModuleNotFoundError" in said, said)
        check("只贴尾巴不贴整份（60 行里不出现第 1 行）", "正常第 1 行" not in said,
              [ln for ln in said.splitlines() if "正常第" in ln][:2])
        check("说清要它干嘛", "怎么修" in said, said.splitlines()[-1])

        # 每行最多 300 字：日志里出现一整行几万字的时候别把上下文撑爆
        longlog = jobs.LOG_DIR / "brief-long.log"
        longlog.write_text("x" * 5000 + "\n", "utf-8")
        said = jobs.failure_brief({"id": "j10", "title": "长行", "cmd": "echo", "code": 1,
                                   "log": str(longlog)}, tail_lines=5)
        check("超长行被裁到 300 字", all(len(ln) <= 300 for ln in said.splitlines()),
              max(len(ln) for ln in said.splitlines()))

        # 日志文件都不在了也得能出话，不能崩
        said = jobs.failure_brief({"id": "j11", "title": "没日志", "cmd": "echo", "code": 1,
                                   "log": str(jobs.LOG_DIR / "没有这个.log")})
        check("文件不在也能出话", "后台任务 j11" in said and "没找到像错的行" in said, said)
        check("没日志就不贴空尾巴", "日志最后" not in said, said)
        for p in (blog, longlog):
            try:
                p.unlink()
            except OSError:
                pass

        # 14d 真工程噪音：这些行是照着真实工具输出抄的，别再退回去误报
        def first(body: str):
            return jobs.scan_error(log_of("noise.log", body))

        hit = first("a.ts(5,7): error TS2322: Type 'string' is not assignable to type 'number'.\n")
        check("认得 tsc 的 error TS2322", bool(hit) and "TS2322" in hit["text"], hit)

        hit = first("加载 error-stack-parser 模块\nError: 真正的错\n")
        check("npm 包名 error-stack-parser 不算错，报下一行真错",
              bool(hit) and hit["line"] == 2, hit)

        hit = first("npm warn deprecated error-stack-parser@2.1.4: use newer\n"
                    "npm error code E404\n")
        check("npm 的 warn 行不算错，落到 npm error",
              bool(hit) and "E404" in hit["text"], hit)

        check("变量名 isError 不算错", first("const isError = true;\n") == {},
              first("const isError = true;\n"))
        check("路径里的 error_logs 目录不算错",
              first("正在扫描 D:\\proj\\error_logs\\a.txt\n完成\n") == {},
              first("正在扫描 D:\\proj\\error_logs\\a.txt\n完成\n"))

        hit = first("ModuleNotFoundError: No module named 'x'\n")
        check("首字母大写的驼峰异常仍认得", bool(hit), hit)
        hit = first("IOException: 读不了\n")
        check("IOException 也认得", bool(hit), hit)
        hit = first("Build FAILED\n")
        check("大写 FAILED 仍认得", bool(hit), hit)

        print("== 15. 界面：通知进对话（真 _on_job_done）==")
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

            def _push_notification(self, *a, **k):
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
