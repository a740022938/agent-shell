"""会话存取测试：落盘、列历史、重新载入、删除。用独立 data 目录。"""
import shutil
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core import config, store  # noqa: E402
from core.session import Session  # noqa: E402

checks = []


def check(name, ok, detail=""):
    checks.append(ok)
    print(("  OK  " if ok else "  FAIL") + f" {name}" + (f" — {detail}" if detail else ""))


def main():
    tmp = ROOT / "data" / "test-sessions"
    shutil.rmtree(tmp, ignore_errors=True)
    config.DATA_DIR = tmp                        # 隔离，不碰真实会话
    store._dir()

    a = Session()
    a.add_user("帮我看看 D:\\agent-work 里有什么文件，顺便统计行数")
    a.add_assistant("目录里有两个文件。")
    p = store.save(a)
    check("会话落盘", p.is_file(), str(p.name))
    check("标题取自首条提问", a.title.startswith("帮我看看"), a.title)

    b = Session()
    b.add_user("第二个会话")
    time.sleep(0.01)
    store.save(b)

    metas = store.list_meta()
    check("历史按最近更新排序", [m["id"] for m in metas] == [b.id, a.id],
          [m["title"] for m in metas])

    loaded = store.load(a.id)
    check("重新载入内容一致", loaded.messages == a.messages)
    check("重新载入保留标题", loaded.title == a.title)
    check("摘要取自最后一句答复", a.gist.startswith("目录里有两个文件"), a.gist)
    check("重新载入保留摘要", loaded.gist == a.gist, loaded.gist)
    check("列表项带摘要字段", "gist" in store.list_meta()[0], str(store.list_meta()[0]))
    check("只有提问没有答复时摘要是空", (b.gist or "") == "", b.gist)

    store.delete(a.id)
    check("删除后不在列表里", a.id not in [m["id"] for m in store.list_meta()])
    check("文件真的删了", not store.path_of(a.id).exists())

    empty = Session()
    check("空会话标题是占位", empty.make_title() == "新会话")
    check("空会话未存盘则不列表", not store.path_of(empty.id).exists())

    ok = all(checks)
    print(f"\n会话测试 {sum(checks)}/{len(checks)}:", "通过" if ok else "失败")
    shutil.rmtree(tmp, ignore_errors=True)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
