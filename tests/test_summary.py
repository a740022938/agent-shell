"""阶段小结：被裁早期消息抽目标 / 产物 / 要点，抽不出就为空。"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core import summary  # noqa: E402

ok = 0
fail = 0


def check(name, cond, extra=""):
    global ok, fail
    if cond:
        ok += 1
        print(f"  OK   {name}")
    else:
        fail += 1
        print(f"  FAIL {name}  {extra}")


print("阶段小结测试")

# 1 空消息不出小结
check("空消息返回空串", summary.brief([]) == "")

# 2 只有空内容也不出小结
check("全空内容返回空串",
      summary.brief([{"role": "user", "content": "   "},
                      {"role": "assistant", "content": ""}]) == "")

# 3 抽出最初目标
msgs = [
    {"role": "user", "content": "把桌面那份季度报告整理成一页摘要"},
    {"role": "assistant", "content": "已经读完报告，列了大纲。"},
]
b = summary.brief(msgs)
check("目标进小结", "季度报告" in b, b)
check("标明不是新指令", "不是当前新指令" in b, b)

# 4 产物路径进小结
msgs = [
    {"role": "user", "content": "处理这段音频"},
    {"role": "assistant", "content": "成片已出",
     "ui": {"arts": [{"path": "out/配音-1217.wav"}]}},
]
b = summary.brief(msgs)
check("产物路径进小结", "配音-1217.wav" in b, b)

# 5 答复要点限量、去重
msgs = [{"role": "user", "content": "干活"}]
for i in range(5):
    msgs.append({"role": "assistant", "content": f"第 {i} 步做完了，结论甲。"})
b = summary.brief(msgs)
check("要点最多三条", b.count("·") <= summary.MAX_POINTS, b)

# 6 产物限量
arts = [{"path": f"out/f{i}.txt"} for i in range(10)]
msgs = [{"role": "user", "content": "批量处理"},
        {"role": "assistant", "content": "好了", "ui": {"arts": arts}}]
b = summary.brief(msgs)
check("产物最多六条", b.count("out/") == summary.MAX_ARTIFACTS, b)

# 7 markdown 记号被洗掉（标题行自带 ##，只查内容行）
msgs = [{"role": "user", "content": "**重点**：整理 #清单 `x`"},
        {"role": "assistant", "content": "### 已完成 报表 | 表格"}]
b = summary.brief(msgs)
body = "\n".join(b.splitlines()[1:])
check("星号竖线不进内容", "*" not in body and "|" not in body, b)

# 8 目标超长被截
long = "整理这份材料" + "啊" * 300
b = summary.brief([{"role": "user", "content": long}])
check("目标截断在限额内", "啊" * summary.MAX_GOAL_CHARS not in b, b)

# 9 被裁切片之外的消息不参与（调用方负责传 lost 切片）
msgs = [{"role": "user", "content": "最早的问题"},
        {"role": "assistant", "content": "后来的答复"}]
b = summary.brief(msgs[:1])
check("只抽传入切片", "后来的答复" not in b, b)

# 10 无产物 / 无要点时只留目标
msgs = [{"role": "user", "content": "先把目标定下来，产物和要点后面再说"}]
b = summary.brief(msgs)
check("只留目标", "最初目标：" in b and "已落盘产物" not in b and "此前进展" not in b, b)

# 11 入参是原始存档形态（带 ui 字段）：ui 里没产物时，内容抽取照常
msgs = [
    {"role": "user", "content": "整理这份清单", "ui": {"something": 1}},
    {"role": "assistant", "content": "大纲列好了", "ui": {"arts": []}},
]
b = summary.brief(msgs)
check("带 ui 不影响目标抽取", "清单" in b, b)
check("空 arts 不当产物", "已落盘产物" not in b, b)

print(f"\n阶段小结测试 {ok}/{ok + fail}: " + ("通过" if not fail else "有失败"))
sys.exit(1 if fail else 0)
