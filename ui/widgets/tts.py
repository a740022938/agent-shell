"""桌面端朗读：Qt 自带系统语音（离线、零新依赖，不联网不花钱）。

跟手机端的 Web Speech 是两套实现：手机走浏览器系统音，桌面走
QTextToSpeech（WinRT 引擎，本机自带 Huihui/Yaoyao/Kangkang 三个中文语音）。

对外：
  available()        能不能用；不可用（缺后端/构造失败）一律静默退化成不响
  speak(text, done)  念一段；再调一次会打断上一段；done 在念完/出错时回调一次
  stop()             打断当前朗读
  is_speaking()      此刻是否在念
  md_to_plain(md)    把 markdown 洗成适合朗读的纯文本

朗读是异步的，say() 立刻返回，不会卡住主线程。
"""
from __future__ import annotations

import re

_speaker = None
_fail = ""
_done_cb = None

# 三档语速：键是统一档位，值是 Qt QTextToSpeech 的 rate（范围 -1~1，0.0 为正常语速，负慢正快）
RATE_LEVELS = ("slow", "normal", "fast")
_QT_RATE = {"slow": -0.3, "normal": 0.0, "fast": 0.3}
_rate_level = "normal"

# 打断钩子：开始念新一段之前，由界面层挂上来清掉上一行按钮的高亮
# （tts 模块不知道有哪些按钮，跟音频卡的 _HUSH_HOOK 一个思路）
_INTERRUPT = [None]


def set_rate_level(level: str) -> None:
    """设朗读语速档位（slow/normal/fast）；引擎已起来就立刻套用。"""
    global _rate_level
    _rate_level = level if level in _QT_RATE else "normal"
    sp = _speaker
    if sp is not None:
        try:
            sp.setRate(_QT_RATE[_rate_level])
        except Exception:          # noqa: BLE001
            pass


def rate_level() -> str:
    return _rate_level


def set_interrupt_hook(fn) -> None:
    _INTERRUPT[0] = fn


def _ensure():
    """懒加载单例。QApplication 已起来后再构造；任何一步炸了就退回不可用。"""
    global _speaker
    if _speaker is not None:
        return _speaker
    try:
        from PySide6.QtTextToSpeech import QTextToSpeech
        sp = QTextToSpeech()
        voices = sp.availableVoices()

        def _cantonese(v):
            loc = v.locale().name().lower().replace("_", "-")
            nm = v.name().lower()
            return any(x in loc for x in ("hk", "mo", "hant", "tw", "yue")) or "cantonese" in nm

        def _mandarin(v):
            loc = v.locale().name().lower()
            return any(x in loc for x in ("cn", "sg", "hans", "cmn")) or "普通话" in v.name()

        # 先挑普通话，再挑其它非粤语中文；别把 zh-HK/繁体当成普通话
        zh = next((v for v in voices if _mandarin(v) and not _cantonese(v)), None)
        zh = zh or next((v for v in voices
                         if v.locale().name().lower().startswith("zh") and not _cantonese(v)), None)
        if zh:
            sp.setVoice(zh)
        sp.setRate(_QT_RATE[_rate_level])
        sp.stateChanged.connect(_on_state)
        _speaker = sp
    except Exception as e:          # noqa: BLE001
        _fail = str(e)
    return _speaker


def _on_state(state) -> None:
    """念完 / 出错 → 回调一次并清空。Paused 不算结束，暂停后还会接着念。"""
    global _done_cb
    if state in (getattr(_speaker.State, "Ready", None),
                 getattr(_speaker.State, "Error", None)):
        if _done_cb is not None:
            cb, _done_cb = _done_cb, None
            cb()


def available() -> bool:
    return _ensure() is not None


def speak(text: str, done=None) -> bool:
    """念一段。空文本直接返回 False，不占语音通道。"""
    sp = _ensure()
    if sp is None:
        return False
    plain = md_to_plain(text)
    if not plain:
        return False
    global _done_cb
    if _INTERRUPT[0] is not None:
        _INTERRUPT[0]()             # 先让界面层撤掉上一行的「朗读中」高亮
    sp.stop()                       # 打断上一段，避免两句叠在一起
    sp.setRate(_QT_RATE[_rate_level])
    _done_cb = done
    sp.say(plain)
    return True


def stop() -> None:
    global _done_cb
    if _speaker is not None:
        _speaker.stop()
    _done_cb = None


def is_speaking() -> bool:
    if _speaker is None:
        return False
    return _speaker.state() == getattr(_speaker.State, "Speaking", None)


def md_to_plain(md: str) -> str:
    """markdown → 朗读用纯文本。

    代码块念「代码略」而不是把整段源码读出来；链接留标题；加粗/反引号/
    列表符/标题井号这些排版符号去掉，否则念出来一串星号和井号。
    """
    t = str(md or "")
    t = re.sub(r"```[\s\S]*?```", "（代码略）", t)
    t = re.sub(r"!\[([^\]]*)\]\([^)]*\)", r"\1", t)
    t = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", t)
    t = re.sub(r"^#{1,6}\s*", "", t, flags=re.MULTILINE)
    t = re.sub(r"\*\*([^*]+)\*\*", r"\1", t)
    t = re.sub(r"\*([^*]+)\*", r"\1", t)
    t = re.sub(r"`([^`]+)`", r"\1", t)
    t = re.sub(r"^[-*+]\s+", "", t, flags=re.MULTILINE)
    t = re.sub(r"[#>*_~]", "", t)
    t = re.sub(r"[ \t]+", " ", t)
    t = re.sub(r"\s+\n", "\n", t)
    t = re.sub(r"\n{2,}", "\n", t)
    return t.strip()
