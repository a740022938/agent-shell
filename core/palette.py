"""调色板：纯数据，不依赖 Qt。

深色/浅色两套，键名必须完全一致——组件只认键，不认颜色值。
新增一个视觉元素，两套都要补齐，否则深色模式下会露出浅色底。
"""

LIGHT = {
    # 基础
    "bg": "#f7f8fa",
    "fg": "#1f2329",
    "panel": "#ffffff",
    "border": "#e3e6eb",
    "muted": "#8b93a3",
    # 按钮
    "accent": "#2b6fff",
    "accent_hover": "#1f5fe0",
    "accent_disabled": "#b9c6dd",
    "ghost_bg": "#eef1f6",
    "ghost_fg": "#4a5262",
    "ghost_hover": "#e2e7ef",
    # 输入
    "input_bg": "#ffffff",
    "input_border": "#dfe3e9",
    # 状态
    "ok": "#16a34a",
    "err": "#dc2626",
    "warn": "#b45309",
    # 实心红按钮的底色（停止这种"按错了会很糟"的按钮）。
    # 不用 err 直接当底色：err 是给 3px 的点、1px 的线用的饱和色，
    # 铺满 76×76 会晃眼；这里要的是"一眼看见但看着不刺"。
    "err_btn": "#d92d20",
    # 正文内的代码与分隔线
    "code_bg": "#eef1f6",
    "code_fg": "#b3355b",
    "pre_bg": "#f5f7fa",
    "pre_fg": "#1f2329",
    # 语法高亮（代码块里的着色，一套 One Light 血统）
    "hl_kw": "#a626a4",
    "hl_str": "#3a8a3a",
    "hl_com": "#9aa0a8",
    "hl_num": "#986801",
    "hl_fn": "#3b6fd4",
    "hl_builtin": "#b06a00",
    "hr": "#e3e6eb",
    # 工具卡片
    "card_bg": "#ffffff",
    "card_border": "#e8ebf0",
    "dot_idle": "#c2c8d2",
    "args": "#6b7280",
    "ok_bg": "#f6f8fb",
    "ok_fg": "#374151",
    "err_bg": "#fff5f5",
    "err_fg": "#b91c1c",
    "empty": "#a6adba",
}

DARK = {
    "bg": "#18191c",
    "fg": "#e6e8eb",
    "panel": "#202226",
    "border": "#2f3237",
    "muted": "#9aa3b2",
    "accent": "#4c8dff",
    "accent_hover": "#6ba1ff",
    "accent_disabled": "#3a4250",
    "ghost_bg": "#2a2d33",
    "ghost_fg": "#c3c8d2",
    "ghost_hover": "#34383f",
    "input_bg": "#202226",
    "input_border": "#33373d",
    "ok": "#3fbf6a",
    "err": "#ff6b6b",
    "warn": "#e0a04a",
    # 实心红按钮底色。比 light 那版压暗一档：深色界面上一块亮红太吵，
    # 但白字压在上面仍要看得清（对比度 ~5:1）。
    "err_btn": "#c0392b",
    "code_bg": "#2b2f36",
    "code_fg": "#ff9db5",
    "pre_bg": "#24272c",
    "pre_fg": "#dfe3e9",
    # 语法高亮（一套 One Dark 血统，底色偏冷别太艳）
    "hl_kw": "#c678dd",
    "hl_str": "#98c379",
    "hl_com": "#6b7280",
    "hl_num": "#d19a66",
    "hl_fn": "#61afef",
    "hl_builtin": "#e5c07b",
    "hr": "#2f3237",
    "card_bg": "#202226",
    "card_border": "#2f3237",
    "dot_idle": "#4a4f58",
    "args": "#9aa3b2",
    "ok_bg": "#1e2723",
    "ok_fg": "#cfe6d8",
    "err_bg": "#2c1f1f",
    "err_fg": "#ffb4b4",
    "empty": "#6b7280",
}


def get(scheme: str) -> dict:
    return DARK if scheme == "dark" else LIGHT
