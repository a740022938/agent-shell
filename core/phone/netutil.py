"""局域网地址与二维码辅助。

二维码走开源 `qrcode` 库（软导入）：没装就返回 None，界面回退显示文本地址，
不因为缺一个画图小库把整条链路卡住。
"""
from __future__ import annotations

import io
import socket


def lan_ip() -> str:
    """取本机非回环 IPv4。

    连一个外部地址只是为了让操作系统选出出口网卡，并不真的发包；
    拿不到就退回 127.0.0.1（本机自连仍可用）。
    """
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except OSError:
        return "127.0.0.1"


def qr_png_bytes(text: str) -> bytes | None:
    """把一段文本编成二维码 PNG；未装 qrcode 库时返回 None。"""
    try:
        import qrcode  # type: ignore
    except ImportError:
        return None
    qr = qrcode.QRCode(border=2, box_size=8)
    qr.add_data(text)
    qr.make(fit=True)
    img = qr.make_image(fill_color="black", back_color="white")
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()
