# -*- coding: utf-8 -*-
"""U1 门面契约：Controller 把窗口动作转发到 Agent / Runtime，会话读取收口。"""
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core import config, tools  # noqa: E402
from core.agent import Agent  # noqa: E402
from core.session import Session  # noqa: E402
from core.autonomous import task as taskmod  # noqa: E402
from ui.controller import Controller  # noqa: E402

checks = []


def check(name, ok, detail=""):
    checks.append(ok)
    print(("  OK  " if ok else "  FAIL") + f" {name}" + (f" — {detail}" if detail else ""))


def main():
    cfg = config.load()
    tools.configure(cfg)
    agent = Agent(cfg, lambda ev: None, session=Session())
    ctl = Controller(agent)

    # 会话读取转发
    check("初始会话有 id", bool(ctl.session_id()), ctl.session_id())
    check("messages 是空列表", ctl.session_messages() == [])
    check("usage 是 dict", isinstance(ctl.session_usage(), dict))

    # 发消息走门面落到当前会话
    ctl.send("第一句问题", ["img.png"])
    msgs = ctl.session_messages()
    check("send 落了一条 user 消息", len(msgs) == 1 and msgs[0]["role"] == "user",
          str(msgs))
    check("附件带到会话", msgs[0].get("images") == ["img.png"], str(msgs[0].get("images")))

    # 换会话：新空会话 / 载入指定会话
    ctl.new_session()
    check("new_session 换成空会话", ctl.session_messages() == [])
    other = Session()
    other.add_user("别的会话")
    ctl.load_session(other)
    check("load_session 切到指定会话",
          ctl.session_id() == other.id and len(ctl.session_messages()) == 1)

    # 回调类门面方法：只验证转发到 agent、不抛
    ctl.resolve_approval("c1", True)
    ctl.resolve_answer("c2", ["甲"])
    ctl.resolve_grant("c3", False)
    check("审批/问答/授权回调不抛", agent._approval == {"call_id": "c1", "allow": True}
          and agent._answer == {"call_id": "c2", "picks": ["甲"]}
          and agent._grant == {"call_id": "c3", "allow": False})

    # 配置同步门面
    ctl.sync_cfg(cfg)
    check("sync_cfg 同步 agent.cfg/client.cfg",
          agent.cfg is cfg and agent.client.cfg is cfg)

    # 自治任务：未启动时 task 为 None
    check("未启动自治时 runtime_task 为 None", ctl.runtime_task() is None)

    # 门面起 runtime：task 落位；确认 / 停止回调只转发、不抛（不起线程）
    ctl.start_autonomous("验收用目标", "sess-x")
    task = ctl.runtime_task()
    check("start_autonomous 落位 task",
          task is not None and task.get("goal") == "验收用目标", str(task))
    ctl.confirm_acceptance([{"kind": "tests", "cmd": "pytest -q"}])
    check("confirm_acceptance 非等待态不抛", True)
    ctl.stop_autonomous()
    check("stop_autonomous 不抛", True)

    # 恢复已有自治任务：门面把存盘账装进 runtime，附现场核对结果（4.1）
    tmp = Path(tempfile.mkdtemp(prefix="ctl-auto-"))
    saved_dir = taskmod._OVERRIDE_DIR
    taskmod._OVERRIDE_DIR = tmp
    try:
        t = taskmod.new("中途的活", "sess-x")
        t["state"] = taskmod.RUNNING
        t["artifacts"] = [{"path": "nope.py", "name": "nope.py"}]
        taskmod.save(t)

        ctl2 = Controller(Agent(cfg, lambda ev: None, session=Session()))
        rt2 = ctl2.resume_autonomous(t["id"])
        check("resume_autonomous 落位 task",
              ctl2.runtime_task()["id"] == t["id"], str(ctl2.runtime_task()))
        check("恢复核对出缺失产物",
              rt2.resume_check is not None
              and len(rt2.resume_check["missing"]) == 1, rt2.resume_check)
    finally:
        taskmod._OVERRIDE_DIR = saved_dir

    # 删除门面：删当前 runtime 对应账后，账文件消失、门面 runtime 清空
    tmp3 = Path(tempfile.mkdtemp(prefix="ctl-del-"))
    saved_dir3 = taskmod._OVERRIDE_DIR
    taskmod._OVERRIDE_DIR = tmp3
    try:
        td = taskmod.new("要删掉的活", "sess-x")
        td["state"] = taskmod.RUNNING
        taskmod.save(td)
        ctl3 = Controller(Agent(cfg, lambda ev: None, session=Session()))
        ctl3.resume_autonomous(td["id"])
        check("删除前账文件在", (tmp3 / f"{td['id']}.json").exists())
        ctl3.delete_autonomous(td["id"])
        check("删除后账文件消失", not (tmp3 / f"{td['id']}.json").exists())
        check("删除后门面 runtime 清空", ctl3.runtime_task() is None)
    finally:
        taskmod._OVERRIDE_DIR = saved_dir3

    ok = all(checks)
    print(f"\n门面契约测试 {sum(checks)}/{len(checks)}:", "通过" if ok else "失败")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
