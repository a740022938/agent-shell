"""朗读功能测试：手机端 Web Speech 接线 + 桌面端 Qt 本地语音链路。

手机端是纯前端 JS（PAGE 字符串），这里只核锚点都在、接线没断；
桌面端 offscreen 下构造视图，验文本清洗、按钮挂载与打断钩子不炸。

跑法：venv\\Scripts\\python.exe tests\\test_tts_read.py
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from PySide6.QtWidgets import QApplication                     # noqa: E402

from core.phone.page import PAGE                               # noqa: E402
from ui.widgets import chat_view, tts                          # noqa: E402

PASS = FAIL = 0


def ok(cond, name):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  ok   {name}")
    else:
        FAIL += 1
        print(f"  FAIL {name}")


def main():
    app = QApplication.instance() or QApplication([])

    print("— 手机端：PAGE 朗读接线 —")
    for anchor in ("speechSynthesis", "selSpeak", "selVoice", "selRate", "Speaker",
                   "attachSpeak", "mdToPlain", "autoRead", "自动朗读新回复", "voiceName",
                   "voiceRate", "fillVoiceOptions", "_cantonese", "普通话优先"):
        ok(anchor in PAGE, f"PAGE 含 {anchor}")
    ok('localStorage.getItem("autoRead")' in PAGE, "自动朗读偏好存 localStorage")
    ok('localStorage.getItem("voiceName")' in PAGE, "语音选择偏好存 localStorage")
    ok('localStorage.getItem("voiceRate")' in PAGE, "语速偏好存 localStorage")
    ok("u.rate = this._webRate" in PAGE, "朗读语速取档位映射")
    ok('id="voiceDiag"' in PAGE, "抽屉里有语音诊断块")
    ok("renderVoiceDiag" in PAGE, "语音清单与判定被渲染出来")
    ok('id="selMode"' in PAGE, "抽屉里有朗读方式下拉")
    ok('localStorage.getItem("speakMode")' in PAGE, "朗读方式存本地偏好")
    ok("/api/tts" in PAGE, "朗读走后端合成接口")
    ok("_playBackend" in PAGE, "后端合成音频被播放")
    ok("useBackend" in PAGE, "自动判断是否回落后端")
    ok("_ensureAudio" in PAGE, "后端音频复用挂页面的隐藏节点")
    ok("appendChild" in PAGE, "音频节点插入文档避免游离元素限制")
    ok("vs[0] || null" in PAGE, "无普通话时兜底任意语音，先保证出声")
    ok('"busy"' in PAGE or "busy" in PAGE, "后端合成期按钮置忙碌态")
    ok("离线合成中" in PAGE, "等待期提示离线合成中")
    ok("attachSpeak(msgEl, currentBubble)" in PAGE, "done 后给实时气泡挂喇叭")
    ok("attachSpeak(b, bub)" in PAGE, "历史助手气泡也挂喇叭")
    ok("Speaker.stop()" in PAGE, "发送/新会话/切会话时打断朗读")
    ok('id="selSpeak"' in PAGE, "抽屉里有朗读下拉")

    print("— 桌面端：文本清洗 —")
    plain = tts.md_to_plain("**你好** 这是一段 `代码` 示例\n- 条目一\n[链接](http://x)")
    ok(plain == "你好 这是一段 代码 示例\n条目一\n链接", f"markdown 洗成纯文本：{plain!r}")
    plain_code = tts.md_to_plain("正文\n```\nprint(1)\n```\n结尾")
    ok("代码略" in plain_code and "print(1)" not in plain_code, "代码块念「代码略」不读源码")
    ok(tts.md_to_plain("") == "", "空文本清洗后为空")

    print("— 桌面端：按钮与打断链路 —")
    ok(isinstance(tts.available(), bool), "available 返回布尔")
    row = chat_view.BotRow("**正文** 一条回复", {"fg": "#fff"})
    if tts.available():
        ok(row._speak_btn is not None, "朗读按钮已挂载")
        ok(row._speak_btn.text() == "朗读", "按钮文案是「朗读」")
        ok(row._speak_btn.isCheckable(), "按钮可勾选（朗读中高亮）")
    else:
        ok(row._speak_btn is None, "缺语音后端时朗读按钮隐藏，不炸")

    chat = chat_view.ChatView()
    ok(callable(chat._deselect_speak), "视图挂了打断钩子")
    chat._deselect_speak()                       # 清高亮，不该炸
    tts.stop()                                   # 离线打断，不该炸
    ok(isinstance(tts.is_speaking(), bool), "is_speaking 返回布尔")

    tts.set_rate_level("slow")
    ok(tts.rate_level() == "slow", "慢档可回读")
    tts.set_rate_level("fast")
    ok(tts.rate_level() == "fast", "快档可回读")
    tts.set_rate_level("bogus")
    ok(tts.rate_level() == "normal", "非法档位回落正常")
    # Qt rate 范围 -1~1，0.0 为正常；正常档必须锚 0.0，慢负快正，不能再锚到 0.5 一类偏快值
    ok(tts._QT_RATE["normal"] == 0.0, "正常档对齐 Qt 0.0 语速")
    ok(tts._QT_RATE["slow"] < 0.0 < tts._QT_RATE["fast"], "慢档为负、快档为正")
    tts.set_rate_level("normal")

    print(f"\n朗读测试 {PASS + FAIL}/{PASS + FAIL}，通过 {PASS}，失败 {FAIL}")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
