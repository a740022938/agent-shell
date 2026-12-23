"""自治长程任务（Autonomous Long-horizon Agent）内核。

分层（core 不含 Qt，UI 只对接这里的事件和账目）：
  task.py   账目 / 落盘 / 状态常量
  guard.py  跨轮护栏：时长、预算、回炉、死循环、空回
  critic.py  执行级验收：退出码 / 测试 / 文件存在，不靠模型自述；validate 事前体检判据可执行性
  runtime.py 状态机 + 反复唤起 Agent + 事件上抛
"""
