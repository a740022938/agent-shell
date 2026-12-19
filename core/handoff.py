"""撞墙怎么换手：把"这个错 → 该换哪只手"写成一张表。

小模型（8B 这一档）撞墙时的两个毛病，都实测过：
一是**原样重试**同一组参数，二是**直接报"做不到"**收工。
而工具箱里明明有 shell / find_files / click_text 能绕过去。

把换手指令贴在**错误现场**（工具返回的那条结果后面）最管用——
那一步是模型注意力最集中的地方，比在 system 里写十条规则都有效。

这里只管"给什么建议"，不执行任何东西：判错的活还是在 agent._exec_one 里。
"""

# 顺序有意义：越具体的错排前面，先命中先给。
# 每条 = (命中关键词（小写，子串即可）, 换哪个手)
RULES = [
    (
        ("路径越界", "不在工作目录", "不在允许", "permissionerror",
         "拒绝访问", "access is denied", "0x80070005"),
        "换手：文件工具进不去这个位置。改用 shell 直接读"
        "（Get-ChildItem 列目录、Get-Content 读内容），"
        "或 find_files 按名字找。不要重复调同一个文件工具。",
    ),
    (
        ("filenotfound", "no such file", "找不到文件", "找不到路径",
         "does not exist", "系统找不到指定的"),
        "换手：路径是猜的。先 find_files 按文件名确认它在不在、真名叫什么，"
        "或 shell 列一下父目录，再决定下一步。别换个相近的路径接着猜。",
    ),
    (
        ("element not found", "没有找到", "找不到控件", "no element",
         "找不到文本", "未找到目标"),
        "换手：界面上没这个东西。先 screen_shot 看现场，"
        "再用 click_text 按字点，或 uia 拉控件树拿准名字。",
    ),
    (
        ("不是内部或外部命令", "commandnotfound", "无法将",
         "不是可识别的", "可执行程序"),
        "换手：命令本身不存在或写错了。读报错第一行，换写法"
        "（路径加引号、换 PowerShell 别名、用绝对路径）；"
        "还不成就说明缺什么，别反复敲同一个命令。",
    ),
    (
        ("timed out", "timeout", "超时", "等待响应超时"),
        "换手：范围缩小再来一次（少读几行、只查一条、单页不整站），"
        "或者换个更快的来源。同一请求再来一遍只会再超时一次。",
    ),
    (
        ("502", "503", "connection refused", "连接被拒绝", "无法连接",
         "connection error"),
        "换手：目标服务没起来或地址不对。先确认它在不在（shell 探一下端口），"
         "或者等几秒再试一次；连续两次一样就停下说清楚。",
    ),
]

# 同一组参数连续失败到这个次数：不再只给建议，直接把话说死
HARD_AT = 3


def hint(out: str, fails: int = 1) -> str:
    """给一条错误结果挑换手指令；认不出来就回空串（不乱猜）。

    out   工具返回的错误文本
    fails 这组参数已经连续失败几次（含本次）
    """
    text = (out or "").lower()
    if not text:
        return ""
    for keys, advice in RULES:
        if any(k in text for k in keys):
            if fails >= HARD_AT:
                return (advice + f"\n（这组参数已经连续失败 {fails} 次，"
                        "这次必须换一种做法；换不出来就停下，把卡在哪一句说清楚。）")
            return advice
    return ""


def is_wall(out: str) -> bool:
    """这条错误算不算"墙"（不是参数小错，而是这条路走不通）。"""
    text = (out or "").lower()
    return any(any(k in text for k in keys) for keys, _ in RULES)
