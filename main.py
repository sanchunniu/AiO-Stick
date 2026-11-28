import tkinter as tk
from tkinter import ttk, messagebox
from tkinter import font as tkfont
import os
import ctypes
import string
import sys
import subprocess
import webbrowser
import shutil
import datetime
import re
import json
import base64
import time
try:
    import winreg
except Exception:  # 非 Windows 环境下没有 winreg
    winreg = None
from winotify import Notification, audio
from PIL import Image, ImageTk
from ctypes import wintypes, c_ulong
# 全局变量声明
_main_root = None
_is_dark_mode = False
# 设置 DPI 感知
ctypes.windll.shcore.SetProcessDpiAwareness(1)
# Windows API 定义
FSCTL_LOCK_VOLUME = 0x00090018
FSCTL_DISMOUNT_VOLUME = 0x00090020
IOCTL_STORAGE_EJECT_MEDIA = 0x2D4808
# 主题颜色常量
THEME_LIGHT_BG = "#F0F0F0"
THEME_LIGHT_FG = "#000000"
THEME_DARK_BG = "#1E1E1E"
THEME_DARK_FG = "#FFFFFF"
THEME_DARK_SELECT = "#2D2D2D"
THEME_DARK_ENTRY = "#1E1E1E"
def _color_to_rgb(color):
    """把 #RGB / #RRGGBB / RRGGBB / 颜色名 解析成 (r, g, b)，失败返回 None。"""
    try:
        value = str(color).strip()
        if value.startswith("#"):
            value = value[1:]
        hexdigits = "0123456789abcdefABCDEF"
        if len(value) == 3 and all(c in hexdigits for c in value):
            value = "".join([c * 2 for c in value])
        if len(value) == 6 and all(c in hexdigits for c in value):
            return int(value[0:2], 16), int(value[2:4], 16), int(value[4:6], 16)
        # 颜色名：交给 Tk 换算
        widget = _main_root if _main_root is not None else tk._default_root
        if widget is None:
            return None
        r16, g16, b16 = widget.winfo_rgb(str(color).strip())
        return r16 // 256, g16 // 256, b16 // 256
    except Exception:
        return None


def _luminance(color):
    """感知亮度 0~1；无法解析时返回 None。"""
    rgb = _color_to_rgb(color)
    if rgb is None:
        return None
    r, g, b = rgb
    return (0.299 * r + 0.587 * g + 0.114 * b) / 255.0


def get_contrast_color(hex_color):
    """
    根据背景色计算可读的文字颜色（黑或白）。

    支持 #RGB / #RRGGBB / RRGGBB，也支持 "black"、"white" 这类颜色名
    （旧实现只认十六进制，传颜色名会抛 ValueError，
     导致黑色按钮上的文字回退成黑色 -> 文字看不见）。
    """
    value = _luminance(hex_color)
    if value is None:
        return THEME_DARK_FG
    return THEME_DARK_FG if value < 0.5 else THEME_LIGHT_FG


def _is_low_contrast(fg_color, bg_color, threshold=0.35):
    """判断前景/背景亮度是否太接近（接近就看不清）。"""
    fg = _luminance(fg_color)
    bg = _luminance(bg_color)
    if fg is None or bg is None:
        return False
    return abs(fg - bg) < threshold

def set_window_titlebar_dark(hwnd, is_dark):
    """强制设置窗口标题栏为黑色（深色）或浅色（恢复默认）"""
    try:
        from ctypes import windll, c_int, byref, c_uint
        # 1. 启用/禁用 沉浸式深色模式（DWMWA_USE_IMMERSIVE_DARK_MODE = 20）
        value = c_int(1 if is_dark else 0)
        windll.dwmapi.DwmSetWindowAttribute(hwnd, 20, byref(value), c_int(4))
        # 2. 对于 Windows 11，使用 DWMWA_CAPTION_COLOR (35) 强制设置标题栏颜色
        if is_dark:
            color = c_uint(0x00000000)  # 黑色
            windll.dwmapi.DwmSetWindowAttribute(hwnd, 35, byref(color), c_int(4))
        else:
            # 恢复默认颜色（浅灰色）
            color = c_uint(0x00F0F0F0)
            windll.dwmapi.DwmSetWindowAttribute(hwnd, 35, byref(color), c_int(4))
    except Exception as e:
        print(f"设置标题栏失败: {e}")
        
def _hex_to_rgb(hex_color, fallback=(240, 240, 240)):
    """把 #RGB / #RRGGBB 解析成 (r, g, b)，失败返回 fallback。"""
    try:
        value = str(hex_color).strip().lstrip('#')
        if len(value) == 3:
            value = ''.join([c * 2 for c in value])
        if len(value) != 6:
            return fallback
        return (int(value[0:2], 16), int(value[2:4], 16), int(value[4:6], 16))
    except Exception:
        return fallback


def _rgb_to_hex(rgb):
    r, g, b = [max(0, min(255, int(round(v)))) for v in rgb]
    return "#{:02X}{:02X}{:02X}".format(r, g, b)


def _mix_color(hex_color, target_rgb, ratio):
    """把 hex_color 朝 target_rgb 混合 ratio（0~1），用于生成层次色。"""
    r, g, b = _hex_to_rgb(hex_color)
    return _rgb_to_hex((r + (target_rgb[0] - r) * ratio,
                        g + (target_rgb[1] - g) * ratio,
                        b + (target_rgb[2] - b) * ratio))


def _shift_color(hex_color, amount):
    """整体提亮（amount>0）或压暗（amount<0），保持色相。"""
    r, g, b = _hex_to_rgb(hex_color)
    return _rgb_to_hex((r + amount, g + amount, b + amount))


def get_theme_palette(bg_color=None):
    """
    根据当前颜色模式返回一套统一的配色。

    深色 / 浅色 / 自定义颜色全部走这里，保证输入框、下拉框、
    复选框等控件与窗口背景协调，不再出现「深色窗口里嵌纯白输入框」。
    """
    try:
        if bg_color is None:
            mode = read_setting_value("颜色模式")
            if mode == "2":
                custom = read_setting_value("自定义颜色")
                if custom and custom.startswith("#"):
                    bg_color = custom
                else:
                    bg_color = THEME_LIGHT_BG
            elif mode == "0":
                bg_color = THEME_DARK_BG
            else:
                bg_color = THEME_LIGHT_BG
        bg_color = str(bg_color).strip()
        if not re.match(r'^#([0-9a-fA-F]{3}|[0-9a-fA-F]{6})$', bg_color):
            bg_color = THEME_LIGHT_BG
    except Exception:
        bg_color = THEME_LIGHT_BG

    r, g, b = _hex_to_rgb(bg_color)
    luminance = (0.299 * r + 0.587 * g + 0.114 * b) / 255
    is_dark = luminance < 0.5

    if is_dark:
        palette = {
            "is_dark": True,
            "bg": bg_color,
            "fg": get_contrast_color(bg_color),
            "entry_bg": _shift_color(bg_color, 24),
            "entry_fg": "#FFFFFF",
            "select_bg": _shift_color(bg_color, 46),
            "select_fg": "#FFFFFF",
            "border": _shift_color(bg_color, 60),
            "indicator": _shift_color(bg_color, 30),
            "hover_bg": _shift_color(bg_color, 34),
            "disabled_bg": _shift_color(bg_color, 10),
            "disabled_fg": "#8A8A8A",
        }
    else:
        palette = {
            "is_dark": False,
            "bg": bg_color,
            "fg": get_contrast_color(bg_color),
            "entry_bg": _mix_color(bg_color, (255, 255, 255), 0.62),
            "entry_fg": "#000000",
            "select_bg": _mix_color(bg_color, (0, 0, 0), 0.20),
            "select_fg": "#000000",
            "border": _mix_color(bg_color, (0, 0, 0), 0.32),
            "indicator": _mix_color(bg_color, (255, 255, 255), 0.70),
            "hover_bg": _mix_color(bg_color, (0, 0, 0), 0.08),
            "disabled_bg": _mix_color(bg_color, (0, 0, 0), 0.06),
            "disabled_fg": "#9A9A9A",
        }
    return palette


def refresh_ttk_styles(bg_color=None, indicator_size=16):
    """
    统一配置全局 ttk 样式（下拉框 / 复选框 / 单选框 / 输入框 / 标签 / 标签框）。

    要点：
    1. ttk 用 style 而不是 bg 选项着色，所以必须配置全局样式；
    2. 强制 clam 主题——只有 clam 允许自定义 fieldbackground / indicatorcolor，
       系统默认主题（vista / winnative）会忽略这些设置，这就是「输入框还是纯白」
       和「下拉框样式改不动」的根因；
    3. 复选框 indicator 由默认的 ~11px 放大，并显式指定边框色，避免又小又糊。
    """
    palette = get_theme_palette(bg_color)
    try:
        style = ttk.Style()
    except Exception:
        return palette

    try:
        if style.theme_use() != 'clam':
            style.theme_use('clam')
    except Exception:
        pass

    border = palette["border"]
    try:
        # ---- 下拉框 ----
        style.configure("AiO.TCombobox",
                        fieldbackground=palette["entry_bg"],
                        background=palette["entry_bg"],
                        foreground=palette["entry_fg"],
                        arrowcolor=palette["fg"],
                        bordercolor=border,
                        lightcolor=palette["entry_bg"],
                        darkcolor=palette["entry_bg"],
                        selectbackground=palette["select_bg"],
                        selectforeground=palette["select_fg"],
                        padding=3,
                        arrowsize=16)
        style.map("AiO.TCombobox",
                  fieldbackground=[('readonly', palette["entry_bg"]),
                                   ('disabled', palette["disabled_bg"]),
                                   ('!disabled', palette["entry_bg"])],
                  background=[('readonly', palette["entry_bg"]),
                              ('active', palette["hover_bg"]),
                              ('disabled', palette["disabled_bg"]),
                              ('!disabled', palette["entry_bg"])],
                  foreground=[('readonly', palette["entry_fg"]),
                              ('disabled', palette["disabled_fg"]),
                              ('!disabled', palette["entry_fg"])],
                  arrowcolor=[('disabled', palette["disabled_fg"]),
                              ('!disabled', palette["fg"])],
                  selectbackground=[('readonly', palette["select_bg"])],
                  selectforeground=[('readonly', palette["select_fg"])],
                  bordercolor=[('focus', palette["select_bg"]),
                               ('!focus', border)])

        # 下拉列表（弹出部分）在 clam 里随 Combobox 样式生效，
        # 但显式配一次更保险，尤其中文选项的选中高亮。
        style.configure("AiO.TCombobox.Listbox",
                        background=palette["entry_bg"],
                        foreground=palette["entry_fg"],
                        selectbackground=palette["select_bg"],
                        selectforeground=palette["select_fg"],
                        borderwidth=0)
        style.map("AiO.TCombobox.Listbox",
                  background=[('selected', palette["select_bg"]),
                              ('active', palette["select_bg"])],
                  foreground=[('selected', palette["select_fg"]),
                              ('active', palette["select_fg"])])

        # 下拉框弹出的那一条列表其实是普通 tk.Listbox（不是 ttk 控件），
        # 只能通过选项数据库上色——深色模式点开下拉框仍是白底黑字就是这个原因。
        try:
            opt_root = style.master
            opt_root.option_add("*TCombobox*Listbox.background",
                                palette["entry_bg"])
            opt_root.option_add("*TCombobox*Listbox.foreground",
                                palette["entry_fg"])
            opt_root.option_add("*TCombobox*Listbox.selectBackground",
                                palette["select_bg"])
            opt_root.option_add("*TCombobox*Listbox.selectForeground",
                                palette["select_fg"])
            opt_root.option_add("*TCombobox*Listbox.borderWidth", 1)
            opt_root.option_add("*TCombobox*Listbox.highlightThickness", 0)
        except Exception:
            pass

        # ---- 复选框 / 单选框 ----
        style.configure("AiO.TCheckbutton",
                        background=palette["bg"],
                        foreground=palette["fg"],
                        focuscolor=palette["bg"],
                        indicatorcolor=palette["indicator"],
                        indicatorrelief="flat",
                        indicatormargin=3,
                        bordercolor=border,
                        lightcolor=palette["indicator"],
                        darkcolor=palette["indicator"],
                        padding=3)
        style.map("AiO.TCheckbutton",
                  background=[('active', palette["bg"]),
                              ('disabled', palette["bg"])],
                  foreground=[('disabled', palette["disabled_fg"]),
                              ('!disabled', palette["fg"])],
                  indicatorcolor=[('selected', palette["select_bg"]),
                                  ('disabled', palette["disabled_bg"]),
                                  ('!selected', palette["indicator"])],
                  bordercolor=[('focus', palette["select_bg"]),
                               ('!focus', border)])

        style.configure("AiO.TRadiobutton",
                        background=palette["bg"],
                        foreground=palette["fg"],
                        focuscolor=palette["bg"],
                        indicatorcolor=palette["indicator"],
                        indicatorrelief="flat",
                        bordercolor=border,
                        lightcolor=palette["indicator"],
                        darkcolor=palette["indicator"],
                        padding=3)
        style.map("AiO.TRadiobutton",
                  background=[('active', palette["bg"]),
                              ('disabled', palette["bg"])],
                  foreground=[('disabled', palette["disabled_fg"]),
                              ('!disabled', palette["fg"])],
                  indicatorcolor=[('selected', palette["select_bg"]),
                                  ('disabled', palette["disabled_bg"]),
                                  ('!selected', palette["indicator"])])

        # ---- 输入框 / 数值框 ----
        style.configure("AiO.TEntry",
                        fieldbackground=palette["entry_bg"],
                        foreground=palette["entry_fg"],
                        bordercolor=border,
                        lightcolor=border,
                        darkcolor=border,
                        insertcolor=palette["entry_fg"],
                        padding=3)
        style.map("AiO.TEntry",
                  fieldbackground=[('disabled', palette["disabled_bg"]),
                                   ('!disabled', palette["entry_bg"])],
                  foreground=[('disabled', palette["disabled_fg"]),
                              ('!disabled', palette["entry_fg"])],
                  bordercolor=[('focus', palette["select_bg"]),
                               ('!focus', border)])

        style.configure("AiO.TSpinbox",
                        fieldbackground=palette["entry_bg"],
                        background=palette["entry_bg"],
                        foreground=palette["entry_fg"],
                        arrowcolor=palette["fg"],
                        bordercolor=border,
                        lightcolor=border,
                        darkcolor=border,
                        insertcolor=palette["entry_fg"],
                        padding=2)
        style.map("AiO.TSpinbox",
                  fieldbackground=[('disabled', palette["disabled_bg"]),
                                   ('!disabled', palette["entry_bg"])],
                  foreground=[('disabled', palette["disabled_fg"]),
                              ('!disabled', palette["entry_fg"])],
                  arrowcolor=[('disabled', palette["disabled_fg"]),
                              ('!disabled', palette["fg"])])

        # ---- 标签 / 标签框 / 普通按钮 ----
        style.configure("AiO.TLabel",
                        background=palette["bg"], foreground=palette["fg"])
        style.configure("AiO.TLabelframe",
                        background=palette["bg"], foreground=palette["fg"],
                        bordercolor=border, lightcolor=border, darkcolor=border)
        style.configure("AiO.TLabelframe.Label",
                        background=palette["bg"], foreground=palette["fg"])
        style.configure("AiO.TButton",
                        background=palette["entry_bg"], foreground=palette["fg"],
                        bordercolor=border, lightcolor=palette["entry_bg"],
                        darkcolor=palette["entry_bg"], padding=(8, 4))
        style.map("AiO.TButton",
                  background=[('active', palette["hover_bg"]),
                              ('disabled', palette["disabled_bg"])],
                  foreground=[('disabled', palette["disabled_fg"]),
                              ('!disabled', palette["fg"])])
        style.configure("AiO.TFrame", background=palette["bg"])

        # ---- 滚动条 / 分割线 ----
        style.configure("AiO.Vertical.TScrollbar",
                        background=palette["entry_bg"],
                        troughcolor=palette["bg"],
                        bordercolor=border,
                        arrowcolor=palette["fg"],
                        lightcolor=palette["entry_bg"],
                        darkcolor=palette["entry_bg"])
        style.map("AiO.Vertical.TScrollbar",
                  background=[('active', palette["hover_bg"])])
        style.configure("AiO.Horizontal.TScrollbar",
                        background=palette["entry_bg"],
                        troughcolor=palette["bg"],
                        bordercolor=border,
                        arrowcolor=palette["fg"],
                        lightcolor=palette["entry_bg"],
                        darkcolor=palette["entry_bg"])
        style.map("AiO.Horizontal.TScrollbar",
                  background=[('active', palette["hover_bg"])])
        style.configure("AiO.TSeparator", background=border)

        # ---- 标签页（设置窗口用）----
        style.configure("AiO.TNotebook",
                        background=palette["bg"],
                        bordercolor=border,
                        lightcolor=border,
                        darkcolor=border,
                        tabmargins=(4, 6, 4, 0))
        style.configure("AiO.TNotebook.Tab",
                        font=("楷体", ui_font(11)),
                        background=palette["entry_bg"],
                        foreground=palette["fg"],
                        padding=(16, 8),
                        bordercolor=border,
                        lightcolor=palette["entry_bg"],
                        darkcolor=palette["entry_bg"])
        style.map("AiO.TNotebook.Tab",
                  background=[('selected', palette["bg"]),
                              ('active', palette["hover_bg"])],
                  foreground=[('selected', palette["fg"]),
                              ('!selected', palette["fg"])])

        # ---- 进度条（容量条备用）----
        style.configure("AiO.Horizontal.TProgressbar",
                        background=palette["select_bg"],
                        troughcolor=palette["entry_bg"],
                        bordercolor=border,
                        lightcolor=palette["select_bg"],
                        darkcolor=palette["select_bg"])
    except Exception as e:
        print(f"配置 ttk 样式失败：{e}")

    _apply_ttk_indicator_size(style, indicator_size)
    return palette


def _apply_ttk_indicator_size(style, size):
    """把复选框 / 单选框的指示器放大——clam 主题下通过元素选项生效。"""
    try:
        for element, option in (("Checkbutton.indicator", "indicatorsize"),
                                ("Radiobutton.indicator", "indicatorsize")):
            try:
                style.element_create(element + ".AiO", "image",
                                     "checkimage", "checkimage",
                                     border=2, sticky="")
            except Exception:
                pass
        # clam 支持 indicatorsize 选项（Tk 8.6.10+ 起）
        for style_name in ("AiO.TCheckbutton", "AiO.TRadiobutton"):
            try:
                style.configure(style_name, indicatorsize=size)
            except Exception:
                pass
    except Exception:
        pass


def style_ttk_widgets(widget, bg_color=None, indicator_size=16):
    """给一棵控件树里的 ttk 控件挂上 AiO 样式（tk 控件不受影响）。"""
    palette = get_theme_palette(bg_color)
    # 顺序很重要：ttk.Combobox / ttk.Spinbox 都是 ttk.Entry 的子类，
    # 先匹配通用类型会把下拉框的箭头换成普通输入框样式（箭头消失）。
    # 所以这里"由具体到通用"逐项判断，命中第一个就停。
    for target, style_name in (
            (ttk.Combobox, "AiO.TCombobox"),
            (ttk.Spinbox, "AiO.TSpinbox"),
            (ttk.Checkbutton, "AiO.TCheckbutton"),
            (ttk.Radiobutton, "AiO.TRadiobutton"),
            (ttk.Entry, "AiO.TEntry"),
            (ttk.Label, "AiO.TLabel"),
            (ttk.LabelFrame, "AiO.TLabelframe"),
            (ttk.Button, "AiO.TButton"),
            (ttk.Frame, "AiO.TFrame"),
            (ttk.Notebook, "AiO.TNotebook"),
            (ttk.Separator, "AiO.TSeparator"),
            (ttk.Progressbar, "AiO.Horizontal.TProgressbar"),
    ):
        try:
            if isinstance(widget, target):
                widget.configure(style=style_name)
                break
        except Exception:
            continue
    try:
        if isinstance(widget, ttk.Scrollbar):
            widget.configure(
                style="AiO.Vertical.TScrollbar"
                if str(widget.cget("orient")) == "vertical"
                else "AiO.Horizontal.TScrollbar")
    except Exception:
        pass


def bind_touch_keyboard(widget):
    """
    手指点到输入框时让系统触摸键盘弹出来。

    Tk 的输入框是自绘的，系统的 UIA 看不到「这里是个文本框」，所以不会自动弹；
    这里改用系统自己的触摸键盘接口（ITipInvocation::Toggle，和任务栏那个键盘
    按钮同一套），因此弹出来的是系统键盘，不是程序另起的 osk.exe。
    """
    if getattr(widget, "_touch_kb_bound", False):
        return
    widget._touch_kb_bound = True

    def on_press(event=None):
        try:
            widget._touch_kb_touch = bool(is_touch_input())
        except Exception:
            widget._touch_kb_touch = False
        if widget._touch_kb_touch:
            # 记个时间：紧接着的 <FocusIn> 就不用再请求一次了
            widget._touch_kb_at = time.monotonic()
            widget.after(80, show_touch_keyboard)

    def on_focus(event=None):
        # 只有在「手指点进来」时才补一次，纯程序设置焦点（比如对话框自动聚焦）
        # 不会弹键盘；同一根手指引起的按下已经请求过就不再重复
        if not getattr(widget, "_touch_kb_touch", False):
            return
        if time.monotonic() - getattr(widget, "_touch_kb_at", 0.0) < 0.6:
            return
        widget.after(80, show_touch_keyboard)

    for sequence, handler in (("<ButtonPress-1>", on_press),
                              ("<FocusIn>", on_focus)):
        try:
            widget.bind(sequence, handler, add="+")
        except Exception:
            pass


def apply_scrollbar_theme(widget, dark=None):
    """
    让系统原生的 tk.Scrollbar 跟着深浅色主题走。

    Windows 上滚动条的槽是系统画的，改 bg / troughcolor 没用；但给它套上
    "DarkMode_Explorer" 视觉样式后，系统就会用深色那套画（槽变深、滑块变浅）。
    浅色模式再套回 "Explorer"。
    """
    try:
        if dark is None:
            dark = bool(_is_dark_mode)
        tries = ("DarkMode_Explorer", "Explorer") if dark else ("Explorer",)
        hwnd = wintypes.HWND(widget.winfo_id())
        uxtheme = ctypes.WinDLL("uxtheme", use_last_error=True)
        uxtheme.SetWindowTheme.argtypes = [wintypes.HWND, wintypes.LPCWSTR,
                                           wintypes.LPCWSTR]
        uxtheme.SetWindowTheme.restype = ctypes.c_long
        for name in tries:
            if uxtheme.SetWindowTheme(hwnd, name, None) == 0:
                widget._scrollbar_theme = name
                break
        ctypes.windll.user32.InvalidateRect(hwnd, None, True)
    except Exception:
        pass


def apply_theme_to_widget(widget, bg_color, fg_color):
    """递归设置 widget 及其子控件的主题。"""
    palette = get_theme_palette(bg_color)
    bg = palette["bg"]
    widget_fg = palette["fg"]

    try:
        if isinstance(widget, (tk.Label, tk.Frame, tk.LabelFrame, tk.Canvas)):
            widget.config(bg=bg)
            if isinstance(widget, tk.Label):
                # 提示类文字自带颜色（蓝色提示、红色错误），不要覆盖
                current_fg = str(widget.cget("fg")).lower()
                if current_fg not in ("blue", "#0000ff", "red", "#ff0000"):
                    widget.config(fg=widget_fg)
        elif isinstance(widget, tk.Button):
            if getattr(widget, '_fixed_bg', False):
                # 保留工具箱/设置窗口的黑色按钮；文字与底色太接近才换成对比色
                try:
                    btn_bg = widget.cget('bg')
                    btn_fg = widget.cget('fg')
                    if _is_low_contrast(btn_fg, btn_bg):
                        btn_fg = get_contrast_color(btn_bg)
                    # 三个状态都写死，避免鼠标悬停时变成浅底黑字
                    widget.config(bg=btn_bg, fg=btn_fg,
                                  activebackground=btn_bg,
                                  activeforeground=btn_fg,
                                  highlightbackground=btn_bg,
                                  highlightcolor=btn_fg)
                except Exception:
                    widget.config(fg=widget_fg, activeforeground=widget_fg)
            else:
                # 普通按钮：底色与窗口一致（就等于 Tk 默认的 SystemButtonFace），
                # 靠默认的立体边框体现层次，跟原版观感保持一致
                widget.config(bg=bg, fg=widget_fg,
                              activebackground=palette["hover_bg"],
                              activeforeground=widget_fg,
                              highlightbackground=bg,
                              highlightcolor=palette["select_bg"])
        elif isinstance(widget, (tk.Checkbutton, tk.Radiobutton)):
            widget.config(bg=bg, fg=widget_fg, selectcolor=palette["indicator"],
                          activebackground=bg, activeforeground=widget_fg,
                          highlightbackground=bg)
        elif isinstance(widget, (tk.Entry, tk.Spinbox, tk.Text)):
            widget.config(bg=palette["entry_bg"], fg=palette["entry_fg"],
                          insertbackground=palette["entry_fg"],
                          highlightbackground=palette["border"],
                          highlightcolor=palette["select_bg"])
        elif isinstance(widget, tk.Scale):
            widget.config(bg=bg, fg=widget_fg, troughcolor=palette["entry_bg"],
                          highlightbackground=bg, activebackground=bg)
            try:
                widget.config(activebackground=bg)
            except Exception:
                pass
        elif isinstance(widget, tk.Listbox):
            widget.config(bg=palette["entry_bg"], fg=palette["entry_fg"],
                          selectbackground=palette["select_bg"],
                          selectforeground=palette["select_fg"])
        elif isinstance(widget, tk.Scrollbar):
            # 滚动条的外观交给系统：深色时套 DarkMode_Explorer 视觉样式，
            # 系统会自己用深色画槽和滑块；浅色保持系统默认外观
            apply_scrollbar_theme(widget, palette.get("is_dark"))
    except Exception:
        pass

    # 任何输入框（含密码框、对话框里的输入框）都挂上触屏弹键盘。
    # 注意 ttk.Combobox 是 ttk.Entry 的子类，但它是「选项控件」不是打字的地方，
    # 手指点它只是展开下拉列表，不该弹键盘，所以要先排除掉。
    is_text_input = isinstance(
        widget, (tk.Entry, tk.Spinbox, tk.Text, ttk.Entry))
    if isinstance(widget, ttk.Combobox):
        is_text_input = False
    if is_text_input:
        bind_touch_keyboard(widget)

    # ttk 控件统一交给全局样式
    style_ttk_widgets(widget, bg_color)

    for child in widget.winfo_children():
        apply_theme_to_widget(child, bg_color, fg_color)

def apply_theme_to_window(window, is_dark=None):
    """
    应用主题到指定窗口。
    如果 is_dark 为 None，则从设置读取颜色模式。
    如果颜色模式为自定义（2），则使用自定义颜色。
    """
    global _is_dark_mode
    # 读取颜色模式
    mode = read_setting_value("颜色模式")
    if mode == "2":
        custom_color = read_setting_value("自定义颜色")
        if custom_color and custom_color.startswith("#"):
            bg_color = custom_color
            fg_color = get_contrast_color(bg_color)
        else:
            bg_color = THEME_LIGHT_BG
            fg_color = THEME_LIGHT_FG
        is_dark = False
        _is_dark_mode = False
    else:
        is_dark = (mode == "0")
        _is_dark_mode = is_dark
        bg_color = THEME_DARK_BG if is_dark else THEME_LIGHT_BG
        fg_color = THEME_DARK_FG if is_dark else THEME_LIGHT_FG
    
    # 先把全局 ttk 样式（AiO.*）真正配置出来。
    # 只给控件挂上样式名是不够的：样式本身没定义时会退化成 clam 默认外观
    # （下拉框因此看不到 ▼ 箭头），而以前只有打开「软件设置」才调用
    # refresh_ttk_styles()，所以启动后的主窗口一直是不带箭头的 clam 样子。
    try:
        refresh_ttk_styles(bg_color)
    except Exception:
        pass
    window.configure(bg=bg_color)
    apply_theme_to_widget(window, bg_color, fg_color)
    if isinstance(window, tk.Toplevel):
        try:
            window.update()
            hwnd = window.winfo_id()
            if mode == "2":
                hex_color = bg_color.lstrip('#')
                if len(hex_color) == 3:
                    hex_color = ''.join([c*2 for c in hex_color])
                r = int(hex_color[0:2], 16)
                g = int(hex_color[2:4], 16)
                b = int(hex_color[4:6], 16)
                luminance = (0.299 * r + 0.587 * g + 0.114 * b) / 255
                set_window_titlebar_dark(hwnd, luminance < 0.5)
            else:
                set_window_titlebar_dark(hwnd, is_dark)
        except:
            pass
        def on_map(e):
            try:
                hwnd = window.winfo_id()
                if mode == "2":
                    hex_color = bg_color.lstrip('#')
                    if len(hex_color) == 3:
                        hex_color = ''.join([c*2 for c in hex_color])
                    r = int(hex_color[0:2], 16)
                    g = int(hex_color[2:4], 16)
                    b = int(hex_color[4:6], 16)
                    luminance = (0.299 * r + 0.587 * g + 0.114 * b) / 255
                    set_window_titlebar_dark(hwnd, luminance < 0.5)
                else:
                    set_window_titlebar_dark(hwnd, is_dark)
            except:
                pass
        window.bind('<Map>', on_map, add=True)
    # 强制更新窗口及其所有子控件的布局和样式
    window.update_idletasks()

def refresh_theme():
    global _main_root, _is_dark_mode
    if _main_root is None or not _main_root.winfo_exists():
        return
    # 刷新所有顶层窗口
    for win in _main_root.winfo_children():
        if isinstance(win, tk.Toplevel):
            apply_theme_to_window(win)
            win.update_idletasks()
    apply_theme_to_window(_main_root)
    _main_root.update_idletasks()
    # 重绘容量进度条
    if hasattr(_main_root, 'update_capacity_display'):
        _main_root.update_capacity_display(animated=False, force=True)
        
class STORAGE_DEVICE_NUMBER(ctypes.Structure):
    _fields_ = [
        ("DeviceType", ctypes.c_ulong),
        ("DeviceNumber", ctypes.c_ulong),
        ("PartitionNumber", ctypes.c_ulong),
    ]

def set_working_directory():
    if getattr(sys, 'frozen', False):
        app_path = os.path.dirname(sys.executable)
    else:
        app_path = os.path.dirname(os.path.abspath(__file__))
    os.chdir(app_path)
    return app_path

DEFAULT_SETTINGS_TEXT = """#软件设置：
启动时检测是否已设置开机自启并弹窗（推荐）：【1】
启动时检测程序所在文件夹并弹窗提示（推荐）：【1】
窗口位置：【6】
位置偏移：【0,0】
颜色模式：【1】
自定义颜色：【#caffff】
是否自动调整不透明度（推荐）：【1】
设置的不透明度：【80%】
正常的不透明度：【95%】
工具箱打开工具后自动关闭工具箱（推荐）：【1】
退出密码：【MjU4MA==】
密码保护总开关：【1】
密码保护-打开软件设置：【1】
密码保护-退出程序：【1】
密码保护-取消开机自启动：【1】
密码保护-修改定时电源计划：【1】
密码保护-修改工具箱：【1】
工具位置：
Edge浏览器：【】
PowerPoint：【】
WPS Office：【】
酷狗音乐：【】
火绒安全软件：【】
geek：【】
希沃白板 5：【】
希沃轻白板：【】
班级优化大师：【】
希沃管家：【】
希沃课堂助手：【】
希沃视频展台：【】
轻录播：【】

#备注：
1.建议到软件设置中使用图形化界面调整设置，请不要直接在此文档中修改，可能引起一些错误。
2.对于开关类设置，“1”是开，“0”是关。
3.电源操作（一键关机 / 强制关机 / 重新启动 / 睡眠 / 休眠 / 锁定）都是直接调用系统命令，在后台静默执行，不会弹出命令行窗口，也不需要 VBS 脚本。
4.窗口位置说明：“1”为左上角，“2”为中上，“3”为右上角，“4”为左下角，“5”为中下，“6”为右下角，“7”为预留管家助手位置（若教室电脑安装了希沃管家，桌面右下角有管家助手，则可以选此项，相当于在右侧预留两个本软件窗口的位置：本软件显示在左边那一格，管家助手放在右边那一格）
5.位置偏移，即以当前设置的窗口位置为原点建立平面直角坐标系，偏移需要的像素。
6.颜色模式：“0”为深色模式（暗黑主题），“1”为浅色模式（明亮主题），“2”为自定义颜色。
7.自定义颜色需要颜色模式选择自定义颜色才能启用。
8.自动调整不透明度：不操作时可以自动调整主窗口的不透明度。
   设置的不透明度：无操作时设置成的不透明度
   正常的不透明度：操作软件时的不透明度。
   注意：不透明度越小窗口越透明，越大越透明。
9.定时关机：每行一个计划，格式为「定时关机N：【HH:MM】」，24 小时制。默认没有任何计划（不写这些行就不会定时关机），可以在软件设置里随意添加或删除，个数不限。到点后会弹出提示框，30 秒内可以取消关机。
10.退出密码已经加密处理，请不要随意修改，避免影响班级秩序。
11.工具位置：工具箱中工具的位置，需要在软件设置中点击“一键获取软件位置”才能打开工具箱中对应的软件。
12.密码保护：总开关为“0”时不校验密码；为“1”时，下面各「密码保护-…」项设为“1”的操作会先要求输入退出密码（本次运行验证过一次后不再重复要求）。
"""
RECOMMENDED_APP_FOLDER = r"D:\一体机U盘小助手"
REQUIRED_ICON_FILES = [
    "u.ico",
    "i.ico",
    "password.ico",
    "tool.ico",
    "favicon.ico",
    "right.ico",
    "wrong.ico",
    "settings.ico"
]

REQUIRED_COPY_FILES = [
    "settings.json",
    "u.ico",
    "i.ico",
    "password.ico",
    "tool.ico",
    "favicon.ico",
    "right.ico",
    "wrong.ico",
]
OPTIONAL_COPY_FILES = [
    "许可协议.txt",
    "toolbox.json",
]

def show_startup_messagebox(title, message, kind="info"):
    """
    在主窗口出现前显示普通提示框。
    kind: info / warning / error
    """
    temp_root = tk.Tk()
    temp_root.withdraw()
    temp_root.attributes("-topmost", True)

    if kind == "warning":
        messagebox.showwarning(title, message, parent=temp_root)
    elif kind == "error":
        messagebox.showerror(title, message, parent=temp_root)
    else:
        messagebox.showinfo(title, message, parent=temp_root)

    temp_root.destroy()


def normalize_line_for_check(line):
    """
    检查格式时，把【】里面的内容替换成占位符。
    这样【】里面可以变，外面的文字必须不变。

    下面这一整套「模板文本 + 【】」的解析代码，现在只服务于一件事：
    把老用户手里的 设置.txt 一次性翻译成 设置.json。平时运行不再读写 txt。
    """
    result = ""
    in_bracket = False

    for char in line:
        if char == "【":
            in_bracket = True
            result += "【*】"
        elif char == "】":
            in_bracket = False
        else:
            if not in_bracket:
                result += char

    return result


def get_software_settings_part(text):
    """
    提取 #软件设置： 到 #备注： 之前的内容。
    """
    start_mark = "#软件设置："
    end_mark = "#备注："

    start_index = text.find(start_mark)
    end_index = text.find(end_mark)

    if start_index == -1 or end_index == -1 or end_index <= start_index:
        return None

    return text[start_index:end_index].strip()


def split_settings_entries(text):
    """把设置文本拆成 {设置项名: 值}，忽略注释行和重复项（后者覆盖前者）。"""
    entries = {}
    if not text:
        return entries
    for line in text.splitlines():
        if "：" not in line or "【" not in line:
            continue
        name, _, rest = line.partition("：")
        left = rest.find("【")
        right = rest.find("】", left + 1)
        if left == -1 or right == -1:
            continue
        name = name.strip()
        if not name or name.startswith("#"):
            continue
        entries[name] = rest[left + 1:right]
    return entries


# ---- 旧格式里「定时关机」可以重复出现 0 次或多次，这一段只用于迁移 ----
_SETTINGS_SLOT_LINE_FMT = "定时关机{index}：【{value}】"
_SETTINGS_SLOT_RE = re.compile(r"^定时关机(\d+)：")

# 模板里「定时关机」这一段的位置：以“工具箱打开工具后自动关闭工具箱”为界，
# 前面的行属于 head，后面的行属于 tail，中间允许插入任意条计划。
_SOFTWARE_PART_LINES = (get_software_settings_part(DEFAULT_SETTINGS_TEXT) or "").splitlines()
_TAIL_FIRST_PREFIX = "工具箱打开工具后自动关闭工具箱（推荐）："
_TAIL_START = None
for _i, _line in enumerate(_SOFTWARE_PART_LINES):
    if _line.startswith(_TAIL_FIRST_PREFIX):
        _TAIL_START = _i
        break
if _TAIL_START is None:          # 兜底：找不到分界时整段都算 head
    _SETTINGS_HEAD_LINES = _SOFTWARE_PART_LINES
    _SETTINGS_TAIL_LINES = []
else:
    _SETTINGS_HEAD_LINES = _SOFTWARE_PART_LINES[:_TAIL_START]
    _SETTINGS_TAIL_LINES = _SOFTWARE_PART_LINES[_TAIL_START:]

_remark_index = DEFAULT_SETTINGS_TEXT.find("#备注：")
SETTINGS_REMARK_TEXT = DEFAULT_SETTINGS_TEXT[_remark_index:] if _remark_index != -1 else ""


def migrate_settings_text(text):
    """
    把旧版设置文本整理成"当前模板"的样子（只在把 设置.txt 迁移成 JSON 时用）：
      1. 旧设置项名 -> 新设置项名（例如 中午定时关机 -> 定时关机计划）；
      2. 旧的「开关,时,分」槽位 -> 新的「HH:MM」计划（开关为 0 的槽位不生成计划）；
      3. 缺失的新设置项补默认值，按模板顺序重建，多余或损坏的行丢弃；
      4. 备注部分统一成当前模板。
    返回迁移后的完整文本；无法解析时返回 None。
    """
    if not text:
        return None
    current = get_software_settings_part(text)
    if current is None:
        return None

    old_values = split_settings_entries(current)

    # ---- 收集定时关机计划（保持原来的先后顺序） ----
    ordered_names = []
    for legacy_name in ("中午定时关机", "傍晚定时关机", "晚上定时关机"):
        if legacy_name in old_values:
            ordered_names.append(legacy_name)
    for i in range(1, 101):
        slot_name = "定时关机时间%d" % i
        if slot_name in old_values:
            ordered_names.append(slot_name)
    for name in list(old_values.keys()):
        if re.match(r"^定时关机\d+$", name) and name not in ordered_names:
            ordered_names.append(name)

    plans = []
    for name in ordered_names:
        raw = str(old_values.get(name, ""))
        if re.match(r"^\s*-?\d+\s*,", raw):
            # 旧格式「开关,小时,分钟」：开关为 0 表示不使用，不迁移成计划
            parts = [p.strip() for p in raw.replace("，", ",").split(",")]
            if len(parts) != 3 or parts[0] != "1":
                continue
            parsed = parse_clock_text("%s:%s" % (parts[1], parts[2]))
        else:
            parsed = parse_clock_text(raw)
        if parsed:
            plans.append(format_clock(*parsed))

    # ---- 按模板顺序重建 ----
    def render(template_line):
        stripped = template_line.strip()
        if "：" not in stripped or "【" not in stripped:
            return template_line
        name = stripped.partition("：")[0].strip()
        if name in old_values:
            left = template_line.find("【")
            right = template_line.find("】", left + 1)
            return (template_line[:left + 1] + str(old_values[name])
                    + template_line[right:])
        return template_line

    rebuilt = ["#软件设置："]
    for template_line in _SETTINGS_HEAD_LINES[1:]:
        rebuilt.append(render(template_line))
    for index, value in enumerate(plans, start=1):
        rebuilt.append(_SETTINGS_SLOT_LINE_FMT.format(index=index, value=value))
    for template_line in _SETTINGS_TAIL_LINES:
        rebuilt.append(render(template_line))

    return "\n".join(rebuilt) + "\n" + SETTINGS_REMARK_TEXT


# ==================== 设置文件（JSON） ====================
# 从这里开始，设置保存为 设置.json。上面的模板解析代码只用于一次性迁移。
SETTINGS_FILE_NAME = "settings.json"
# 上一版用过中文名，启动时优先把它迁移成英文名
SETTINGS_FILE_PREVIOUS_NAME = "设置.json"
SETTINGS_FILE_LEGACY_NAME = "设置.txt"

SETTINGS_JSON_README = [
    "一体机U盘小助手的设置文件（settings.json，JSON 格式）。",
    "一般不用手改，请在「软件设置」里调整；直接手改可能引起错误。",
    "开关类设置：\"1\" 是开，\"0\" 是关。",
    "窗口位置：1 左上 / 2 中上 / 3 右上 / 4 左下 / 5 中下 / 6 右下 / 7 预留管家助手位置。",
    "颜色模式：\"0\" 深色 / \"1\" 浅色 / \"2\" 自定义颜色；选自定义颜色时用「自定义颜色」那一项。",
    "电源计划：每条包含 时间（24 小时制 \"HH:MM\"）、类型、星期；"
    "类型可选 shutdown 关机 / force_shutdown 强制关机 / restart 重新启动 / "
    "sleep 睡眠 / hibernate 休眠 / lock 锁定；星期里 0 是星期日、6 是星期六。",
    "退出密码已经加密，请不要随意修改，避免影响班级秩序。",
    "密码保护总开关与「密码保护-…」各项：\"1\" 表示需要输入退出密码，\"0\" 表示不需要。",
]


def default_setting_values():
    """从 DEFAULT_SETTINGS_TEXT 里解析出 {设置项: 默认值}，保持模板顺序。"""
    values = {}
    part = get_software_settings_part(DEFAULT_SETTINGS_TEXT) or ""
    for line in part.splitlines():
        if "：" not in line or "【" not in line:
            continue
        name, _, rest = line.partition("：")
        left = rest.find("【")
        right = rest.find("】", left + 1)
        if left == -1 or right == -1:
            continue
        name = name.strip()
        if not name or name.startswith("#"):
            continue
        values[name] = rest[left + 1:right]
    return values


DEFAULT_SETTING_VALUES = default_setting_values()

# 已经不用的设置项（读旧配置时直接丢掉，不再显示、不再生效）
RETIRED_SETTING_NAMES = (
    "禁止软件多开（推荐）",
    "电源选项操作方式",
    "电源选项文件",
    "密码保护-修改定时关机计划",
)


def default_settings_data(plans=None):
    """一份全新的设置数据（JSON 结构）。"""
    return {
        "_说明": list(SETTINGS_JSON_README),
        "设置": dict(DEFAULT_SETTING_VALUES),
        POWER_PLAN_KEY: [power_plan_from_any(item)
                        for item in (plans or [])],
    }


def get_settings_path():
    return os.path.join(os.getcwd(), SETTINGS_FILE_NAME)


def get_settings_previous_path():
    return os.path.join(os.getcwd(), SETTINGS_FILE_PREVIOUS_NAME)


def get_settings_legacy_path():
    return os.path.join(os.getcwd(), SETTINGS_FILE_LEGACY_NAME)


def _read_text_file(path):
    """读文本文件，失败返回空字符串。"""
    try:
        with open(path, "r", encoding="utf-8") as f:
            return f.read()
    except Exception as e:
        print(f"读取 {os.path.basename(path)} 失败：{e}")
        return ""


def _rename_to_bak(path):
    """把旧文件改名为 xxx.bak 保留下来（不删除用户数据）。"""
    try:
        os.replace(path, path + ".bak")
        return True
    except Exception as e:
        print(f"备份旧文件失败：{e}")
        return False


def _backup_broken_config(path):
    """把损坏的配置文件改名成 xxx.bad，方便排查。"""
    try:
        os.replace(path, path + ".bad")
        return True
    except Exception as e:
        print(f"备份损坏的配置文件失败：{e}")
        return False


def _atomic_write_text(path, text):
    """先写 .tmp 再替换，避免写到一半出错把原文件截断。"""
    tmp_path = path + ".tmp"
    with open(tmp_path, "w", encoding="utf-8", newline="\r\n") as f:
        f.write(text)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp_path, path)


def settings_data_to_text(data):
    return json.dumps(data, ensure_ascii=False, indent=2) + "\n"


def write_settings_data(data):
    """把设置数据写回 设置.json。"""
    try:
        _atomic_write_text(get_settings_path(), settings_data_to_text(data))
        return True
    except Exception as e:
        print(f"写入设置文件失败：{e}")
        return False


def _read_settings_json_raw():
    """读取 设置.json 的原始 JSON；文件不存在或解析失败时返回 None。"""
    path = get_settings_path()
    if not os.path.exists(path):
        return None
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception as e:
        print(f"读取设置文件失败：{e}")
        return None


def _settings_value_to_text(value, default=""):
    """把 JSON 里的值统一成字符串（写回时也只存字符串，和历史行为一致）。"""
    if value is None:
        return default
    if isinstance(value, bool):
        return "1" if value else "0"
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value)


# ---- 定时电源计划：每条计划 = 时间 + 电源类型 + 星期范围 ----
# JSON 里长这样：[{"时间": "17:45", "类型": "force_shutdown", "星期": [0, 1, 2]}]
POWER_PLAN_KEY = "电源计划"
POWER_PLAN_KEY_LEGACY = "定时关机计划"
# (内部类型, 显示名)；内部类型与 POWER_COMMANDS 的键一致
POWER_PLAN_KINDS = (
    ("shutdown", "关机"),
    ("force_shutdown", "强制关机"),
    ("restart", "重新启动"),
    ("sleep", "睡眠"),
    ("hibernate", "休眠"),
    ("lock", "锁定"),
)
POWER_PLAN_KIND_KEYS = tuple(key for key, _ in POWER_PLAN_KINDS)
POWER_PLAN_KIND_LABELS = dict(POWER_PLAN_KINDS)
POWER_PLAN_DEFAULT_KIND = "force_shutdown"
# 0 = 星期日，与 datetime.date.weekday() 无关，读的时候单独换算
WEEKDAY_LABELS = ("日", "一", "二", "三", "四", "五", "六")
POWER_PLAN_ALL_WEEKDAYS = [0, 1, 2, 3, 4, 5, 6]


def power_plan_kind_label(kind):
    """内部类型 -> 显示名（未知类型按默认的强制关机显示）。"""
    return POWER_PLAN_KIND_LABELS.get(kind,
                                     POWER_PLAN_KIND_LABELS[
                                         POWER_PLAN_DEFAULT_KIND])


def power_plan_kind_from_label(label):
    """显示名 -> 内部类型（找不到就用默认类型）。"""
    text = str(label or "").strip()
    for key, name in POWER_PLAN_KINDS:
        if name == text:
            return key
    return POWER_PLAN_DEFAULT_KIND


def power_plan_weekday_text(weekdays):
    """星期列表 -> 简短说明：每天 / 工作日 / 周末 / 周一、周三。"""
    days = sorted({int(d) for d in (weekdays or []) if str(d).isdigit()})
    if not days:
        return "每天"
    if days == [0, 1, 2, 3, 4, 5, 6]:
        return "每天"
    if days == [1, 2, 3, 4, 5]:
        return "工作日"
    if days == [0, 6]:
        return "周末"
    return "、".join("周" + WEEKDAY_LABELS[d] for d in days)


def power_plan_from_any(item):
    """把 JSON 里的一条计划（新字典 / 旧的 "HH:MM" 字符串）规整成字典。"""
    if isinstance(item, str):
        parsed = parse_clock_text(item)
        if not parsed:
            return None
        return {"时间": format_clock(*parsed),
                "类型": POWER_PLAN_DEFAULT_KIND,
                "星期": list(POWER_PLAN_ALL_WEEKDAYS)}
    if not isinstance(item, dict):
        return None
    parsed = parse_clock_text(_settings_value_to_text(item.get("时间"), ""))
    if not parsed:
        return None
    kind = _settings_value_to_text(item.get("类型"), "").strip()
    if kind not in POWER_PLAN_KIND_KEYS:
        kind = POWER_PLAN_DEFAULT_KIND
    weekday_list = []
    for day in (item.get("星期") or []):
        try:
            day = int(day)
        except Exception:
            continue
        if 0 <= day <= 6 and day not in weekday_list:
            weekday_list.append(day)
    if not weekday_list:
        weekday_list = list(POWER_PLAN_ALL_WEEKDAYS)
    weekday_list.sort()
    return {"时间": format_clock(*parsed), "类型": kind,
            "星期": weekday_list}


def power_plan_new(time_text, kind=None, weekdays=None):
    """造一条新计划（时间会被规整）。"""
    hour, minute = normalize_clock_text(time_text or "")
    return {"时间": format_clock(hour, minute),
            "类型": kind if kind in POWER_PLAN_KIND_KEYS
            else POWER_PLAN_DEFAULT_KIND,
            "星期": list(weekdays or POWER_PLAN_ALL_WEEKDAYS)}


def normalize_settings_data(raw):
    """把读到的东西规整成标准结构。

    返回 (data, changed)：changed 为 True 表示补过缺失项或修正过写法。
    用户已有的值一律保留，不会被重置。
    """
    changed = False
    if not isinstance(raw, dict):
        raw = {}
        changed = True

    settings = raw.get("设置")
    if not isinstance(settings, dict):
        settings = {}
        changed = True

    clean = {}
    for name, default in DEFAULT_SETTING_VALUES.items():
        if name in settings:
            clean[name] = _settings_value_to_text(settings.get(name), default)
            if not isinstance(settings.get(name), str):
                changed = True
        else:
            clean[name] = default
            changed = True

    # 未知的设置项（以后新增的、或者用户手写的）原样保留，绝不丢数据；
    # 已经废弃的设置项（例如旧版的「禁止软件多开」）顺手清掉。
    for name, value in settings.items():
        if name in clean:
            continue
        if name in RETIRED_SETTING_NAMES:
            changed = True
            continue
        clean[name] = _settings_value_to_text(value, "")
        changed = True

    plans_raw = raw.get(POWER_PLAN_KEY)
    if plans_raw is None:
        plans_raw = raw.get(POWER_PLAN_KEY_LEGACY, [])
        changed = True
    if not isinstance(plans_raw, list):
        plans_raw = []
        changed = True
    plans = []
    for item in plans_raw:
        plan = power_plan_from_any(item)
        if plan is None:
            changed = True
            continue
        plans.append(plan)
        if not isinstance(item, dict):
            changed = True
        elif (item.get("时间") != plan["时间"]
              or item.get("类型") != plan["类型"]
              or [int(d) for d in (item.get("星期") or [])] != plan["星期"]):
            changed = True

    if raw.get("_说明") != list(SETTINGS_JSON_README):
        changed = True

    data = {
        "_说明": list(SETTINGS_JSON_README),
        "设置": clean,
        POWER_PLAN_KEY: plans,
    }
    return data, changed


def read_settings_data():
    """读取设置数据；文件不存在或坏了就返回一份默认数据（这里不写盘）。"""
    raw = _read_settings_json_raw()
    if raw is None:
        return default_settings_data(), False
    return normalize_settings_data(raw)


def is_settings_format_valid(current_text):
    """检查一段设置 JSON 文本是否可用：能解析、设置项齐全、计划是 HH:MM 列表。"""
    try:
        raw = json.loads(current_text)
    except Exception:
        return False
    if not isinstance(raw, dict):
        return False
    settings = raw.get("设置")
    if not isinstance(settings, dict):
        return False
    for name in DEFAULT_SETTING_VALUES:
        if name not in settings:
            return False
    plans = raw.get(POWER_PLAN_KEY, raw.get(POWER_PLAN_KEY_LEGACY, []))
    if not isinstance(plans, list):
        return False
    for item in plans:
        if power_plan_from_any(item) is None:
            return False
    return True


def _plans_from_settings_text(text):
    """从（迁移后的）设置文本里取出全部「定时关机N：【HH:MM】」。"""
    plans = []
    for line in (text or "").splitlines():
        if not _SETTINGS_SLOT_RE.match(line):
            continue
        left = line.find("【")
        right = line.find("】", left + 1)
        if left == -1 or right == -1:
            continue
        parsed = parse_clock_text(line[left + 1:right])
        if parsed:
            plans.append(format_clock(*parsed))
    return plans


def settings_data_from_legacy_text(text):
    """把旧的 设置.txt 内容翻译成 JSON 结构（含定时关机计划，值全部保留）。"""
    values = {}
    plans = []
    if text:
        migrated = migrate_settings_text(text)
        source = migrated if migrated else text
        values = split_settings_entries(source)
        plans = _plans_from_settings_text(source)
        if not plans:
            plans = _plans_from_settings_text(text)

    data = default_settings_data(plans)
    for name, default in DEFAULT_SETTING_VALUES.items():
        if name in values:
            data["设置"][name] = _settings_value_to_text(values.get(name), default)
    return data


def write_default_settings_file():
    """写一份默认设置（首次运行、或文件坏掉时用）。"""
    return write_settings_data(default_settings_data())


def rewrite_settings_with_warning(reason):
    """
    设置文件救不回来时，先弹原生提示，再重建默认设置。
    用原生 MessageBox 而不是 Tk，是为了在主窗口创建前也能安全调用。
    """
    show_win32_warning(
        "设置文件异常",
        f"{reason}\n\n软件将重新生成默认设置文件（设置.json）。\n\n"
        "提示：一般不用手改设置文件，请在「软件设置」里调整。"
    )
    write_default_settings_file()


def try_migrate_settings_json():
    """把上一版的中文名 设置.json 迁移成 settings.json。

    成功返回 True（此时 settings.json 已生成，旧文件改名为 .bak）；
    中文名文件本身坏掉时返回 False，交给损坏流程处理。
    """
    previous_path = get_settings_previous_path()
    if not os.path.exists(previous_path):
        return False
    text = _read_text_file(previous_path)
    if not text:
        return False
    try:
        raw = json.loads(text)
    except Exception:
        return False
    if not isinstance(raw, dict) or not isinstance(raw.get("设置"), dict):
        return False
    data, _ = normalize_settings_data(raw)
    if not write_settings_data(data):
        return False
    _rename_to_bak(previous_path)
    print("已把 设置.json 迁移成 settings.json。")
    return True


def try_migrate_settings_txt():
    """把更老的 设置.txt 迁移成 settings.json。成功返回 True。"""
    legacy_path = get_settings_legacy_path()
    if not os.path.exists(legacy_path):
        return False
    legacy_text = _read_text_file(legacy_path)
    if not write_settings_data(settings_data_from_legacy_text(legacy_text)):
        return False
    _rename_to_bak(legacy_path)
    print("已把 设置.txt 迁移成 settings.json，原有设置值全部保留。")
    return True


def check_settings_file():
    """
    启动时检查设置文件 settings.json：
    1. 不存在 -> 先看有没有旧的中文名 设置.json / 设置.txt 可以迁移，
       都没有就写一份默认的；
    2. 存在但读不出来 / 结构不完整 -> 弹窗提示，并恢复默认设置；
    3. 只是缺了某项或写法旧 -> 静默补齐（用户已有的值一律保留）。
    """
    json_path = get_settings_path()

    if not os.path.exists(json_path):
        if try_migrate_settings_json():
            return
        if try_migrate_settings_txt():
            return
        write_default_settings_file()
        return

    raw = _read_settings_json_raw()
    if raw is None or not isinstance(raw, dict) or not isinstance(raw.get("设置"), dict):
        _backup_broken_config(json_path)
        rewrite_settings_with_warning(
            "检测到 settings.json 无法解析或内容不完整，正在恢复默认设置。"
            "请不要私自修改设置文件，请通过“软件设置”来修改设置，避免出现错误。"
        )
        return

    data, changed = normalize_settings_data(raw)
    if changed:
        write_settings_data(data)
        print("设置文件已按当前版本补齐并整理。")


def read_setting_value(setting_name):
    """
    读取某个设置项的值（字符串）。例如：
    read_setting_value("启动时检测是否已设置开机自启并弹窗（推荐）")
    没有这一项时返回 None。
    """
    data, _ = read_settings_data()
    value = data["设置"].get(setting_name)
    if value is None:
        return None
    return str(value)


def write_setting_value(setting_name, new_value):
    """写入某个设置项并立即落盘；不认识的设置项返回 False。"""
    data, _ = read_settings_data()
    if setting_name not in data["设置"] and setting_name not in DEFAULT_SETTING_VALUES:
        print(f"写入设置失败：没有名为「{setting_name}」的设置项。")
        return False
    data["设置"][setting_name] = _settings_value_to_text(new_value, "")
    return write_settings_data(data)


# ---------------------------------------------------------------- 密码保护
PASSWORD_SETTING = "退出密码"
PASSWORD_MASTER_SETTING = "密码保护总开关"
DEFAULT_PASSWORD_PLAIN = "2580"

# 作用范围：(显示名称, 对应的设置项)
PASSWORD_SCOPES = (
    ("打开软件设置", "密码保护-打开软件设置"),
    ("退出程序", "密码保护-退出程序"),
    ("取消开机自启动", "密码保护-取消开机自启动"),
    ("修改定时电源计划", "密码保护-修改定时电源计划"),
    ("修改工具箱", "密码保护-修改工具箱"),
)

# 本次运行里已经验证过的范围（验证成功一次就不再反复弹窗）
_UNLOCKED_SCOPES = set()


def get_stored_password():
    """取明文管理员密码；没有设置密码时（存的是空字符串）返回空字符串。"""
    try:
        encoded = read_setting_value(PASSWORD_SETTING) or ""
        if not encoded:
            return ""
        return base64.b64decode(encoded.encode("utf-8")).decode("utf-8")
    except Exception:
        return ""


def set_stored_password(plain):
    """保存明文管理员密码（配置文件里存 base64）；plain 为空表示删除密码。"""
    if plain:
        encoded = base64.b64encode(plain.encode("utf-8")).decode("utf-8")
    else:
        encoded = ""
    return bool(write_setting_value(PASSWORD_SETTING, encoded))


def password_protection_enabled():
    """密码保护总开关：总开关打开、并且确实设置了密码时才生效。"""
    try:
        if read_setting_value(PASSWORD_MASTER_SETTING) != "1":
            return False
    except Exception:
        return False
    return bool(get_stored_password())


def scope_needs_password(scope_name):
    """这个作用范围是否勾了"需要密码"。"""
    for name, setting_name in PASSWORD_SCOPES:
        if name == scope_name:
            try:
                return read_setting_value(setting_name) == "1"
            except Exception:
                return False
    return False


def ask_password(parent=None, prompt="请输入管理员密码："):
    """
    弹出密码输入框（带 password.ico 图标），验证通过返回 True。
    用 wait_window 阻塞，调用方拿到结果后继续。
    """
    owner = parent if parent is not None else _main_root
    expected = get_stored_password()
    if not expected:
        # 没有设置密码，就没有可校验的东西，直接放行
        return True
    result = {"ok": False}

    win = tk.Toplevel(owner) if owner is not None else tk.Toplevel()
    win.withdraw()
    try:
        win.iconbitmap(get_icon_path("password.ico"))
    except Exception:
        pass
    win.title("请输入管理员密码")
    win.resizable(False, False)

    tk.Label(win, text=prompt, font=("楷体", ui_font(13))).pack(
        pady=(ui_px(16), ui_px(6)))
    var = tk.StringVar(value="")
    entry = tk.Entry(win, show="*", width=20, justify="center",
                     font=("楷体", ui_font(13)), textvariable=var)
    entry.pack(pady=ui_px(4))
    tip = tk.Label(win, text="", font=("楷体", ui_font(10)), fg="red")
    tip.pack()

    def do_ok(event=None):
        if var.get() == expected:
            result["ok"] = True
            win.destroy()
            return
        tip.config(text="密码不正确，请重试")
        var.set("")
        entry.focus_set()

    def do_cancel(event=None):
        win.destroy()

    btn_row = tk.Frame(win)
    btn_row.pack(pady=(ui_px(6), ui_px(14)))
    tk.Button(btn_row, text="确定", font=("楷体", ui_font(12)), width=8,
              command=do_ok).pack(side=tk.LEFT, padx=ui_px(8))
    tk.Button(btn_row, text="取消", font=("楷体", ui_font(12)), width=8,
              command=do_cancel).pack(side=tk.LEFT, padx=ui_px(8))

    win.bind("<Return>", do_ok)
    win.bind("<Escape>", do_cancel)
    win.update_idletasks()
    dialog_w = max(ui_px(360), win.winfo_reqwidth() + ui_px(40))
    dialog_h = win.winfo_reqheight() + ui_px(12)
    place_toplevel(win, dialog_w, dialog_h, align="center-parent",
                   parent=owner)
    apply_theme_to_window(win)
    activate_child_window(win, owner)
    # 抓取输入：即使焦点没落在输入框上，敲键盘也一定进这个窗口，
    # 否则用户会遇到「窗口开着但打字没反应」的情况。
    try:
        win.grab_set()
        win.lift()
    except Exception:
        pass
    try:
        entry.focus_force()
    except Exception:
        entry.focus_set()
    try:
        win.wait_window()
    except Exception:
        pass
    return bool(result["ok"])


def ask_new_password(parent=None, title="设置管理员密码"):
    """
    弹窗要求输入两次新密码；成功返回明文密码，取消或两次不一致返回 None。
    窗口图标和密码输入框保持一致（password.ico）。
    """
    owner = parent if parent is not None else _main_root
    result = {"value": None}

    win = tk.Toplevel(owner) if owner is not None else tk.Toplevel()
    win.withdraw()
    try:
        win.iconbitmap(get_icon_path("password.ico"))
    except Exception:
        pass
    win.title(title)
    win.resizable(False, False)

    tk.Label(win, text=title, font=("楷体", ui_font(14), "bold")).pack(
        pady=(ui_px(14), ui_px(8)))

    # 用 grid 让两个标签按各自文字宽度自适应、右对齐（width= 是按字符平均数算的，
    # 中文标签用固定 width 会被裁掉开头，表现为「确认新密码」显示成「认新密码」）
    rows = tk.Frame(win)
    rows.pack(pady=ui_px(4))
    new_var = tk.StringVar(value="")
    confirm_var = tk.StringVar(value="")
    tk.Label(rows, text="新密码：", font=("楷体", ui_font(12))).grid(
        row=0, column=0, sticky=tk.E, pady=ui_px(3))
    tk.Label(rows, text="确认新密码：", font=("楷体", ui_font(12))).grid(
        row=1, column=0, sticky=tk.E, pady=ui_px(3))
    new_entry = tk.Entry(rows, show="*", width=18,
                         font=("楷体", ui_font(12)), textvariable=new_var)
    new_entry.grid(row=0, column=1, padx=ui_px(6))
    confirm_entry = tk.Entry(rows, show="*", width=18,
                             font=("楷体", ui_font(12)),
                             textvariable=confirm_var)
    confirm_entry.grid(row=1, column=1, padx=ui_px(6))
    tip = tk.Label(win, text="", font=("楷体", ui_font(10)), fg="red")
    tip.pack()

    def do_ok(event=None):
        new = new_var.get()
        confirm = confirm_var.get()
        if not new:
            tip.config(text="密码不能为空")
            new_entry.focus_set()
            return
        if new != confirm:
            tip.config(text="两次输入的密码不一致")
            confirm_var.set("")
            confirm_entry.focus_set()
            return
        result["value"] = new
        win.destroy()

    def do_cancel(event=None):
        win.destroy()

    btn_row = tk.Frame(win)
    btn_row.pack(pady=(ui_px(8), ui_px(14)))
    tk.Button(btn_row, text="确定", font=("楷体", ui_font(12)), width=8,
              command=do_ok).pack(side=tk.LEFT, padx=ui_px(8))
    tk.Button(btn_row, text="取消", font=("楷体", ui_font(12)), width=8,
              command=do_cancel).pack(side=tk.LEFT, padx=ui_px(8))

    win.bind("<Return>", do_ok)
    win.bind("<Escape>", do_cancel)
    win.update_idletasks()
    dialog_w = max(ui_px(400), win.winfo_reqwidth() + ui_px(40))
    dialog_h = win.winfo_reqheight() + ui_px(12)
    place_toplevel(win, dialog_w, dialog_h, align="center-parent",
                   parent=owner)
    apply_theme_to_window(win)
    activate_child_window(win, owner)
    try:
        win.grab_set()
        win.lift()
    except Exception:
        pass
    try:
        new_entry.focus_force()
    except Exception:
        new_entry.focus_set()
    try:
        win.wait_window()
    except Exception:
        pass
    return result["value"]


def require_password(scope_name, parent=None):
    """
    敏感操作前的密码校验：总开关关掉 / 该范围没勾 / 本次运行已验证过 -> 直接放行。
    需要校验时弹密码框，验证成功返回 True（并记下已验证，避免反复弹窗）。
    """
    if not password_protection_enabled():
        return True
    if scope_name in _UNLOCKED_SCOPES:
        return True
    if not scope_needs_password(scope_name):
        return True
    if ask_password(parent):
        # 只记下刚刚验证过的这一个范围；别的范围仍要各自验证一次
        _UNLOCKED_SCOPES.add(scope_name)
        return True
    return False


def get_current_user_startup_folder():
    """
    当前用户启动文件夹
    """
    return os.path.join(
        os.environ.get("APPDATA", ""),
        r"Microsoft\Windows\Start Menu\Programs\Startup"
    )


def get_all_users_startup_folder():
    """
    所有用户启动文件夹
    """
    return os.path.join(
        os.environ.get("PROGRAMDATA", r"C:\ProgramData"),
        r"Microsoft\Windows\Start Menu\Programs\Startup"
    )

def show_win32_warning(title, message):
    MB_OK = 0x00000000
    MB_ICONWARNING = 0x00000030
    MB_TOPMOST = 0x00040000
    MB_SETFOREGROUND = 0x00010000

    ctypes.windll.user32.MessageBoxW(
        None,
        message,
        title,
        MB_OK | MB_ICONWARNING | MB_TOPMOST | MB_SETFOREGROUND
    )

def check_required_icon_files():
    """
    启动时检查必要 ico 图标文件。
    缺少任意 ico 时弹窗并退出程序。
    """

    missing_files = []

    for file_name in REQUIRED_ICON_FILES:
        file_path = os.path.join(os.getcwd(), file_name)

        if not os.path.exists(file_path):
            missing_files.append(file_name)

    if missing_files:
        show_win32_warning(
            "程序文件缺失",
            "程序缺少必要的ico图标文件，请检查后再运行！"
        )
        sys.exit()

def has_app_startup_shortcut():
    """
    检测当前用户和所有用户启动文件夹中，
    是否存在名称包含“一体机U盘小助手”的 .lnk 快捷方式。
    """
    app_name = "一体机U盘小助手"

    startup_folders = [
        get_current_user_startup_folder(),
        get_all_users_startup_folder()
    ]

    for folder in startup_folders:
        if not os.path.exists(folder):
            continue

        try:
            for file_name in os.listdir(folder):
                if file_name.lower().endswith(".lnk") and app_name in file_name:
                    return True
        except Exception as e:
            print(f"检测启动文件夹失败：{str(e)}")

    return False


def create_startup_shortcut():
    """
    在当前用户启动文件夹中创建开机自启快捷方式。
    不写入所有用户启动文件夹，避免权限问题。
    """
    try:
        startup_folder = get_current_user_startup_folder()

        if not os.path.exists(startup_folder):
            os.makedirs(startup_folder, exist_ok=True)

        shortcut_path = os.path.join(startup_folder, "一体机U盘小助手.lnk")

        shell = ctypes.windll.shell32

        # 使用 WScript.Shell 创建快捷方式
        import win32com.client

        wsh = win32com.client.Dispatch("WScript.Shell")
        shortcut = wsh.CreateShortcut(shortcut_path)

        if getattr(sys, "frozen", False):
            # 打包后的 exe
            shortcut.TargetPath = sys.executable
            shortcut.Arguments = ""
            shortcut.WorkingDirectory = os.path.dirname(sys.executable)
            shortcut.IconLocation = sys.executable
        else:
            # Python 源码运行
            shortcut.TargetPath = sys.executable
            shortcut.Arguments = f'"{os.path.abspath(sys.argv[0])}"'
            shortcut.WorkingDirectory = os.getcwd()
            shortcut.IconLocation = os.path.abspath("u.ico")

        shortcut.Description = "一体机U盘小助手"
        shortcut.Save()

        return True

    except ImportError:
        show_startup_messagebox(
            "设置失败",
            "创建开机自启失败：缺少 pywin32 库。\n\n请先安装：\npip install pywin32",
            kind="error"
        )
        return False

    except Exception as e:
        show_startup_messagebox(
            "设置失败",
            f"创建开机自启失败：\n{str(e)}",
            kind="error"
        )
        return False

def show_startup_autorun_prompt():
    """
    主窗口出现前提示是否设置开机自启。
    左下角有“不再提醒”复选框。
    """
    result = {"action": "cancel"}

    prompt_root = tk.Tk()
    prompt_root.withdraw()

    dialog = tk.Toplevel(prompt_root)
    dialog.title("开机自启提示")
    dialog.geometry("420x200")
    dialog.resizable(False, False)
    dialog.attributes("-topmost", True)

    try:
        dialog.iconbitmap("u.ico")
    except Exception:
        pass

    # 居中显示
    dialog.update_idletasks()
    screen_width = dialog.winfo_screenwidth()
    screen_height = dialog.winfo_screenheight()
    x = (screen_width - 420) // 2
    y = (screen_height - 180) // 2
    dialog.geometry(f"+{x}+{y}")

    message_label = tk.Label(
        dialog,
        text="检测到软件没有设置开机自启，建议设置为开机自启，方便日常使用。\n点击“确定”即可设置。",
        font=("楷体", 11),
        justify=tk.LEFT,
        wraplength=380
    )
    message_label.pack(padx=18, pady=(18, 8), anchor="w")

    bottom_frame = tk.Frame(dialog)
    bottom_frame.pack(side=tk.BOTTOM, fill=tk.X, padx=12, pady=12)

    dont_remind_var = tk.IntVar(value=0)

    dont_remind_check = tk.Checkbutton(
        bottom_frame,
        text="不再提醒",
        variable=dont_remind_var,
        font=("楷体", 9)
    )
    dont_remind_check.pack(side=tk.LEFT)

    button_frame = tk.Frame(bottom_frame)
    button_frame.pack(side=tk.RIGHT)

    def save_dont_remind_if_needed():
        if dont_remind_var.get() == 1:
            write_setting_value(
                "启动时检测是否已设置开机自启并弹窗（推荐）",
                "0"
            )

    def on_ok():
        save_dont_remind_if_needed()
        result["action"] = "ok"
        dialog.destroy()

    def on_cancel():
        save_dont_remind_if_needed()
        result["action"] = "cancel"
        dialog.destroy()

    def on_close():
        save_dont_remind_if_needed()
        result["action"] = "close"
        dialog.destroy()

    ok_button = tk.Button(
        button_frame,
        text="确定",
        width=8,
        command=on_ok
    )
    ok_button.pack(side=tk.LEFT, padx=(0, 8))

    cancel_button = tk.Button(
        button_frame,
        text="取消",
        width=8,
        command=on_cancel
    )
    cancel_button.pack(side=tk.LEFT)

    dialog.protocol("WM_DELETE_WINDOW", on_close)

    dialog.grab_set()
    prompt_root.wait_window(dialog)
    prompt_root.destroy()

    return result["action"]

def check_startup_autorun_before_main_window():
    """
    根据设置项判断是否检测开机自启。
    若设置项为1，并且没有检测到快捷方式，则弹窗提示。
    """
    check_value = read_setting_value("启动时检测是否已设置开机自启并弹窗（推荐）")

    if check_value != "1":
        return

    if has_app_startup_shortcut():
        return

    action = show_startup_autorun_prompt()

    if action == "ok":
        success = create_startup_shortcut()

        if success:
            show_startup_messagebox(
                "设置成功",
                "已成功设置开机自启。",
                kind="info"
            )


def get_current_app_folder():
    """
    获取当前程序所在文件夹。
    打包后返回 exe 所在目录；
    源码运行时返回 py 文件所在目录。
    """
    if getattr(sys, "frozen", False):
        return os.path.dirname(sys.executable)
    else:
        return os.path.dirname(os.path.abspath(sys.argv[0]))

def get_current_app_file():
    """
    获取当前运行的程序本体。
    打包后返回 exe；
    源码运行时返回 py 文件。
    """

    if getattr(sys, "frozen", False):
        return sys.executable
    else:
        return os.path.abspath(sys.argv[0])

def is_app_in_recommended_folder():
    """
    检测当前程序是否位于 D:\\一体机U盘小助手\\
    忽略末尾反斜杠和大小写差异。
    """
    current_folder = os.path.normcase(
        os.path.normpath(get_current_app_folder())
    )

    recommended_folder = os.path.normcase(
        os.path.normpath(RECOMMENDED_APP_FOLDER)
    )

    return current_folder == recommended_folder

def copy_app_to_recommended_folder_and_restart():
    """
    将当前程序所在目录（包括所有依赖文件）复制到 D:\\一体机U盘小助手\\，
    然后运行新位置的程序。
    成功后返回 True，由外层立即退出当前程序。
    """
    try:
        os.makedirs(RECOMMENDED_APP_FOLDER, exist_ok=True)

        # 获取源目录和目标目录
        if getattr(sys, 'frozen', False):
            # 打包模式：源目录为 exe 所在目录
            src_root = os.path.dirname(sys.executable)
            target_root = RECOMMENDED_APP_FOLDER
            # 复制整个目录（包含子目录、文件等）
            shutil.copytree(src_root, target_root, dirs_exist_ok=True)
            target_app_file = os.path.join(target_root, os.path.basename(sys.executable))
        else:
            # 源码模式：源目录为脚本所在目录
            src_root = os.path.dirname(os.path.abspath(sys.argv[0]))
            current_app_file = os.path.abspath(sys.argv[0])
            target_app_file = os.path.join(RECOMMENDED_APP_FOLDER, os.path.basename(current_app_file))
            # 源码模式：复制必要的文件（图标、设置等）
            for file_name in REQUIRED_COPY_FILES:
                source_file = os.path.join(src_root, file_name)
                target_file = os.path.join(RECOMMENDED_APP_FOLDER, file_name)
                if os.path.exists(source_file):
                    shutil.copy2(source_file, target_file)
            for file_name in OPTIONAL_COPY_FILES:
                source_file = os.path.join(src_root, file_name)
                target_file = os.path.join(RECOMMENDED_APP_FOLDER, file_name)
                if os.path.exists(source_file):
                    shutil.copy2(source_file, target_file)
            # 复制脚本本身
            shutil.copy2(current_app_file, target_app_file)

        # 启动新位置的程序
        if getattr(sys, "frozen", False):
            subprocess.Popen(
                [target_app_file],
                cwd=RECOMMENDED_APP_FOLDER,
                close_fds=True
            )
        else:
            subprocess.Popen(
                [sys.executable, target_app_file],
                cwd=RECOMMENDED_APP_FOLDER,
                close_fds=True
            )

        return True

    except Exception as e:
        show_win32_warning(
            "迁移失败",
            f"复制软件到推荐文件夹失败：\n{str(e)}"
        )
        return False
    
def show_app_folder_prompt():
    """
    主窗口出现前提示软件所在文件夹不推荐。
    左下角有“不再提醒”复选框。
    点击确定后复制软件到推荐文件夹并运行新位置程序。
    """

    result = {"action": "cancel"}

    prompt_root = tk.Tk()
    prompt_root.withdraw()

    dialog = tk.Toplevel(prompt_root)
    dialog.title("程序位置提示")
    dialog.geometry("510x300")
    dialog.resizable(False, False)
    dialog.attributes("-topmost", True)

    try:
        dialog.iconbitmap("u.ico")
    except Exception:
        pass

    # 居中显示
    dialog.update_idletasks()
    screen_width = dialog.winfo_screenwidth()
    screen_height = dialog.winfo_screenheight()
    x = (screen_width - 500) // 2
    y = (screen_height - 230) // 2
    dialog.geometry(f"+{x}+{y}")

    current_folder = get_current_app_folder()

    message_label = tk.Label(
        dialog,
        text=(
            "检测到软件没有放置在推荐文件夹中。\n\n"
            f"当前文件夹：{current_folder}\n"
            f"推荐文件夹：{RECOMMENDED_APP_FOLDER}\\\n\n"
            "建议将软件移动到推荐文件夹，方便日常使用和后续维护。\n"
            "点击“确定”后，软件会自动复制到推荐文件夹，并重新启动新位置的软件。"
        ),
        font=("楷体", 10),
        justify=tk.LEFT,
        wraplength=460
    )
    message_label.pack(padx=8, pady=(16, 8), anchor="w")

    bottom_frame = tk.Frame(dialog)
    bottom_frame.pack(side=tk.BOTTOM, fill=tk.X, padx=4, pady=4)

    dont_remind_var = tk.IntVar(value=0)

    dont_remind_check = tk.Checkbutton(
        bottom_frame,
        text="不再提醒",
        variable=dont_remind_var,
        font=("楷体", 9)
    )
    dont_remind_check.pack(side=tk.LEFT)

    button_frame = tk.Frame(bottom_frame)
    button_frame.pack(side=tk.RIGHT)

    def save_dont_remind_if_needed():
        if dont_remind_var.get() == 1:
            write_setting_value(
                "启动时检测程序所在文件夹并弹窗提示（推荐）",
                "0"
            )

    def on_ok():
        save_dont_remind_if_needed()

        success = copy_app_to_recommended_folder_and_restart()

        if success:
            result["action"] = "moved"
            dialog.destroy()
        else:
            result["action"] = "failed"

    def on_cancel():
        save_dont_remind_if_needed()
        result["action"] = "cancel"
        dialog.destroy()

    def on_close():
        save_dont_remind_if_needed()
        result["action"] = "close"
        dialog.destroy()

    ok_button = tk.Button(
        button_frame,
        text="确定",
        width=8,
        command=on_ok
    )
    ok_button.pack(side=tk.LEFT, padx=(0, 8))

    cancel_button = tk.Button(
        button_frame,
        text="取消",
        width=8,
        command=on_cancel
    )
    cancel_button.pack(side=tk.LEFT)

    dialog.protocol("WM_DELETE_WINDOW", on_close)

    dialog.grab_set()
    prompt_root.wait_window(dialog)

    try:
        prompt_root.destroy()
    except Exception:
        pass

    return result["action"]

def check_app_folder_before_main_window():
    """
    根据设置项判断是否检测程序所在文件夹。
    若用户点击确定并成功迁移，返回 True。
    否则返回 False。
    """

    check_value = read_setting_value(
        "启动时检测程序所在文件夹并弹窗提示（推荐）"
    )

    if check_value != "1":
        return False

    if is_app_in_recommended_folder():
        return False

    action = show_app_folder_prompt()

    if action == "moved":
        return True

    return False

# 多开检测用的命名互斥体。旧实现用 FindWindowW 按窗口标题查找，
# 只要系统里存在任何标题含「一体机U盘小助手」的窗口（资源管理器标题、
# 浏览器标签、记事本等）就会被误判成「软件已在运行」。
MUTEX_NAME = "Local\\AiOStick_SingleInstance_Mutex"


def find_main_window_hwnd():
    """
    只查找本程序自己的主窗口：窗口标题、窗口类名、以及进程名三重校验。
    命中任意一项不满足即忽略，避免误判同名的其它程序窗口。
    """
    user32 = ctypes.windll.user32
    kernel32 = ctypes.windll.kernel32
    current_pid = kernel32.GetCurrentProcessId()
    found = []

    EnumWindowsProc = ctypes.WINFUNCTYPE(
        wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def _callback(hwnd, lparam):
        try:
            if not user32.IsWindowVisible(hwnd):
                return True

            length = user32.GetWindowTextLengthW(hwnd)
            if length <= 0:
                return True
            buffer = ctypes.create_unicode_buffer(length + 1)
            user32.GetWindowTextW(hwnd, buffer, length + 1)
            if buffer.value.strip() != "一体机U盘小助手":
                return True

            # 排除自己
            pid = wintypes.DWORD(0)
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            if pid.value == current_pid or pid.value == 0:
                return True

            # 进程名必须也是本程序（python.exe 源码运行 / exe 打包运行）
            PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
            h_proc = kernel32.OpenProcess(
                PROCESS_QUERY_LIMITED_INFORMATION, False, pid.value)
            if h_proc:
                try:
                    size = wintypes.DWORD(1024)
                    name_buf = ctypes.create_unicode_buffer(size.value)
                    if kernel32.QueryFullProcessImageNameW(
                            h_proc, 0, name_buf, ctypes.byref(size)):
                        exe_name = os.path.basename(name_buf.value).lower()
                        current_exe = os.path.basename(
                            sys.executable).lower()
                        allowed = {current_exe, "python.exe", "pythonw.exe"}
                        if exe_name not in allowed:
                            return True
                finally:
                    kernel32.CloseHandle(h_proc)

            found.append((hwnd, pid.value))
            return False
        except Exception:
            return True

    try:
        user32.EnumWindows(EnumWindowsProc(_callback), 0)
    except Exception as e:
        print(f"枚举窗口失败：{e}")

    return found[0] if found else (0, 0)


def create_instance_mutex():
    """
    创建/打开命名互斥体。
    返回 (mutex_handle, already_running)。
    """
    kernel32 = ctypes.windll.kernel32
    kernel32.CreateMutexW.restype = wintypes.HANDLE
    kernel32.CreateMutexW.argtypes = [
        wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR]

    handle = kernel32.CreateMutexW(None, False, MUTEX_NAME)
    ERROR_ALREADY_EXISTS = 183
    already = (handle is not None and
               ctypes.get_last_error() == ERROR_ALREADY_EXISTS)
    return handle, already


def prompt_multi_instance(hwnd, pid):
    """
    检测到已有实例时的提示窗口。
    返回 'restart'（结束旧实例并继续）或 'exit'（退出当前程序）。
    """
    result = {"action": "exit"}

    prompt_root = tk.Tk()
    prompt_root.withdraw()

    dialog = tk.Toplevel(prompt_root)
    dialog.title("提示")
    width, height = ui_px(400), ui_px(190)
    dialog.geometry(f"{width}x{height}")
    dialog.resizable(False, False)
    dialog.attributes("-topmost", True)
    hide_from_taskbar(dialog)

    try:
        dialog.iconbitmap("u.ico")
    except Exception:
        pass

    dialog.update_idletasks()
    screen_width = dialog.winfo_screenwidth()
    screen_height = dialog.winfo_screenheight()
    x = (screen_width - width) // 2
    y = (screen_height - height) // 2
    dialog.geometry(f"+{x}+{y}")

    palette = refresh_ttk_styles()
    dialog.configure(bg=palette["bg"])

    label = tk.Label(
        dialog,
        text="检测到软件已经在运行，请不要同时开启多个软件。",
        font=("楷体", ui_font(11)),
        bg=palette["bg"],
        fg=palette["fg"],
        wraplength=ui_px(360),
        justify=tk.LEFT
    )
    label.pack(pady=(ui_px(30), ui_px(20)))

    btn_frame = tk.Frame(dialog, bg=palette["bg"])
    btn_frame.pack(pady=ui_px(10))

    def on_restart():
        # 结束旧实例：只针对校验通过的那个窗口所属进程
        try:
            if pid:
                kernel32 = ctypes.windll.kernel32
                PROCESS_TERMINATE = 0x0001
                h_process = kernel32.OpenProcess(PROCESS_TERMINATE, False, pid)
                if h_process:
                    kernel32.TerminateProcess(h_process, 0)
                    kernel32.CloseHandle(h_process)
        except Exception as e:
            print(f"结束旧实例失败：{e}")
        result["action"] = "restart"
        dialog.destroy()

    def on_know():
        result["action"] = "exit"
        dialog.destroy()

    restart_btn = tk.Button(btn_frame, text="重启软件", width=10,
                            font=("楷体", ui_font(10)), command=on_restart)
    restart_btn.pack(side=tk.LEFT, padx=ui_px(10))

    know_btn = tk.Button(btn_frame, text="我知道了", width=10,
                         font=("楷体", ui_font(10)), command=on_know)
    know_btn.pack(side=tk.LEFT, padx=ui_px(10))

    dialog.protocol("WM_DELETE_WINDOW", on_know)
    dialog.grab_set()
    prompt_root.wait_window(dialog)
    try:
        prompt_root.destroy()
    except Exception:
        pass

    return result["action"]


def check_single_instance():
    """
    单实例检测（强制生效，不提供开关）。
    1. 先用命名互斥体做「真正的同时启动」判定；
    2. 再枚举窗口，只认本程序自己的主窗口（三重校验），
       不会被同名的资源管理器 / 浏览器窗口误判。
    返回 True 表示「旧实例已结束，可以继续启动」。
    """
    mutex_handle, already_running = create_instance_mutex()

    hwnd, pid = find_main_window_hwnd()

    # 互斥体说没有、窗口也找不到 -> 正常启动
    if not already_running and not hwnd:
        return False

    # 互斥体存在但找不到窗口，说明是残留句柄（上一次异常退出），
    # 此时不应误报，直接放行。
    if already_running and not hwnd:
        return False

    action = prompt_multi_instance(hwnd, pid)
    if action == "exit":
        sys.exit()
    return True

def get_app_path():
    """获取当前运行的程序本体路径（兼容打包和源码）"""
    if getattr(sys, 'frozen', False):
        return sys.executable
    else:
        return os.path.abspath(sys.argv[0])

def get_position_display_name(code):
    """位置代码 -> 界面显示名。"""
    mapping = {
        "1": "左上角", "2": "中上", "3": "右上角",
        "4": "左下角", "5": "中下", "6": "右下角",
        "7": "右下角（预留管家助手位置）",
    }
    return mapping.get(str(code).strip(), "右下角")


def init_global_theme(root_window):
    """在主窗口建好后统一初始化一次 ttk 样式（clam + 全套 AiO 样式）。"""
    try:
        refresh_ttk_styles()
    except Exception as e:
        print(f"初始化主题样式失败：{e}")
def set_dpi_awareness():
    """
    在创建任何 Tk 窗口之前声明进程 DPI 感知。

    必须早于 tk.Tk()：否则 Windows 会先把进程当"不感知 DPI"，
    把所有坐标虚拟化（1920x1080@150% 会被报成 1280x720@96dpi），
    窗口再被系统整体放大 1.5 倍 -> 字变糊、尺寸算错。
    """
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
        return
    except Exception:
        pass
    try:
        ctypes.windll.user32.SetProcessDPIAware()
    except Exception:
        pass


def create_window():
    """
    创建主窗口。

    窗口尺寸按当前屏幕 DPI 缩放；初始位置由设置项
    「窗口位置」+「位置偏移」决定；无边框窗口不出现在任务栏。
    """
    set_dpi_awareness()

    root = tk.Tk()
    root.title("一体机U盘小助手")
    root.withdraw()

    # root 建好后才拿得到真实 DPI，刷新一次缓存
    get_ui_scale(force=True)

    win_w, win_h = ui_px(380), ui_px(370)
    root.overrideredirect(True)
    apply_window_position(root, win_w, win_h)

    try:
        root.update_idletasks()
        hide_from_taskbar(root)
        bind_taskbar_fix(root)
    except Exception as e:
        print(f"主窗口初始化失败：{e}")

    root.deiconify()

    # 窗口真正显示出来之后，HWND 才是最终的那个，这里再校正一次；
    # 万一期间样式被系统/Tk 改回去，hide_from_taskbar 会补上并刷新任务栏注册。
    try:
        root.update_idletasks()
        hide_from_taskbar(root)
    except Exception:
        pass

    def _recheck_taskbar():
        try:
            hide_from_taskbar(root)
        except Exception:
            pass

    try:
        root.after(600, _recheck_taskbar)
    except Exception:
        pass

    # 兜底：确认主窗口确实显示出来了（历史上出现过窗口被隐藏、但仍在吃点击的情况）
    try:
        root.after(1200, lambda: ensure_window_visible(root))
    except Exception:
        pass

    return root

TOOLBOX_FILE = "toolbox.json"
# 上一版用过中文名，启动时优先把它迁移成英文名
TOOLBOX_FILE_PREVIOUS = "工具箱.json"
TOOLBOX_FILE_LEGACY = "工具箱.txt"
TOOLBOX_JSON_README = [
    "工具箱配置（toolbox.json，JSON 格式）。",
    "一般不用手改，打开「软件设置 → 工具箱」就能按类别增删改。",
    "自定义工具：名称 / 类型（软件 或 网址）/ 目标（exe、lnk 路径或 http(s) 链接）。",
    "隐藏内置项：被删掉的内置按钮，在设置里点「添加」勾选就能加回来，或者点「重置本类别」把这一整类恢复默认。",
    "修改内置项：给内置按钮改名或改地址；新名称为空表示不改名，新目标为空表示不改地址。",
]
TOOLBOX_KINDS = ("软件", "网址")
TOOLBOX_CATEGORIES = ("系统操作", "系统工具", "常用软件", "希沃软件", "ClassIsland", "常用网站")
# 这几类只能隐藏 / 加回内置项（用「添加」勾选），不能自己加、也不能改
TOOLBOX_FIXED_CATEGORIES = ("系统操作", "系统工具", "希沃软件", "ClassIsland")
# 这几类可以自由增删改
TOOLBOX_EDITABLE_CATEGORIES = ("常用软件", "常用网站")
TOOLBOX_HIDE_KEYWORD = "隐藏"
TOOLBOX_OVERRIDE_KEYWORD = "修改"

TOOLBOX_SYS_OP_NAMES = ("重启资源管理器", "打开启动文件夹", "运行")
TOOLBOX_SYS_TOOL_NAMES = (
    "任务管理器", "资源监视器", "Windows设置", "控制面板", "设备管理器",
    "磁盘管理", "命令提示符", "PowerShell", "Windows安全中心", "注册表编辑器", "服务",
)
TOOLBOX_SOFT_NAMES = (
    "Edge浏览器", "PowerPoint", "WPS Office", "酷狗音乐", "火绒安全软件",
    "Microsoft Store", "geek",
)
TOOLBOX_SEEWO_NAMES = (
    "希沃白板 5", "希沃轻白板", "班级优化大师", "希沃视频展台",
    "希沃管家", "希沃课堂助手", "轻录播",
)
TOOLBOX_CLASSISLAND_ITEMS = (
    ("测试URL注册", "classisland://app/test/"),
    ("应用设置", "classisland://app/settings/general/"),
    ("编辑档案", "classisland://app/profile/"),
    ("换课", "classisland://app/class-swap/"),
)
TOOLBOX_WEBSITE_ITEMS = (
    ("百度", "https://www.baidu.com/"),
    ("必应", "https://cn.bing.com/"),
    ("哔哩哔哩", "https://www.bilibili.com/"),
    ("央视网", "https://tv.cctv.com/"),
    ("新闻周刊", "https://tv.cctv.com/lm/xwzk/tongyong/index.shtml"),
    ("希沃易+官网", "https://e.seewo.com/"),
    ("微软官网", "https://www.microsoft.com/zh-cn"),
)


def get_toolbox_path():
    return os.path.join(os.getcwd(), TOOLBOX_FILE)


def get_toolbox_previous_path():
    return os.path.join(os.getcwd(), TOOLBOX_FILE_PREVIOUS)


def get_toolbox_legacy_path():
    return os.path.join(os.getcwd(), TOOLBOX_FILE_LEGACY)


def toolbox_builtin_items(category):
    """返回某个类别的内置条目 [(名称, 类型, 目标), ...]。

    类型：系统 = 内置命令；软件 = 路径来自设置文件（目标为空时运行时再读）；
    网址 = 打开链接。
    """
    if category == "系统操作":
        return [(name, "系统", "") for name in TOOLBOX_SYS_OP_NAMES]
    if category == "系统工具":
        return [(name, "系统", "") for name in TOOLBOX_SYS_TOOL_NAMES]
    if category == "常用软件":
        return [(name, "软件", "") for name in TOOLBOX_SOFT_NAMES]
    if category == "希沃软件":
        return [(name, "软件", "") for name in TOOLBOX_SEEWO_NAMES]
    if category == "ClassIsland":
        return [(name, "网址", url) for name, url in TOOLBOX_CLASSISLAND_ITEMS]
    if category == "常用网站":
        return [(name, "网址", url) for name, url in TOOLBOX_WEBSITE_ITEMS]
    return []


def default_toolbox_state():
    """工具箱默认配置：两条常用网页（自定义条目）。"""
    return {
        "custom": [
            ("弹力球", "网址", "https://bouncyballs.org/", ""),
            ("转盘抽签", "网址", "https://wheelofnames.com/zh-CN", ""),
        ],
        "hidden": [],
        "overrides": [],
    }


def ensure_toolbox_file():
    """确保 工具箱.json 存在（默认带两个网页工具）。"""
    path = get_toolbox_path()
    if not os.path.exists(path):
        write_toolbox_config(default_toolbox_state())
    return path


def empty_toolbox_state():
    return {"custom": [], "hidden": [], "overrides": []}


def toolbox_state_to_json(state):
    """内部 state（元组列表）-> JSON 结构。"""
    custom = []
    for tool in state.get("custom", []) or []:
        tool = tuple(tool)
        custom.append({
            "名称": tool[0] if len(tool) > 0 else "",
            "类型": tool[1] if len(tool) > 1 else "网址",
            "目标": tool[2] if len(tool) > 2 else "",
        })
    hidden = [{"类别": item[0], "名称": item[1]}
              for item in state.get("hidden", []) or []]
    overrides = []
    for item in state.get("overrides", []) or []:
        item = tuple(item)
        overrides.append({
            "类别": item[0] if len(item) > 0 else "",
            "名称": item[1] if len(item) > 1 else "",
            "新名称": item[2] if len(item) > 2 else "",
            "新目标": item[3] if len(item) > 3 else "",
        })
    return {
        "_说明": list(TOOLBOX_JSON_README),
        "自定义工具": custom,
        "隐藏内置项": hidden,
        "修改内置项": overrides,
    }


def toolbox_state_from_json(raw):
    """JSON 结构 -> 内部 state；坏条目直接跳过，不让整个工具箱失效。"""
    state = empty_toolbox_state()
    if not isinstance(raw, dict):
        return state
    for item in raw.get("自定义工具") or []:
        if not isinstance(item, dict):
            continue
        name = str(item.get("名称", "")).strip()
        kind = str(item.get("类型", "")).strip()
        target = str(item.get("目标", "")).strip()
        if not name or not target:
            continue
        if kind not in TOOLBOX_KINDS:
            kind = guess_tool_kind(target)
        state["custom"].append((name, kind, target))
    for item in raw.get("隐藏内置项") or []:
        if not isinstance(item, dict):
            continue
        category = str(item.get("类别", "")).strip()
        name = str(item.get("名称", "")).strip()
        if category in TOOLBOX_CATEGORIES and name:
            state["hidden"].append((category, name))
    for item in raw.get("修改内置项") or []:
        if not isinstance(item, dict):
            continue
        category = str(item.get("类别", "")).strip()
        name = str(item.get("名称", "")).strip()
        # 任何类别都允许记 overrides：固定类别里的软件条目也要能单独改路径
        if category in TOOLBOX_CATEGORIES and name:
            state["overrides"].append((category, name,
                                       str(item.get("新名称", "")).strip(),
                                       str(item.get("新目标", "")).strip()))
    return state


def toolbox_state_from_legacy_text(text):
    """把旧的 工具箱.txt 内容翻译成内部 state（只在迁移时用）。"""
    state = empty_toolbox_state()
    for line in (text or "").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        parts = [p.strip() for p in line.split("|")]
        if len(parts) < 3 or not parts[0]:
            continue
        head = parts[0]
        if head == TOOLBOX_HIDE_KEYWORD:
            if len(parts) >= 3 and parts[1] in TOOLBOX_CATEGORIES and parts[2]:
                state["hidden"].append((parts[1], parts[2]))
            continue
        if head == TOOLBOX_OVERRIDE_KEYWORD:
            if len(parts) >= 5 and parts[1] in TOOLBOX_EDITABLE_CATEGORIES and parts[2]:
                state["overrides"].append((parts[1], parts[2], parts[3], parts[4]))
            continue
        name, kind = head, parts[1]
        if len(parts) >= 4:
            # 旧格式是「名称|类型|目标|图标」，最后一段本来是图标，已经不用了
            target = "|".join(parts[2:-1])
        else:
            target = parts[2]
        if kind not in TOOLBOX_KINDS:
            kind = guess_tool_kind(target)
        state["custom"].append((name, kind, target))
    return state


def _read_toolbox_json_raw():
    """读取 toolbox.json 的原始 JSON；不存在或解析失败返回 None。"""
    path = get_toolbox_path()
    if not os.path.exists(path):
        return None
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception as e:
        print(f"读取工具箱配置失败：{e}")
        return None


def _toolbox_structure_ok(raw):
    return isinstance(raw, dict) and isinstance(raw.get("自定义工具"), list)


def try_migrate_toolbox_json():
    """把上一版的中文名 工具箱.json 迁移成 toolbox.json。成功返回 True。"""
    previous_path = get_toolbox_previous_path()
    if not os.path.exists(previous_path):
        return False
    text = _read_text_file(previous_path)
    if not text:
        return False
    try:
        raw = json.loads(text)
    except Exception:
        return False
    if not _toolbox_structure_ok(raw):
        return False
    if not write_toolbox_config(toolbox_state_from_json(raw)):
        return False
    _rename_to_bak(previous_path)
    print("已把 工具箱.json 迁移成 toolbox.json。")
    return True


def try_migrate_toolbox_txt():
    """把更老的 工具箱.txt 迁移成 toolbox.json。成功返回 True。"""
    legacy_path = get_toolbox_legacy_path()
    if not os.path.exists(legacy_path):
        return False
    state = toolbox_state_from_legacy_text(_read_text_file(legacy_path))
    if not write_toolbox_config(state):
        return False
    _rename_to_bak(legacy_path)
    print("已把 工具箱.txt 迁移成 toolbox.json。")
    return True


def check_toolbox_file():
    """
    启动时检查工具箱配置 toolbox.json：
    1. 不存在 -> 先看有没有旧的中文名 工具箱.json / 工具箱.txt 可以迁移，
       都没有就写一份默认的（两条常用网页）；
    2. 存在但读不出来 / 结构不完整 -> 弹窗提示，并恢复默认工具箱配置。
    """
    json_path = get_toolbox_path()

    if not os.path.exists(json_path):
        if try_migrate_toolbox_json():
            return
        if try_migrate_toolbox_txt():
            return
        write_toolbox_config(default_toolbox_state())
        return

    raw = _read_toolbox_json_raw()
    if raw is None or not _toolbox_structure_ok(raw):
        _backup_broken_config(json_path)
        show_win32_warning(
            "工具箱配置异常",
            "检测到 toolbox.json 无法解析或内容不完整，正在恢复默认工具箱配置。\n\n"
            "提示：一般不用手改配置文件，可以在「软件设置 → 工具箱」里调整。"
        )
        write_toolbox_config(default_toolbox_state())


def read_toolbox_config():
    """读取 toolbox.json（必要时先迁移旧文件，坏了就恢复默认）。

    返回 {"custom": [(名称, 类型, 目标)],
          "hidden": [(类别, 名称)],
          "overrides": [(类别, 原始名称, 新名称, 新目标)]}
    """
    json_path = get_toolbox_path()
    if not os.path.exists(json_path):
        check_toolbox_file()

    raw = _read_toolbox_json_raw()
    if raw is None or not _toolbox_structure_ok(raw):
        check_toolbox_file()
        raw = _read_toolbox_json_raw()

    if raw is None:
        return default_toolbox_state()
    return toolbox_state_from_json(raw)


def write_toolbox_config(state):
    """整份覆盖写回 工具箱.json。"""
    try:
        _atomic_write_text(
            get_toolbox_path(),
            json.dumps(toolbox_state_to_json(state), ensure_ascii=False, indent=2) + "\n",
        )
        return True
    except Exception as e:
        print(f"写入工具箱配置失败：{e}")
        return False


def get_toolbox_items(category, state=None, include_hidden=False):
    """返回某类别最终要显示的条目（已应用隐藏与修改，并含自定义条目）。

    条目是 dict：name / kind / target / builtin / source / overridden /
    hidden（是否被手动隐藏）/ missing（软件路径找不到）。
    include_hidden=True 时把手动隐藏的条目也返回（设置页要把它显示成灰色）。
    """
    if state is None:
        state = read_toolbox_config()
    hidden = set(state.get("hidden", []))
    overrides = {}
    for cat, name, new_name, new_target in state.get("overrides", []):
        if cat == category:
            overrides[name] = (new_name, new_target)
    items = []

    def _append(item, is_hidden):
        item["hidden"] = is_hidden
        item["missing"] = toolbox_item_missing(item)
        items.append(item)

    for name, kind, target in toolbox_builtin_items(category):
        is_hidden = (category, name) in hidden
        if is_hidden and not include_hidden:
            continue
        new_name, new_target = overrides.get(name, ("", ""))
        _append({
            "name": new_name or name,
            "kind": kind,
            "target": new_target or target,
            "builtin": True,
            "source": name,
            "overridden": bool(new_name or new_target),
        }, is_hidden)
    if category in TOOLBOX_EDITABLE_CATEGORIES:
        wanted = "软件" if category == "常用软件" else "网址"
        for tool in state.get("custom", []):
            name, kind, target = tool[0], tool[1], tool[2]
            if kind != wanted:
                continue
            is_hidden = (category, name) in hidden
            if is_hidden and not include_hidden:
                continue
            _append({"name": name, "kind": kind, "target": target,
                     "builtin": False, "source": name, "overridden": False},
                    is_hidden)
    return items


def toolbox_hidden_builtins(category, state=None):
    """返回某类别里被隐藏（删除）的内置项名称，按内置顺序排列。"""
    if state is None:
        state = read_toolbox_config()
    hidden = set(state.get("hidden", []))
    return [name for name, _, _ in toolbox_builtin_items(category) if (category, name) in hidden]


# ---------------------------------------------------------------- 软件路径
def toolbox_setting_path(setting_name):
    """读取设置里配置的软件路径（去掉【】），没有配置时返回空字符串。"""
    try:
        raw = read_setting_value(setting_name)
    except Exception:
        return ""
    if raw and raw.startswith("【") and raw.endswith("】"):
        raw = raw[1:-1]
    return (raw or "").strip()


def toolbox_item_path(item):
    """算出条目实际要打开的目标：软件类会去设置里取路径。"""
    if item.get("kind") != "软件":
        return item.get("target") or ""
    target = (item.get("target") or "").strip()
    if target:
        return target
    if item.get("builtin"):
        return toolbox_setting_path(item.get("source") or "")
    return ""


def toolbox_item_missing(item):
    """软件条目的路径找不到时为 True（用于自动隐藏 + 设置页标红）。"""
    if item.get("kind") != "软件":
        return False
    if item.get("builtin") and item.get("source") == "Microsoft Store":
        return False  # 走 ms-windows-store: 协议，不需要路径
    path = toolbox_item_path(item)
    if not path:
        return True
    normalized = str(path).replace("/", "\\")
    return not (os.path.exists(path) or os.path.exists(normalized))


# 每个软件可能的 exe 名称 / 相对安装路径 / 注册表 DisplayName 关键字
SOFTWARE_LOCATE_RULES = {
    "Edge浏览器": {
        "exes": ("msedge.exe",),
        "rel": ("Microsoft\\Edge\\Application\\msedge.exe",
                "Microsoft\\Edge Beta\\Application\\msedge.exe"),
        "names": ("microsoft edge",),
    },
    "PowerPoint": {
        "exes": ("powerpnt.exe",),
        "rel": ("Microsoft Office\\root\\Office16\\POWERPNT.EXE",
                "Microsoft Office\\root\\Office15\\POWERPNT.EXE",
                "Microsoft Office\\Office16\\POWERPNT.EXE",
                "Microsoft Office\\Office15\\POWERPNT.EXE",
                "Microsoft Office 15\\root\\Office15\\POWERPNT.EXE"),
        "names": ("microsoft office", "powerpoint"),
    },
    "WPS Office": {
        "exes": ("wps.exe",),
        "rel": ("Kingsoft\\WPS Office\\ksolaunch.exe",
                "WPS Office\\ksolaunch.exe",
                "Kingsoft\\WPS Office\\office6\\wps.exe"),
        "names": ("wps office", "wps"),
    },
    "酷狗音乐": {
        "exes": ("kugou.exe",),
        "rel": ("KuGou\\KGMusic\\KuGou.exe",),
        "names": ("酷狗", "kugou"),
    },
    "火绒安全软件": {
        "exes": ("hipsmain.exe", "hipstray.exe"),
        "rel": ("Huorong\\Sysdiag\\HipsMain.exe",),
        "names": ("火绒", "huorong"),
    },
    "geek": {
        "exes": ("geek.exe", "geek64.exe"),
        "rel": ("geek.exe", "Geek\\geek.exe"),
        "names": ("geek uninstaller", "geek"),
    },
    "希沃白板 5": {
        "exes": ("easinote.exe",),
        "rel": ("Seewo\\EasiNote5\\EasiNote.exe",
                "Seewo\\EasiNote\\EasiNote.exe"),
        "names": ("希沃白板", "easinote"),
    },
    "希沃轻白板": {
        "exes": ("easinotelite.exe", "easynote.exe", "easinote_lite.exe"),
        "rel": ("Seewo\\EasiNoteLite\\EasiNoteLite.exe",),
        "names": ("希沃轻白板", "轻白板"),
    },
    "班级优化大师": {
        "exes": ("classoptimizer.exe",),
        "rel": ("Seewo\\ClassOptimizer\\ClassOptimizer.exe",),
        "names": ("班级优化大师",),
    },
    "希沃视频展台": {
        "exes": ("seewocamera.exe", "easivideo.exe", "videostage.exe"),
        "rel": ("Seewo\\SeewoVideo\\SeewoVideo.exe",),
        "names": ("希沃视频展台", "视频展台"),
    },
    "希沃管家": {
        "exes": ("seewoservice.exe", "seewouiman.exe", "seewoguard.exe"),
        "rel": ("Seewo\\SeewoService\\SeewoService.exe",),
        "names": ("希沃管家",),
    },
    "希沃课堂助手": {
        "exes": ("seewoclass.exe", "classhelper.exe"),
        "rel": ("Seewo\\SeewoClass\\SeewoClass.exe",),
        "names": ("希沃课堂助手", "课堂助手"),
    },
    "轻录播": {
        "exes": ("kiolive.exe", "easirecord.exe"),
        "rel": ("Seewo\\EasiRecord\\EasiRecord.exe",),
        "names": ("轻录播",),
    },
}
# 这些软件不是"一个 exe"，不做路径检测
SOFTWARE_LOCATE_SKIP = ("Microsoft Store",)


def _software_roots():
    """常见安装根目录（去重、只保留存在的）。"""
    roots = []
    for var in ("ProgramFiles", "ProgramFiles(x86)", "ProgramW6432",
                "LOCALAPPDATA", "APPDATA", "ProgramData"):
        value = os.environ.get(var)
        if value and os.path.isdir(value) and value not in roots:
            roots.append(value)
    for guess in ("C:\\Program Files", "C:\\Program Files (x86)",
                  "D:\\Program Files", "D:\\Program Files (x86)"):
        if os.path.isdir(guess) and guess not in roots:
            roots.append(guess)
    return roots


def _valid_exe(path):
    """是不是一个能直接打开的程序/快捷方式。"""
    return (bool(path) and os.path.isfile(path)
            and path.lower().endswith((".exe", ".lnk", ".bat", ".cmd")))


def _registry_installs():
    """枚举注册表里的已安装程序：[(显示名, 安装目录, 图标路径), ...]。"""
    if winreg is None:
        return []
    found = []
    sub_keys = (
        (winreg.HKEY_LOCAL_MACHINE,
         r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"),
        (winreg.HKEY_LOCAL_MACHINE,
         r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall"),
        (winreg.HKEY_CURRENT_USER,
         r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"),
    )
    for root, sub in sub_keys:
        try:
            handle = winreg.OpenKey(root, sub)
        except Exception:
            continue
        try:
            count = winreg.QueryInfoKey(handle)[0]
        except Exception:
            count = 0
        for index in range(min(count, 600)):
            try:
                name = winreg.EnumKey(handle, index)
            except Exception:
                continue
            try:
                item = winreg.OpenKey(handle, name)
            except Exception:
                continue
            values = {}
            try:
                value_count = winreg.QueryInfoKey(item)[1]
            except Exception:
                value_count = 0
            for v in range(min(value_count, 40)):
                try:
                    key_name, key_value, _ = winreg.EnumValue(item, v)
                except Exception:
                    continue
                if key_name:
                    values[key_name.lower()] = key_value
            try:
                winreg.CloseKey(item)
            except Exception:
                pass
            display = str(values.get("displayname", "") or "").strip()
            if not display:
                continue
            found.append((display,
                          str(values.get("installlocation", "") or "").strip(),
                          str(values.get("displayicon", "") or "").strip()))
        try:
            winreg.CloseKey(handle)
        except Exception:
            pass
    return found


def _drive_roots():
    """各个盘符的根目录（一体机上的软件经常直接装在 D 盘、E 盘根目录下）。"""
    roots = []
    for letter in "CDEFGHIJKLMNOPQRSTUVWXYZ":
        path = letter + ":\\"
        if os.path.isdir(path):
            roots.append(path)
    return roots


_DRIVE_EXE_INDEX = None


def _drive_exe_index():
    """盘符根目录和前一层子目录里的 exe 索引 {小写文件名: 完整路径}（只扫一次并缓存）。

    只扫两层、用 os.scandir 逐个列目录，几秒内能完成；
    再深的目录交给注册表的「安装位置」去找，避免全盘遍历拖慢「一键获取」。
    """
    global _DRIVE_EXE_INDEX
    if _DRIVE_EXE_INDEX is not None:
        return _DRIVE_EXE_INDEX
    index = {}
    for root in _drive_roots():
        try:
            entries = list(os.scandir(root))
        except Exception:
            continue
        for entry in entries:
            try:
                if entry.is_file() and entry.name.lower().endswith(".exe"):
                    index.setdefault(entry.name.lower(), entry.path)
            except Exception:
                continue
        for entry in entries:
            try:
                if not entry.is_dir():
                    continue
                children = list(os.scandir(entry.path))
            except Exception:
                continue
            for child in children:
                try:
                    if child.is_file() and child.name.lower().endswith(".exe"):
                        index.setdefault(child.name.lower(), child.path)
                except Exception:
                    continue
    _DRIVE_EXE_INDEX = index
    return index


def find_software_path(name):
    """在常见安装目录和注册表里找某个软件的 exe 路径，找不到返回空字符串。"""
    rule = SOFTWARE_LOCATE_RULES.get(name)
    if not rule:
        return ""
    roots = _software_roots()
    # 1) 已知相对安装路径
    for root in roots:
        for rel in rule.get("rel", ()):
            candidate = os.path.join(root, rel)
            if _valid_exe(candidate):
                return os.path.normpath(candidate)
    # 2) 注册表：按显示名关键字匹配，再从安装目录/图标路径里找
    import glob as _glob
    keywords = tuple(k.lower() for k in rule.get("names", ()))
    exes = tuple(e.lower() for e in rule.get("exes", ()))
    for display, location, icon in _registry_installs():
        lowered = display.lower()
        if keywords and not any(k in lowered for k in keywords):
            continue
        if location and os.path.isdir(location):
            for depth in ("", "*", "*\\*", "*\\*\\*"):
                for exe in exes:
                    pattern = (os.path.join(location, depth, exe)
                               if depth else os.path.join(location, exe))
                    try:
                        hits = _glob.glob(pattern)
                    except Exception:
                        hits = []
                    for hit in hits:
                        if _valid_exe(hit):
                            return os.path.normpath(hit)
        if icon:
            icon_path = icon.split(",")[0].strip().strip('"')
            if _valid_exe(icon_path):
                return os.path.normpath(icon_path)
    # 3) 盘符根目录和它的下一层（很多一体机软件直接装在 D 盘、E 盘根目录下）
    index = _drive_exe_index()
    for exe in exes:
        hit = index.get(exe)
        if hit and _valid_exe(hit):
            return os.path.normpath(hit)
    for root in _drive_roots():
        for rel in rule.get("rel", ()):
            if os.sep not in rel and "/" not in rel:
                candidate = os.path.join(root, rel)
                if _valid_exe(candidate):
                    return os.path.normpath(candidate)
    return ""


def auto_get_tool_paths():
    """一键获取工具位置：把没配置（或路径失效）的软件路径自动补齐。

    返回 (已配置的 {名称: 路径}, 仍然找不到的名称列表)。
    """
    names = list(TOOLBOX_SOFT_NAMES) + list(TOOLBOX_SEEWO_NAMES)
    filled = {}
    missing = []
    for name in names:
        if name in SOFTWARE_LOCATE_SKIP:
            continue
        current = toolbox_setting_path(name)
        if current and os.path.exists(current.replace("/", "\\")):
            continue
        path = find_software_path(name)
        if path and write_setting_value(name, path):
            filled[name] = path
        else:
            missing.append(name)
    return filled, missing



def read_toolbox_tools():
    """兼容旧接口：只返回自定义条目 [(名称, 类型, 目标), ...]。"""
    return list(read_toolbox_config()["custom"])


def write_toolbox_tools(tools):
    """兼容旧接口：只替换自定义条目。"""
    state = read_toolbox_config()
    custom = []
    for tool in tools:
        tool = tuple(tool)
        custom.append((
            tool[0] if len(tool) > 0 else "",
            tool[1] if len(tool) > 1 else "网址",
            tool[2] if len(tool) > 2 else "",
        ))
    state["custom"] = custom
    return write_toolbox_config(state)


def guess_tool_kind(target):
    if target and target.lower().startswith(("http://", "https://")):
        return "网址"
    return "软件"
def open_custom_software(name, path):
    """打开工具箱里配置的软件（路径可含正斜杠，统一规范化）。"""
    if not path:
        raise FileNotFoundError(f"{name} 没有配置路径")
    normalized = str(path).replace('/', '\\')
    if os.path.exists(normalized):
        os.startfile(normalized)
        return
    if os.path.exists(path):
        os.startfile(path)
        return
    raise FileNotFoundError(f"未找到 {name} 的路径：{path}")
def load_app_icon():
    try:
        img = Image.open("u.ico")
        base_height = 40
        hpercent = (base_height / float(img.size[1]))
        wsize = int((float(img.size[0]) * float(hpercent)))
        img = img.resize((wsize, base_height), Image.LANCZOS)
        return ImageTk.PhotoImage(img)
    except Exception as e:
        print(f"图标加载失败: {str(e)}")
        return None

def get_icon_path(icon_name):
    """获取图标绝对路径"""
    return os.path.abspath(icon_name)

# ---------------------------------------------------------------- 窗口工具
# 主窗口是 overrideredirect(True) 的无边框窗口，本不该出现在任务栏。
# 但它的子窗口（工具箱 / 设置等）被创建后，Windows 偶尔会把 WS_EX_APPWINDOW
# 样式带回到主窗口上，于是任务栏里冒出图标。下面这组函数在每次 <Map> 时
# 主动校正扩展样式，把窗口钉在「工具窗口」状态。
GWL_EXSTYLE = -20
WS_EX_APPWINDOW = 0x00040000
WS_EX_TOOLWINDOW = 0x00000080
_TASKBAR_FIXED = set()


def _get_window_ex_style(hwnd):
    user32 = ctypes.windll.user32
    try:
        get_long = user32.GetWindowLongPtrW
        get_long.restype = ctypes.c_ssize_t
        get_long.argtypes = [wintypes.HWND, ctypes.c_int]
    except AttributeError:
        get_long = user32.GetWindowLongW
        get_long.restype = ctypes.c_long
        get_long.argtypes = [wintypes.HWND, ctypes.c_int]
    return get_long(wintypes.HWND(hwnd), GWL_EXSTYLE)


def _set_window_ex_style(hwnd, style):
    user32 = ctypes.windll.user32
    try:
        set_long = user32.SetWindowLongPtrW
        set_long.restype = ctypes.c_ssize_t
        set_long.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_ssize_t]
        set_long(wintypes.HWND(hwnd), GWL_EXSTYLE, ctypes.c_ssize_t(style))
    except AttributeError:
        set_long = user32.SetWindowLongW
        set_long.restype = ctypes.c_long
        set_long.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_long]
        set_long(wintypes.HWND(hwnd), GWL_EXSTYLE, ctypes.c_long(style))


# ---------------------------------------------------------------- 子窗口外观
# 子窗口（工具箱 / 设置 / 关于…）统一成"普通标题栏 + 只有关闭按钮 + 可拖拽
# 调整大小"，并且不出现在任务栏与 Alt-Tab 里。
#
# 两个坑：
#   1) 用 WS_EX_TOOLWINDOW 藏任务栏时，Windows 会顺手把标题栏换成"工具窗口"
#      那种矮条，看着不像普通标题栏；
#   2) 真正让窗口不进任务栏的是"有 owner"——owned window 根本不生成任务栏
#      按钮。所以这里不碰 WS_EX_TOOLWINDOW，只保证 owner 存在，并清掉可能被
#      加上的 WS_EX_APPWINDOW（它会把窗口强行塞进任务栏）。
GWL_STYLE = -16
GWLP_HWNDPARENT = -8
WS_CAPTION = 0x00C00000
WS_SYSMENU = 0x00080000
WS_THICKFRAME = 0x00040000
WS_MINIMIZEBOX = 0x00020000
WS_MAXIMIZEBOX = 0x00010000


def _get_window_style(hwnd):
    user32 = ctypes.windll.user32
    try:
        get_long = user32.GetWindowLongPtrW
        get_long.restype = ctypes.c_ssize_t
        get_long.argtypes = [wintypes.HWND, ctypes.c_int]
    except AttributeError:
        get_long = user32.GetWindowLongW
        get_long.restype = ctypes.c_long
        get_long.argtypes = [wintypes.HWND, ctypes.c_int]
    return get_long(wintypes.HWND(hwnd), GWL_STYLE)


def _set_window_style(hwnd, style):
    user32 = ctypes.windll.user32
    try:
        set_long = user32.SetWindowLongPtrW
        set_long.restype = ctypes.c_ssize_t
        set_long.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_ssize_t]
        set_long(wintypes.HWND(hwnd), GWL_STYLE, ctypes.c_ssize_t(style))
    except AttributeError:
        set_long = user32.SetWindowLongW
        set_long.restype = ctypes.c_long
        set_long.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_long]
        set_long(wintypes.HWND(hwnd), GWL_STYLE, ctypes.c_long(style))


def apply_child_window_frame(window, owner=None):
    """
    把子窗口做成"普通标题栏 + 只有关闭 + 可调整大小"，并保证不进任务栏。
    """
    try:
        top = get_native_hwnd(window)
        if not top:
            return False
        user32 = ctypes.windll.user32
        changed = False

        style = _get_window_style(top)
        if style:
            want = (style | WS_SYSMENU | WS_THICKFRAME | WS_CAPTION) \
                & ~(WS_MINIMIZEBOX | WS_MAXIMIZEBOX)
            if want != style:
                _set_window_style(top, want)
                changed = True

        ex_style = _get_window_ex_style(top)
        if ex_style & (WS_EX_TOOLWINDOW | WS_EX_APPWINDOW):
            _set_window_ex_style(
                top, ex_style & ~(WS_EX_TOOLWINDOW | WS_EX_APPWINDOW))
            changed = True

        owner_hwnd = get_native_hwnd(owner) if owner is not None else 0
        if owner_hwnd:
            user32.SetWindowLongPtrW.restype = ctypes.c_ssize_t
            user32.SetWindowLongPtrW.argtypes = [
                wintypes.HWND, ctypes.c_int, ctypes.c_ssize_t]
            user32.SetWindowLongPtrW(
                wintypes.HWND(top), GWLP_HWNDPARENT,
                ctypes.c_ssize_t(owner_hwnd))

        if changed:
            SWP_NOMOVE, SWP_NOSIZE, SWP_NOZORDER = 0x0002, 0x0001, 0x0004
            SWP_FRAMECHANGED, SWP_NOACTIVATE = 0x0020, 0x0010
            user32.SetWindowPos(
                wintypes.HWND(top), None, 0, 0, 0, 0,
                SWP_NOMOVE | SWP_NOSIZE | SWP_NOZORDER |
                SWP_FRAMECHANGED | SWP_NOACTIVATE)
        return True
    except Exception as e:
        print(f"设置子窗口外观失败：{e}")
        return False


def bind_child_window_frame(window, owner=None):
    """窗口每次显示时校正一次标题栏 / 任务栏样式（防止系统改回去）。"""
    def _on_map(event=None):
        apply_child_window_frame(window, owner)
    try:
        window.bind("<Map>", _on_map, add=True)
    except Exception:
        pass


def apply_widget_font(window, font):
    """
    把窗口里所有 ttk 控件的字号统一调成 font。

    ttk 控件用 style 控制外观，但 Tk 同样允许直接给控件传 -font，
    这样只影响这一个窗口，不会连累主窗口里的下拉框。
    """
    changed = 0
    stack = [window]
    while stack:
        widget = stack.pop()
        try:
            stack.extend(widget.winfo_children())
        except Exception:
            pass
        if isinstance(widget, ttk.Widget):
            try:
                widget.configure(font=font)
                changed += 1
            except Exception:
                pass
    return changed


# 任务栏按钮是在窗口"第一次显示"那一刻注册的：之后再把扩展样式改成工具窗口，
# 已经建出来的按钮不会自己消失（这正是"其它窗口都不显示、主窗口却还在任务栏"的原因）。
# 解决方法是直接调用外壳的 ITaskbarList::DeleteTab 把按钮删掉——不用隐藏/显示，
# 因此不会有任何闪烁。COM 调不通时才退回"隐藏+显示"的老办法。
CLSID_TASKBAR_LIST = "56FDF344-FD6D-11d0-958A-006097C9A090"
IID_ITASKBAR_LIST = "56FDF342-FD6D-11d0-958A-006097C9A090"


def _taskbar_delete_tab(hwnd):
    """让任务栏删掉这个窗口的按钮（ITaskbarList::DeleteTab）。"""
    try:
        ole32 = ctypes.WinDLL("ole32")
    except Exception:
        return False
    try:
        clsid = _guid_from_string(CLSID_TASKBAR_LIST)
        iid = _guid_from_string(IID_ITASKBAR_LIST)
        ptr = ctypes.c_void_p()
        CLSCTX_INPROC_SERVER = 0x1
        hr = ole32.CoCreateInstance(
            ctypes.byref(clsid), None, CLSCTX_INPROC_SERVER,
            ctypes.byref(iid), ctypes.byref(ptr))
        if hr != 0 or not ptr.value:
            return False
        table = ctypes.cast(
            ptr, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
        hr_init = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p)(table[3])
        delete_tab = ctypes.WINFUNCTYPE(
            ctypes.c_long, ctypes.c_void_p, wintypes.HWND)(table[5])
        release = ctypes.WINFUNCTYPE(ctypes.c_ulong, ctypes.c_void_p)(table[2])
        hr_init(ptr)
        delete_tab(ptr, wintypes.HWND(hwnd))
        release(ptr)
        return True
    except Exception:
        return False


def hide_console_window():
    """
    双击 .py 启动时会带一个控制台窗口，它自己会在任务栏上显示成一个按钮。
    这里把它隐藏掉；但如果是和别的控制台（比如从 cmd 里运行）共用，就不动它，
    免得把用户的命令行窗口一起藏起来。
    """
    try:
        kernel32 = ctypes.windll.kernel32
        user32 = ctypes.windll.user32
        hwnd = kernel32.GetConsoleWindow()
        if not hwnd:
            return False
        buf = (wintypes.DWORD * 8)()
        count = kernel32.GetConsoleProcessList(buf, 8)
        if count != 1:
            return False
        user32.ShowWindow(wintypes.HWND(hwnd), 0)
        return True
    except Exception:
        return False


def _refresh_taskbar_registration(hwnd):
    """
    把已经出现在任务栏上的按钮撤掉。

    这里只走 ITaskbarList::DeleteTab 这一条路，绝不再用「隐藏窗口再显示」的
    兜底：那个兜底是在 <Map> 回调里执行的，隐藏会让窗口 Unmap、再显示又触发
    <Map>，于是变成一秒几十次的「隐藏↔显示」死循环 —— 用户看到的就是
    「主窗口看不见、右下角有个黑块一直闪、那块区域的点击还不好使」。
    DeleteTab 不可用时宁可保留任务栏按钮，也绝不碰窗口的可见性。
    """
    return _taskbar_delete_tab(hwnd)


def hide_from_taskbar(window):
    """
    把窗口标记成工具窗口，使其不出现在任务栏 / Alt-Tab 列表里。
    主窗口（无边框）和它的所有子窗口都适用。
    """
    try:
        window.update_idletasks()
        hwnd = window.winfo_id()
        if not hwnd:
            return False
        # winfo_id() 指向的是 Tk 内部子窗口，真正的顶层是它最外层的祖先。
        # 不能用 GetParent：对设过 transient 的窗口 GetParent 返回的是 owner，
        # 那样样式会打到父窗口身上。
        GA_ROOT = 2
        root_hwnd = ctypes.windll.user32.GetAncestor(
            wintypes.HWND(hwnd), GA_ROOT)
        if root_hwnd:
            hwnd = root_hwnd
        style = _get_window_ex_style(hwnd)
        if style == 0:
            return False
        new_style = (style | WS_EX_TOOLWINDOW) & ~WS_EX_APPWINDOW
        if new_style != style:
            _set_window_ex_style(hwnd, new_style)
            # 让改动立即生效
            SWP_NOMOVE, SWP_NOSIZE, SWP_NOZORDER = 0x0002, 0x0001, 0x0004
            SWP_FRAMECHANGED, SWP_NOACTIVATE = 0x0020, 0x0010
            ctypes.windll.user32.SetWindowPos(
                wintypes.HWND(hwnd), None, 0, 0, 0, 0,
                SWP_NOMOVE | SWP_NOSIZE | SWP_NOZORDER |
                SWP_FRAMECHANGED | SWP_NOACTIVATE)
        # 不管样式这次有没有改动，都让任务栏把这个窗口的按钮撤掉：
        # 样式已经是工具窗口、按钮却还留在任务栏上的情况确实会出现（启动瞬间注册的），
        # DeleteTab 是幂等的，重复调用没有副作用，也不会闪烁。
        _refresh_taskbar_registration(hwnd)
        _TASKBAR_FIXED.add(hwnd)
        return True
    except Exception as e:
        print(f"隐藏任务栏图标失败：{e}")
        return False


def bind_taskbar_fix(window):
    """窗口每次显示时都校正一次任务栏样式。"""
    def _on_map(event):
        # 延后到空闲时再处理：Tk 在改边框 / 应用透明度时会重建顶层 wrapper，
        # 在 <Map> 回调里立刻取 HWND 可能拿到马上要被销毁的那一个。
        try:
            window.after_idle(lambda: hide_from_taskbar(window))
        except Exception:
            hide_from_taskbar(window)
    try:
        window.bind("<Map>", _on_map, add=True)
    except Exception:
        pass


# ---------------------------------------------------------------- 分辨率适配
# ---------------------------------------------------------------- 尺寸缩放
# 设计基准：1920x1080 物理分辨率 + 150% 系统缩放（144 DPI）。
# 所有窗口尺寸、间距都是在这套配置下一点点调出来的，
# 因此在同样的配置下缩放系数必须严格等于 1.0，界面与调校时完全一致。
#
# 旧实现的两个错误（都会让窗口"偏大 + 右下角一大片空白"）：
#   1) 用"分辨率 / 1536x864"当系数，1080P@150% 算出 1.25，
#      窗口被放大 25%，而文字并没有跟着变 -> 多出来的就是那块空白。
#   2) 字号已由 Tk 按 DPI 放大过一次（tk scaling = DPI/72），
#      ui_font 又乘了一次系数 -> 文字被放大两次，排版被撑开。
#
# 现在的规则：
#   * 像素尺寸跟随 DPI（文字真变大才跟着大），分辨率不参与放大；
#   * 屏幕放不下时才等比缩小（1024x768 的老投影）；
#   * 字号只跟随"缩小"系数，绝不重复计算 DPI。
BASE_SCREEN_WIDTH = 1920       # 基准物理宽度（拿不到屏幕时兜底用）
BASE_SCREEN_HEIGHT = 1080      # 基准物理高度
BASE_WINDOW_WIDTH = 1000       # 最大的子窗口（工具箱）设计宽度
BASE_WINDOW_HEIGHT = 960       # 最大的子窗口（工具箱）设计高度
REFERENCE_DPI = 144.0          # 基准 DPI（150% 缩放）
FALLBACK_DPI = 96.0
UI_SCALE_MIN = 0.55            # 1024x768 也要塞得下
UI_SCALE_MAX = 1.35            # 200% 缩放大屏的上限

_ui_scale_cache = None
_ui_fit_cache = None
_ui_dpi_cache = None


def get_screen_dpi():
    """当前屏幕 DPI；拿不到时回退到系统 DPI，再不行用 96。"""
    global _ui_dpi_cache
    if _ui_dpi_cache is not None:
        return _ui_dpi_cache
    dpi = 0.0
    try:
        root = _main_root if _main_root is not None else tk._default_root
        if root is not None:
            dpi = float(root.winfo_fpixels("1i"))
    except Exception:
        dpi = 0.0
    if not (72.0 <= dpi <= 480.0):
        try:
            dpi = float(ctypes.windll.user32.GetDpiForSystem())
        except Exception:
            dpi = FALLBACK_DPI
    if not (72.0 <= dpi <= 480.0):
        dpi = FALLBACK_DPI
    # winfo_fpixels 会给出 143.858 这种带误差的值，取整后才是 Windows 声明的 DPI
    dpi = float(round(dpi))
    _ui_dpi_cache = dpi
    return dpi


def get_ui_scale(force=False):
    """
    返回像素尺寸的缩放系数（窗口、间距、控件像素值都用它）。

    系数 = DPI 比例 x 屏幕容纳比例：
      DPI 比例 = 当前 DPI / 144，1080P@150% 下正好 1.0；
      容纳比例 = 屏幕能否装下最大的窗口（工具箱 1000x960），只用来"缩"。
    """
    global _ui_scale_cache, _ui_fit_cache
    if _ui_scale_cache is not None and not force:
        return _ui_scale_cache

    dpi_ratio = get_screen_dpi() / REFERENCE_DPI

    fit = 1.0
    try:
        root = _main_root if _main_root is not None else tk._default_root
        if root is not None:
            screen_w = int(root.winfo_screenwidth())
            screen_h = int(root.winfo_screenheight())
            if screen_w > 0 and screen_h > 0:
                fit = min(1.0,
                          screen_w / (BASE_WINDOW_WIDTH * dpi_ratio),
                          screen_h / (BASE_WINDOW_HEIGHT * dpi_ratio))
    except Exception:
        fit = 1.0

    scale = dpi_ratio * fit
    if scale < UI_SCALE_MIN:
        scale = UI_SCALE_MIN
    if scale > UI_SCALE_MAX:
        scale = UI_SCALE_MAX

    _ui_fit_cache = fit
    _ui_scale_cache = scale
    return scale


def get_font_scale():
    """字号缩放系数：只反映"屏幕太小被迫缩小"，不重复计算 DPI。"""
    get_ui_scale()
    return _ui_fit_cache if _ui_fit_cache else 1.0


def ui_px(value):
    """把设计尺寸换算成当前屏幕的像素值（至少 1px）。"""
    return max(1, int(round(value * get_ui_scale())))


def ui_font(size):
    """把设计字号换算成当前字号；Tk 已按 DPI 放大 pt，这里只处理缩小。"""
    return max(8, int(round(size * get_font_scale())))


def get_screen_size(window=None):
    """取屏幕宽高（物理像素），优先用可用的窗口，其次用 Tk 默认 root。"""
    for candidate in (window, _main_root, tk._default_root):
        try:
            if candidate is not None:
                w = candidate.winfo_screenwidth()
                h = candidate.winfo_screenheight()
                if w > 0 and h > 0:
                    return w, h
        except Exception:
            continue
    return BASE_SCREEN_WIDTH, BASE_SCREEN_HEIGHT


# ---------------------------------------------------------------- 窗口位置
# 设置项「窗口位置」的 7 个档位 -> 主窗口锚点
# 7 = 右下角再往左挪，给希沃管家助手留位置
POSITION_PRESETS = {
    "1": ("left", "top"),
    "2": ("center", "top"),
    "3": ("right", "top"),
    "4": ("left", "bottom"),
    "5": ("center", "bottom"),
    "6": ("right", "bottom"),
    "7": ("right", "bottom"),
}
POSITION_RESERVED_SLOTS = 2            # 档位 7 在右侧预留几个窗口宽
# 档位 7 会把这几个"位置"整块留给管家助手，本软件显示在最左边那一格

# 主窗口与屏幕边缘的默认留白（设计像素）
WINDOW_MARGIN_X = 50      # 左右留白
WINDOW_MARGIN_Y = 100     # 下方留白：要给任务栏让位
WINDOW_MARGIN_Y_TOP = 50  # 上方留白：屏幕顶上没有任务栏，留白和左右一致


def parse_offset_setting(raw):
    """解析「位置偏移」设置，返回 (x, y)，非法时返回 (0, 0)。"""
    try:
        if raw is None:
            return 0, 0
        text = str(raw).strip()
        if text.startswith("【") and text.endswith("】"):
            text = text[1:-1]
        parts = text.replace("，", ",").split(",")
        if len(parts) < 2:
            return 0, 0
        return int(float(parts[0].strip())), int(float(parts[1].strip()))
    except Exception:
        return 0, 0


def compute_window_position(win_w, win_h, screen_w=None, screen_h=None,
                            position_code=None, offset=None):
    """
    按「窗口位置」+「位置偏移」算出窗口左上角坐标，并保证窗口留在屏幕内。

    位置偏移以所选档位为原点，向右为 +x、向下为 +y。
    """
    if screen_w is None or screen_h is None:
        screen_w, screen_h = get_screen_size()

    if position_code is None:
        position_code = read_setting_value("窗口位置")
    position_code = (str(position_code).strip() if position_code else "6")
    anchor_x, anchor_y = POSITION_PRESETS.get(position_code, ("right", "bottom"))

    if offset is None:
        offset = parse_offset_setting(read_setting_value("位置偏移"))
    off_x, off_y = offset


    margin_x = ui_px(WINDOW_MARGIN_X)
    margin_y = ui_px(WINDOW_MARGIN_Y)
    margin_top = ui_px(WINDOW_MARGIN_Y_TOP)

    if anchor_x == "left":
        x = margin_x
    elif anchor_x == "center":
        x = (screen_w - win_w) // 2
    else:
        x = screen_w - win_w - margin_x

    if position_code == "7":
        # 右边整块留给管家助手（POSITION_RESERVED_SLOTS 个窗口宽），
        # 本软件显示在这块位置的最左边那一格
        x = screen_w - margin_x - win_w * POSITION_RESERVED_SLOTS

    if anchor_y == "top":
        # 屏幕上方没有任务栏，不需要像下方那样让位
        y = margin_top
    else:
        y = screen_h - win_h - margin_y

    x += off_x
    y += off_y

    # 兜底：不让窗口跑到屏幕外（留 8px 可以抓回来）
    keep = ui_px(8)
    if x + win_w > screen_w + keep:
        x = screen_w + keep - win_w
    if y + win_h > screen_h + keep:
        y = screen_h + keep - win_h
    if x < -keep:
        x = -keep
    if y < -keep:
        y = -keep
    return int(x), int(y)


def apply_window_position(window, win_w, win_h):
    """把算好的位置应用到窗口。"""
    try:
        x, y = compute_window_position(win_w, win_h)
        window.geometry(f"{win_w}x{win_h}+{x}+{y}")
        return x, y
    except Exception as e:
        print(f"设置窗口位置失败：{e}")
        return None


def place_toplevel(window, design_w, design_h, align="bottom-right",
                   parent=None, screen_margin=0):
    """
    统一给子窗口（工具箱 / 设置 / 电源选项等）设置尺寸与位置。

    align:
      'bottom-right' 与主窗口右下对齐（工具箱、设置沿用原有观感）
      'center-parent' 在父窗口上居中（各种小对话框）
    """
    win_w = ui_px(design_w)
    win_h = ui_px(design_h)
    screen_w, screen_h = get_screen_size(window)

    # 任何情况下不允许超过屏幕可用区域
    win_w = min(win_w, max(320, screen_w - ui_px(20)))
    win_h = min(win_h, max(240, screen_h - ui_px(40)))

    x = y = None
    try:
        if align == "center-parent" and parent is not None:
            parent.update_idletasks()
            x = parent.winfo_x() + (parent.winfo_width() - win_w) // 2
            y = parent.winfo_y() + (parent.winfo_height() - win_h) // 2
        elif parent is not None:
            parent.update_idletasks()
            x = parent.winfo_x() + parent.winfo_width() - win_w
            y = parent.winfo_y() + parent.winfo_height() - win_h
    except Exception:
        x = y = None

    if x is None or y is None:
        x, y = compute_window_position(win_w, win_h, screen_w, screen_h)

    margin = ui_px(screen_margin)
    if x + win_w > screen_w - margin:
        x = screen_w - margin - win_w
    if y + win_h > screen_h - margin:
        y = screen_h - margin - win_h
    if x < 0:
        x = 0
    if y < 0:
        y = 0

    window.geometry(f"{win_w}x{win_h}+{int(x)}+{int(y)}")
    # 子窗口用「普通标题栏 + owner」这套外观，不要 TOOLWINDOW
    bind_child_window_frame(window, parent)
    return win_w, win_h
# ---------------------------------------------------------------- 子窗口
def get_native_hwnd(window):
    """取窗口在 Windows 里最外层的 HWND（Tk 带边框的窗口外面还包了一层容器）。"""
    try:
        hwnd = int(window.winfo_id())
        user32 = ctypes.windll.user32
        user32.GetAncestor.restype = wintypes.HWND
        user32.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
        root_hwnd = user32.GetAncestor(wintypes.HWND(hwnd), 2)   # GA_ROOT
        if root_hwnd:
            return int(root_hwnd)
        return hwnd
    except Exception:
        return 0


def set_window_enabled(hwnd, enabled):
    """开关一个窗口的"可点击"状态（Win32 EnableWindow）。"""
    try:
        user32 = ctypes.windll.user32
        user32.EnableWindow.restype = wintypes.BOOL
        user32.EnableWindow.argtypes = [wintypes.HWND, wintypes.BOOL]
        return bool(user32.EnableWindow(wintypes.HWND(hwnd), bool(enabled)))
    except Exception:
        return False


def activate_child_window(window, owner=None, modal=True):
    """
    统一收拾"新开的子窗口"，做三件事：

    1. 调用 transient() 把它变成 owner 的 owned window——Windows 里归在同一个
       任务栏按钮下，并且永远浮在 owner 上面；
    2. 把键盘焦点抢过来（修打开新窗口后焦点还留在原窗口的问题），
       顺手临时置顶一下再取消，免得被原窗口盖住；
    3. modal=True 时把 owner 在系统层面禁用（EnableWindow），这样点后面的窗口
       会被系统拦下，并出现"闪一下 + 叮一声"的提示（和原生模态对话框一致），
       子窗口关闭时自动恢复。这些窗口都是非阻塞的，不用 wait_window。
    """
    if owner is None:
        master = getattr(window, "master", None)
        if isinstance(master, (tk.Tk, tk.Toplevel)):
            owner = master
        else:
            owner = _main_root

    try:
        window.update_idletasks()
    except Exception:
        pass

    if owner is not None and owner is not window:
        try:
            window.transient(owner)
        except Exception:
            pass

    # 先把标题栏 / owner 摆好：此时窗口还没显示，改样式不会闪
    apply_child_window_frame(window, owner)

    try:
        window.deiconify()
        window.lift()
        window.focus_force()
    except Exception:
        pass

    # 映射之后再校正一次，个别情况下 Windows 会在显示时换回自己的样式
    apply_child_window_frame(window, owner)

    if modal and owner is not None and owner is not window:
        owner_hwnd = get_native_hwnd(owner)
        if owner_hwnd:
            set_window_enabled(owner_hwnd, False)

            def _restore_owner(event=None, _hwnd=owner_hwnd):
                if event is not None and getattr(event, "widget", None) is not window:
                    return
                set_window_enabled(_hwnd, True)
                try:
                    if owner.winfo_exists():
                        owner.lift()
                        owner.focus_force()
                except Exception:
                    pass

            try:
                window.bind("<Destroy>", _restore_owner, add="+")
            except Exception:
                pass
    return window


def ensure_window_visible(window, topmost_ms=400):
    """
    兜底：确认窗口真的显示出来了。

    如果因为样式处理、任务栏处理等任何原因，窗口处于「隐藏着但 HWND 还在」
    的状态，用户看到的就是「窗口不见了、那块区域还点不动」。这里直接
    ShowWindow + SetWindowPos(SWP_SHOWWINDOW) 把它拉回来，并短暂置顶一次，
    确保用户能看见。
    """
    try:
        hwnd = get_native_hwnd(window)
        if not hwnd:
            return False
        user32 = ctypes.windll.user32
        SW_SHOW = 5
        if not user32.IsWindowVisible(wintypes.HWND(hwnd)):
            user32.ShowWindow(wintypes.HWND(hwnd), SW_SHOW)
        SWP_NOMOVE, SWP_NOSIZE, SWP_SHOWWINDOW = 0x0002, 0x0001, 0x0040
        user32.SetWindowPos(
            wintypes.HWND(hwnd), None, 0, 0, 0, 0,
            SWP_NOMOVE | SWP_NOSIZE | SWP_SHOWWINDOW)
        try:
            window.lift()
            if topmost_ms:
                window.attributes("-topmost", True)
                window.after(topmost_ms,
                             lambda: window.attributes("-topmost", False))
        except Exception:
            pass
        return True
    except Exception as error:
        print(f"确保窗口可见失败：{error}")
        return False


def set_window_alpha(window, alpha_percent):
    """设置窗口透明度，alpha_percent 为 0-100 整数"""
    try:
        # 下限留 10%：万一配置里出现 0，「完全透明」会让窗口看不见但仍然吃点击
        alpha_float = max(0.1, min(1.0, alpha_percent / 100.0))
        window.attributes('-alpha', alpha_float)
        # Tk 应用透明度时会重建顶层窗口的 wrapper，样式（工具窗口、owner）会丢，
        # 这里重新套一遍，免得窗口又出现在任务栏上。
        try:
            hide_from_taskbar(window)
        except Exception:
            pass
    except Exception as e:
        print(f"设置透明度失败: {e}")

def refresh_window_alpha():
    """当设置文件中不透明度数值变化后，重新应用当前透明度（需要在主窗口存在时调用）"""
    global _main_root
    if not _main_root or not _main_root.winfo_exists():
        return
    try:
        auto_alpha = read_setting_value("是否自动调整不透明度（推荐）") == "1"
        normal_alpha_str = read_setting_value("正常的不透明度")
        inactive_alpha_str = read_setting_value("设置的不透明度")
        normal_alpha = int(normal_alpha_str.strip('【%】')) if normal_alpha_str else 80
        inactive_alpha = int(inactive_alpha_str.strip('【%】')) if inactive_alpha_str else 50
    except:
        normal_alpha = 80
        inactive_alpha = 50

    if not auto_alpha:
        set_window_alpha(_main_root, normal_alpha)
        return

    # 自动调整模式下，根据当前鼠标状态决定透明度
    if hasattr(_main_root, 'auto_alpha'):
        _main_root.auto_alpha['normal'] = normal_alpha
        _main_root.auto_alpha['inactive'] = inactive_alpha
        # 重新触发状态检查（强制刷新）
        if _main_root.auto_alpha.get('mouse_in_window', False):
            # 在窗口内：重置计时器并恢复正常
            if _main_root.auto_alpha.get('mouse_still_timer'):
                _main_root.after_cancel(_main_root.auto_alpha['mouse_still_timer'])
            set_window_alpha(_main_root, normal_alpha)
            _main_root.auto_alpha['mouse_still_timer'] = _main_root.after(10000, lambda: set_window_alpha(_main_root, inactive_alpha) if _main_root.auto_alpha.get('mouse_in_window', False) else None)
        else:
            set_window_alpha(_main_root, inactive_alpha)

def init_window_alpha(root):
    """初始化窗口透明度，并根据设置启动鼠标跟踪"""
    global _main_root
    _main_root = root
    
    auto_alpha = read_setting_value("是否自动调整不透明度（推荐）") == "1"
    normal_alpha_str = read_setting_value("正常的不透明度")
    inactive_alpha_str = read_setting_value("设置的不透明度")
    
    try:
        normal_alpha = int(normal_alpha_str.strip('【%】'))
    except:
        normal_alpha = 80
    try:
        inactive_alpha = int(inactive_alpha_str.strip('【%】'))
    except:
        inactive_alpha = 50
    
    if not auto_alpha:
        set_window_alpha(root, normal_alpha)
        return
    
    # 自动调整模式：启动鼠标跟踪
    root.auto_alpha = {
        'enabled': True,
        'normal': normal_alpha,
        'inactive': inactive_alpha,
        'mouse_in_window': False,
        'mouse_still_timer': None,
        'last_mouse_pos': None,
        'last_check_time': None
    }
    
    def poll_mouse():
        """轮询鼠标位置（每200ms），检查移入/移出和移动"""
        if not root.winfo_exists():
            return
        if not root.auto_alpha.get('enabled', False):
            root.after(200, poll_mouse)
            return
        
        try:
            x = root.winfo_pointerx()
            y = root.winfo_pointery()
            root.update_idletasks()
            win_x = root.winfo_x()
            win_y = root.winfo_y()
            win_w = root.winfo_width()
            win_h = root.winfo_height()
        except:
            root.after(200, poll_mouse)
            return
        
        in_window = (win_x <= x <= win_x + win_w and win_y <= y <= win_y + win_h)
        
        # 鼠标状态发生变化（移入/移出）
        if in_window != root.auto_alpha['mouse_in_window']:
            root.auto_alpha['mouse_in_window'] = in_window
            if in_window:
                # 移入窗口：取消之前的计时器，设置为正常不透明度，启动10秒后变淡的计时器
                if root.auto_alpha.get('mouse_still_timer'):
                    root.after_cancel(root.auto_alpha['mouse_still_timer'])
                set_window_alpha(root, root.auto_alpha['normal'])
                root.auto_alpha['mouse_still_timer'] = root.after(10000, lambda: set_window_alpha(root, root.auto_alpha['inactive']) if root.auto_alpha.get('mouse_in_window', False) else None)
            else:
                # 移出窗口：取消计时器，设置为低透明度
                if root.auto_alpha.get('mouse_still_timer'):
                    root.after_cancel(root.auto_alpha['mouse_still_timer'])
                    root.auto_alpha['mouse_still_timer'] = None
                set_window_alpha(root, root.auto_alpha['inactive'])
        elif in_window:
            # 在窗口内，检查鼠标是否移动
            current_pos = (x, y)
            last_pos = root.auto_alpha.get('last_mouse_pos')
            if current_pos != last_pos:
                # 移动了，重置计时器并恢复为正常不透明度
                if root.auto_alpha.get('mouse_still_timer'):
                    root.after_cancel(root.auto_alpha['mouse_still_timer'])
                set_window_alpha(root, root.auto_alpha['normal'])
                root.auto_alpha['mouse_still_timer'] = root.after(10000, lambda: set_window_alpha(root, root.auto_alpha['inactive']) if root.auto_alpha.get('mouse_in_window', False) else None)
            root.auto_alpha['last_mouse_pos'] = current_pos
        
        # 继续轮询
        root.after(200, poll_mouse)
    
    root.after(200, poll_mouse)

def get_removable_drives():
    drives = []
    kernel32 = ctypes.WinDLL('kernel32', use_last_error=True)
    for letter in string.ascii_uppercase:
        drive = f"{letter}:\\"
        if kernel32.GetDriveTypeW(drive) == 2 and os.path.exists(drive):
            volume_name = ctypes.create_unicode_buffer(wintypes.MAX_PATH + 1)
            if kernel32.GetVolumeInformationW(
                ctypes.c_wchar_p(drive),
                volume_name,
                ctypes.sizeof(volume_name),
                None, None, None, None, 0):
                drives.append(f"{letter}: {volume_name.value}")
            else:
                drives.append(f"{letter}:")
    return drives

def is_admin():
    try:
        return ctypes.windll.shell32.IsUserAnAdmin()
    except:
        return False

def safe_eject(drive_letter):
    """
    稳定弹出U盘，使用 Windows 底层 API。

    与旧版的区别：每一步 DeviceIoControl 的返回值都会被检查，
    任何一步失败都立即关闭句柄并回报真实原因，不再出现
    「锁定失败却提示弹出成功」的假成功。
    """
    kernel32 = ctypes.WinDLL('kernel32', use_last_error=True)

    GENERIC_READ = 0x80000000
    GENERIC_WRITE = 0x40000000
    FILE_SHARE_READ = 0x1
    FILE_SHARE_WRITE = 0x2
    OPEN_EXISTING = 3
    INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value

    kernel32.CreateFileW.restype = wintypes.HANDLE
    kernel32.CreateFileW.argtypes = [
        wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
        wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    kernel32.DeviceIoControl.restype = wintypes.BOOL
    kernel32.DeviceIoControl.argtypes = [
        wintypes.HANDLE, wintypes.DWORD, wintypes.LPVOID, wintypes.DWORD,
        wintypes.LPVOID, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD),
        wintypes.LPVOID]
    kernel32.CloseHandle.restype = wintypes.BOOL
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]

    handle = None
    try:
        drive_path = f"\\\\.\\{drive_letter}:"
        handle = kernel32.CreateFileW(
            drive_path,
            GENERIC_READ | GENERIC_WRITE,
            FILE_SHARE_READ | FILE_SHARE_WRITE,
            None,
            OPEN_EXISTING,
            0,
            None
        )

        if handle is None or handle == INVALID_HANDLE_VALUE:
            return False, "无法打开U盘（可能被占用，请关闭正在使用U盘的程序后重试）"

        bytes_returned = wintypes.DWORD(0)

        steps = [
            (FSCTL_LOCK_VOLUME, "锁定U盘失败（可能仍有程序在读写U盘）"),
            (FSCTL_DISMOUNT_VOLUME, "卸载U盘卷失败"),
            (IOCTL_STORAGE_EJECT_MEDIA, "弹出U盘失败（设备可能不支持弹出）"),
        ]

        for ioctl, fail_message in steps:
            ok = kernel32.DeviceIoControl(
                handle,
                ioctl,
                None, 0,
                None, 0,
                ctypes.byref(bytes_returned),
                None
            )
            if not ok:
                err = ctypes.get_last_error()
                return False, f"{fail_message}（错误码 {err}）"

        return True, "U盘已安全弹出"
    except Exception as e:
        return False, str(e)
    finally:
        if handle is not None and handle != INVALID_HANDLE_VALUE:
            try:
                kernel32.CloseHandle(handle)
            except Exception:
                pass

def drive_exists(drive_letter):
    return os.path.exists(f"{drive_letter}:\\")  # 检查盘符是否还存在

def show_windows_notification(title, message, success=True):
    """
    使用 winotify 显示 Windows 通知，并播放系统通知提示音
    success=True 使用 right.ico
    success=False 使用 wrong.ico
    """

    try:
        icon_file = "right.ico" if success else "wrong.ico"
        icon_path = get_icon_path(icon_file)

        toast = Notification(
            app_id="一体机U盘小助手",
            title=title,
            msg=message,
            icon=icon_path
        )

        # 系统默认通知提示音
        toast.set_audio(audio.Default, loop=False)

        toast.show()

    except Exception as e:
        print(f"通知显示失败：{str(e)}")
        
# 电源操作统一走这里：直接执行系统命令，后台静默运行。
# 不用 shell=True（那会起 cmd.exe，可能闪一下窗口），也不用 VBS 脚本。
POWER_COMMANDS = {
    "shutdown": ["shutdown.exe", "/s", "/t", "0"],
    "force_shutdown": ["shutdown.exe", "/s", "/f", "/t", "0"],
    "restart": ["shutdown.exe", "/r", "/t", "0"],
    "sleep": ["rundll32.exe", "powrprof.dll,SetSuspendState", "0", "1", "0"],
    "hibernate": ["shutdown.exe", "/h"],
    "lock": ["rundll32.exe", "user32.dll,LockWorkStation"],
    "cancel_shutdown": ["shutdown.exe", "/a"],
}


def run_silent_command(command):
    """后台静默执行系统命令（不弹窗、不抢焦点、不阻塞界面）。"""
    try:
        if isinstance(command, str):
            command = command.split()
        subprocess.Popen(
            command,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=subprocess.CREATE_NO_WINDOW,
            close_fds=True,
        )
        return True
    except Exception as e:
        print(f"静默执行命令失败：{e}")
        return False


def run_hidden_command(command):
    """兼容旧调用名：等同于 run_silent_command。"""
    return run_silent_command(command)


def run_power_action(action):
    """执行一个电源操作（直接调用系统命令，不走 VBS）。"""
    if action == "slide_shutdown":
        exe = r"C:\Windows\System32\SlideToShutDown.exe"
        if os.path.exists(exe):
            try:
                os.startfile(exe)
                return True
            except Exception as e:
                print(f"滑动关机启动失败：{e}")
        return run_silent_command(POWER_COMMANDS["shutdown"])
    args = POWER_COMMANDS.get(action)
    if not args:
        print(f"未知的电源操作：{action}")
        return False
    return run_silent_command(args)

# ---------- 触摸键盘（请系统自己弹，不额外启动任何键盘程序） ----------
#
# 说明：Tk 的输入框是自绘的，Windows 看不到"这是一个文本框"，
# 所以手指点上去系统不会自动弹触摸键盘。这里改成主动调用任务栏
# 那个键盘按钮所用的同一个系统接口（ITipInvocation::Toggle），
# 由系统的触摸键盘服务把键盘弹出来——不启动 osk.exe / TabTip.exe。

_TOUCH_MESSAGE_SIGNATURE = 0xFF515700
_TOUCH_KEYBOARD_CLSID = "4CE576FA-83DC-4F88-951C-9D0782B4E376"
_TOUCH_KEYBOARD_IID = "37C994E7-432B-4834-A2F7-DCE1F13B834B"

_tip_invocation = None
try:
    ole32 = ctypes.WinDLL("ole32")
except Exception:
    ole32 = None


class _GUID(ctypes.Structure):
    _fields_ = [("Data1", ctypes.c_ulong),
                ("Data2", ctypes.c_ushort),
                ("Data3", ctypes.c_ushort),
                ("Data4", ctypes.c_ubyte * 8)]


def _guid_from_string(value):
    """把 "xxxxxxxx-xxxx-xxxx-xxxx-xxxxxxxxxxxx" 转成 GUID 结构体。"""
    import uuid

    parsed = uuid.UUID(value)
    guid = _GUID()
    guid.Data1 = parsed.time_low
    guid.Data2 = parsed.time_mid
    guid.Data3 = parsed.time_hi_version
    for index, byte in enumerate(parsed.bytes[8:]):
        guid.Data4[index] = byte
    return guid


def _get_tip_invocation():
    """取系统触摸键盘的 ITipInvocation 接口，失败返回 None。"""
    global _tip_invocation

    if _tip_invocation is not None:
        return _tip_invocation
    if ole32 is None:
        return None
    try:
        ole32.CoInitializeEx.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
        ole32.CoInitializeEx.restype = ctypes.c_long
        ole32.CoInitializeEx(None, 0x2)  # COINIT_APARTMENTTHREADED
    except Exception:
        pass
    try:
        clsid = _guid_from_string(_TOUCH_KEYBOARD_CLSID)
        iid = _guid_from_string(_TOUCH_KEYBOARD_IID)
        ole32.CoCreateInstance.argtypes = [ctypes.POINTER(_GUID), ctypes.c_void_p,
                                           ctypes.c_ulong, ctypes.POINTER(_GUID),
                                           ctypes.POINTER(ctypes.c_void_p)]
        ole32.CoCreateInstance.restype = ctypes.c_long
        instance = ctypes.c_void_p()
        # CLSCTX_INPROC_HANDLER(0x2) | CLSCTX_LOCAL_SERVER(0x4)
        result = ole32.CoCreateInstance(ctypes.byref(clsid), None, 0x6,
                                        ctypes.byref(iid),
                                        ctypes.byref(instance))
        if result != 0 or not instance.value:
            return None
        _tip_invocation = instance
        return instance
    except Exception as error:
        print(f"获取触摸键盘接口失败：{error}")
        return None


def is_touch_input():
    """当前这条鼠标消息是不是手指/触控笔点出来的。"""
    try:
        extra = ctypes.windll.user32.GetMessageExtraInfo()
    except Exception:
        return False
    return (ctypes.c_ulonglong(extra).value & 0xFFFFFF00) == _TOUCH_MESSAGE_SIGNATURE


def _touch_keyboard_window():
    """找到系统触摸键盘的窗口（老版 IPTip 和 Win11 的输入宿主都算）。"""
    user32 = ctypes.windll.user32
    user32.FindWindowW.restype = wintypes.HWND
    hwnd = user32.FindWindowW("IPTip_Main_Window", None)
    if hwnd and user32.IsWindowVisible(hwnd):
        return hwnd

    found = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def visit(hwnd_visit, _lparam):
        if not user32.IsWindowVisible(hwnd_visit):
            return True
        length = user32.GetWindowTextLengthW(hwnd_visit)
        if length <= 0:
            return True
        title = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd_visit, title, length + 1)
        if "Text Input Application" in title.value:
            found.append(hwnd_visit)
            return False
        return True

    user32.EnumWindows(visit, 0)
    return found[0] if found else None


def is_touch_keyboard_visible():
    """系统触摸键盘现在是不是已经弹出来了。"""
    try:
        return _touch_keyboard_window() is not None
    except Exception:
        return False


def toggle_touch_keyboard():
    """请系统切换触摸键盘（和任务栏那个键盘按钮是同一个接口）。"""
    pane = _get_tip_invocation()
    if not pane:
        return False
    try:
        vtable = ctypes.cast(pane,
                             ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
        prototype = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, wintypes.HWND)
        toggle = prototype(vtable[3])
        user32 = ctypes.windll.user32
        user32.GetDesktopWindow.restype = wintypes.HWND
        toggle(pane, user32.GetDesktopWindow())
        return True
    except Exception as error:
        print(f"弹出触摸键盘失败：{error}")
        return False


_touch_keyboard_asked_at = 0.0


def show_touch_keyboard():
    """只负责让键盘弹出来：已经开着就不再动它。"""
    global _touch_keyboard_asked_at

    if is_touch_keyboard_visible():
        return True
    # 一秒内不要重复请求：连点几下输入框不应该把键盘又关掉
    now = time.monotonic()
    if now - _touch_keyboard_asked_at < 1.0:
        return False
    _touch_keyboard_asked_at = now
    return toggle_touch_keyboard()


def _canvas_region_height(canvas):
    """滚动画布的内容总高度（像素）；取不到就返回 0。"""
    try:
        parts = str(canvas.cget("scrollregion")).split()
        if len(parts) == 4:
            return max(float(parts[3]) - float(parts[1]), 0.0)
    except Exception:
        pass
    return 0.0


def _canvas_offset(canvas):
    """视图顶端在内容里的像素位置（内容顶端 = 0）。"""
    region_h = _canvas_region_height(canvas)
    try:
        return canvas.yview()[0] * region_h
    except Exception:
        return 0.0


def _canvas_set_offset(canvas, offset):
    """把视图顶端移到 offset 像素处；越界自动夹到两端，返回真正生效的位置。"""
    region_h = _canvas_region_height(canvas)
    if region_h <= 0:
        return 0.0
    try:
        if not canvas.winfo_exists():
            return 0.0
        limit = max(region_h - max(canvas.winfo_height(), 1), 0.0)
        target = min(max(float(offset), 0.0), limit)
        canvas.yview_moveto(target / region_h)
        return target
    except Exception:
        return 0.0


def _canvas_scroll_pixels(canvas, dy):
    """向下（dy>0）或向上（dy<0）移动视图；已经在两端就不动。"""
    if not dy:
        return False
    current = _canvas_offset(canvas)
    target = _canvas_set_offset(canvas, current + dy)
    return abs(target - current) > 0.01


def _canvas_scroll_command(canvas, *args):
    """滚动条发来的 moveto / scroll，统一按像素夹紧，避免越过两端。"""
    if not args:
        return
    try:
        if not canvas.winfo_exists():
            return
    except Exception:
        return

    if args[0] == "moveto":
        try:
            fraction = float(args[1])
        except (IndexError, TypeError, ValueError):
            return
        region_h = _canvas_region_height(canvas)
        if region_h <= 0:
            return
        _canvas_set_offset(canvas, fraction * region_h)
        return

    if args[0] == "scroll":
        try:
            amount = float(args[1])
        except (IndexError, TypeError, ValueError):
            return
        what = args[2] if len(args) > 2 else "units"
        if what == "pages":
            step = max(canvas.winfo_height(), 1) * 0.9
        else:
            step = 20.0
        _canvas_scroll_pixels(canvas, amount * step)


def _canvas_on_wheel(canvas, event):
    """滚轮：一格 3 行、一行 20 像素；触控板的零碎 delta 也照比例处理。"""
    delta = getattr(event, "delta", 0) or 0
    if not delta:
        return "break"
    _canvas_scroll_pixels(canvas, -delta / 120.0 * 60)
    return "break"


# 这些控件自己有拖动/点击行为，不接管它们的上下滑动
_TOUCH_SCROLL_SKIP = (
    tk.Button, tk.Checkbutton, tk.Radiobutton, tk.Entry, tk.Spinbox,
    tk.Scrollbar, tk.Text, tk.Listbox, tk.Canvas,
    ttk.Button, ttk.Checkbutton, ttk.Radiobutton, ttk.Entry, ttk.Spinbox,
    ttk.Combobox, ttk.Scrollbar,
)

# 按在这些控件上时完全不看成"滑动"：它们本身要被按下拖动
# （滑块、文本选择、列表/树拖动、滚动条自己）
_TOUCH_PRESS_SKIP = (
    tk.Scale, tk.Scrollbar, tk.Text, tk.Listbox,
    ttk.Scale, ttk.Scrollbar, ttk.Treeview,
)


def enable_touch_scroll(canvas, content=None):
    """让画布支持手指/鼠标按住拖动来滚动，松手后有惯性（类似文件夹里的滑动）。

    绑定挂在整窗（toplevel）上，而不是逐个控件：这样手指按在按钮、标签、
    输入框上往下拖也能滚动。真正拖起来之后用 grab 把事件接到画布上，
    原来那个按钮就收不到「松开」消息，所以不会被误触发。
    """
    state = {
        "active": False,        # 这次按下归不归本画布管
        "scrolling": False,     # 是否已超过阈值、开始拖动滚动
        "start_offset": 0.0,
        "press_y": 0,
        "last_y": 0,
        "last_time": 0.0,
        "velocity": 0.0,
        "after_id": None,
        "grabbed": False,
    }
    threshold = max(6, ui_px(6))

    def cancel_inertia():
        if state["after_id"] is not None:
            try:
                canvas.after_cancel(state["after_id"])
            except Exception:
                pass
            state["after_id"] = None

    def belongs_to_canvas(widget):
        """判断按下的控件是不是在本画布（或它的内容）里。"""
        node = widget
        while node is not None:
            if node is canvas:
                return True
            node = getattr(node, "master", None)
        return False

    def release_grab():
        if state["grabbed"]:
            state["grabbed"] = False
            try:
                canvas.grab_release()
            except Exception:
                pass

    def on_press(event):
        if isinstance(event.widget, _TOUCH_PRESS_SKIP):
            return
        if not belongs_to_canvas(event.widget):
            return
        cancel_inertia()
        release_grab()
        state["active"] = True
        state["scrolling"] = False
        state["press_y"] = state["last_y"] = event.y_root
        state["last_time"] = time.monotonic()
        state["velocity"] = 0.0
        state["start_offset"] = _canvas_offset(canvas)

    def on_motion(event):
        if not state["active"]:
            return
        dy = event.y_root - state["press_y"]
        if not state["scrolling"]:
            if abs(dy) < threshold:
                return
            state["scrolling"] = True
            state["last_y"] = event.y_root
            state["last_time"] = time.monotonic()
            state["velocity"] = 0.0
            # 拖起来之后把事件接管过来：按钮因此收不到「松开」，不会误点
            try:
                canvas.grab_set()
                state["grabbed"] = True
            except Exception:
                state["grabbed"] = False
        _canvas_set_offset(canvas, state["start_offset"] - dy)

        now = time.monotonic()
        elapsed = now - state["last_time"]
        if elapsed >= 0.008:
            step = event.y_root - state["last_y"]
            state["velocity"] = -step / elapsed      # 内容位移速度（像素/秒）
            state["last_y"] = event.y_root
            state["last_time"] = now

    def step_inertia():
        state["after_id"] = None
        velocity = state["velocity"]
        if abs(velocity) < 30:
            return
        current = _canvas_offset(canvas)
        moved = _canvas_set_offset(canvas, current + velocity * 0.016)
        if abs(moved - current) < 0.5:
            return                                    # 撞到两端就停
        state["velocity"] = velocity * 0.92
        try:
            state["after_id"] = canvas.after(16, step_inertia)
        except Exception:
            state["after_id"] = None

    def on_release(event):
        if not state["active"]:
            return
        was_scrolling = state["scrolling"]
        state["active"] = False
        state["scrolling"] = False
        release_grab()
        if not was_scrolling:
            return
        # 手指停住后再松手就不该有惯性
        if time.monotonic() - state["last_time"] > 0.12:
            state["velocity"] = 0.0
        if abs(state["velocity"]) >= 30:
            try:
                state["after_id"] = canvas.after(16, step_inertia)
            except Exception:
                state["after_id"] = None

    def bind_wheel(widget):
        if widget is not canvas and isinstance(widget, _TOUCH_SCROLL_SKIP):
            return
        try:
            widget.bind("<MouseWheel>",
                        lambda e, c=canvas: _canvas_on_wheel(c, e), add="+")
        except Exception:
            pass
        for child in widget.winfo_children():
            bind_wheel(child)

    try:
        toplevel = canvas.winfo_toplevel()
        toplevel.bind("<ButtonPress-1>", on_press, add="+")
        toplevel.bind("<B1-Motion>", on_motion, add="+")
        toplevel.bind("<ButtonRelease-1>", on_release, add="+")
    except Exception:
        pass
    bind_wheel(canvas)
    if content is not None:
        bind_wheel(content)


def format_clock(hour, minute):
    """(小时, 分钟) -> "HH:MM"。"""
    hour = min(max(int(hour), 0), 23)
    minute = min(max(int(minute), 0), 59)
    return "%02d:%02d" % (hour, minute)


def parse_clock_text(text):
    """宽松解析时间文本，返回 (小时, 分钟)；解析不出返回 None。

    支持 "08:05" / "8:5" / "0805" / "930" / "8" 这几种写法。
    """
    if text is None:
        return None
    s = str(text).strip()
    s = s.replace("：", ":").replace("．", ".").replace(".", ":")
    if not s:
        return None
    if ":" in s:
        left, _, right = s.partition(":")
        left, right = left.strip(), right.strip()
        if not left.isdigit() or (right and not right.isdigit()):
            return None
        hour = int(left)
        minute = int(right) if right else 0
    else:
        digits = re.sub(r"\D", "", s)
        if not digits:
            return None
        if len(digits) <= 2:
            hour, minute = int(digits), 0
        elif len(digits) == 3:
            hour, minute = int(digits[0]), int(digits[1:])
        else:
            hour, minute = int(digits[:-2]), int(digits[-2:])
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        return None
    return hour, minute


def normalize_clock_text(text, default=(8, 0)):
    """把用户输入的任何文本规整成合法的 (小时, 分钟)，解析不出就用默认值。"""
    parsed = parse_clock_text(text)
    if parsed:
        return parsed
    digits = re.sub(r"\D", "", str(text or ""))
    if not digits:
        return default
    if len(digits) <= 2:
        hour, minute = int(digits), 0
    elif len(digits) == 3:
        hour, minute = int(digits[0]), int(digits[1:])
    else:
        hour, minute = int(digits[:-2]), int(digits[-2:])
    hour = min(max(hour, 0), 23)
    minute = min(max(minute, 0), 59)
    return hour, minute


def read_power_plans():
    """读取全部定时电源计划（已规整），列表顺序就是显示顺序。"""
    data, _ = read_settings_data()
    plans = []
    for item in data.get(POWER_PLAN_KEY) or []:
        plan = power_plan_from_any(item)
        if plan:
            plans.append(plan)
    return plans


def write_power_plans(plans):
    """整体重写定时电源计划。"""
    data, _ = read_settings_data()
    clean = []
    for item in plans or []:
        plan = power_plan_from_any(item)
        if plan:
            clean.append(plan)
    data[POWER_PLAN_KEY] = clean
    data.pop(POWER_PLAN_KEY_LEGACY, None)
    return write_settings_data(data)


def read_shutdown_plans():
    """兼容旧调用：只取时间列表 ["HH:MM", ...]。"""
    return [plan["时间"] for plan in read_power_plans()]


def write_shutdown_plans(values):
    """兼容旧调用：只改时间，其余字段按位置保留。"""
    old = read_power_plans()
    plans = []
    for index, value in enumerate(values or []):
        base = old[index] if index < len(old) else None
        plan = power_plan_new(value,
                             base["类型"] if base else None,
                             base["星期"] if base else None)
        plans.append(plan)
    return write_power_plans(plans)


def plan_power_command(plan, delay=None):
    """按计划的电源类型给出要执行的命令（delay 秒数，None 表示立刻执行）。"""
    kind = plan.get("类型") or POWER_PLAN_DEFAULT_KIND
    if kind == "sleep":
        return ["rundll32.exe", "powrprof.dll,SetSuspendState", "0", "1", "0"]
    if kind == "hibernate":
        return ["shutdown.exe", "/h"]
    if kind == "lock":
        return ["rundll32.exe", "user32.dll,LockWorkStation"]
    commands = {
        "shutdown": ["shutdown.exe", "/s", "/t", str(delay or 0)],
        "force_shutdown": ["shutdown.exe", "/s", "/f", "/t", str(delay or 0)],
        "restart": ["shutdown.exe", "/r", "/t", str(delay or 0)],
    }
    return list(commands.get(kind, commands[POWER_PLAN_DEFAULT_KIND]))


def plan_due_now(plan, now=None):
    """这条计划现在该不该执行：时间对上、今天这个星期也勾了。"""
    now = now or datetime.datetime.now()
    parsed = parse_clock_text(plan.get("时间") or "")
    if not parsed:
        return False
    if parsed != (now.hour, now.minute):
        return False
    # datetime: 周一=0 … 周日=6；我们的星期: 周日=0 … 周六=6
    today = (now.weekday() + 1) % 7
    return today in (plan.get("星期") or [])


def check_scheduled_shutdown(root):
    """每分钟检查一次：到点且今天星期对得上，就按计划里的电源类型执行。"""
    if getattr(root, "_shutdown_pending", False):
        return
    now = datetime.datetime.now()
    stamp = now.strftime("%Y-%m-%d %H:%M")
    fired = getattr(root, "_power_plan_fired", None)
    if fired is None:
        fired = set()
        root._power_plan_fired = fired
    for plan in read_power_plans():
        if not plan_due_now(plan, now):
            continue
        signature = (stamp, plan["时间"], plan["类型"])
        if signature in fired:
            continue
        fired.add(signature)
        if len(fired) > 100:
            fired.clear()
            fired.add(signature)
        execute_scheduled_plan(root, plan)
        return


def execute_scheduled_plan(root, plan):
    """执行一条到点的计划。关机/强制关机/重启给 30 秒可取消；其它类型直接执行。"""
    kind = plan.get("类型") or POWER_PLAN_DEFAULT_KIND
    if kind not in ("shutdown", "force_shutdown", "restart"):
        run_silent_command(plan_power_command(plan))
        return
    if getattr(root, "_shutdown_pending", False):
        return
    root._shutdown_pending = True

    # 先按类型下 30 秒延迟命令（静默，不弹 cmd 窗口）
    run_silent_command(plan_power_command(plan, delay=30))

    action_name = {"shutdown": "关机", "force_shutdown": "强制关机",
                   "restart": "重新启动"}.get(kind, "关机")

    temp_parent = tk.Toplevel(root)
    temp_parent.withdraw()
    try:
        temp_parent.iconbitmap(get_icon_path("u.ico"))
    except Exception:
        pass
    cancelled = messagebox.askyesno(
        "定时电源计划提示",
        "电脑将在 30 秒后%s，请保存好你的工作。\n\n是否取消？" % action_name,
        parent=temp_parent,
        icon="question",
    )
    try:
        temp_parent.destroy()
    except Exception:
        pass
    if cancelled:
        run_silent_command(["shutdown.exe", "/a"])
    root._shutdown_pending = False


def show_power_options(parent):
    """
    电源选项窗口。
    parent 是一体机U盘小助手主窗口 root。
    """

    power_window = tk.Toplevel(parent)
    # 先藏起来，等尺寸 / 位置 / 标题栏都摆好再显示，避免"闪一下再跳位"
    power_window.withdraw()
    power_window.title("电源选项")
    power_window.geometry("400x370")
    apply_theme_to_window(power_window, _is_dark_mode) # 应用当前主题
    try:
        power_window.iconbitmap("favicon.ico")
    except Exception:
        pass

    # 普通标题栏 + 只有关闭按钮；可自由调整大小，最小不小于默认尺寸
    power_window.resizable(True, True)
    power_window.minsize(400, 370)

    # 显示位置和一体机U盘小助手主窗口一致
    power_window.geometry(f"+{parent.winfo_x() - 20}+{parent.winfo_y() - 60}")

    # 设置DPI缩放适配
    try:
        power_window.tk.call("tk", "scaling", 1.5)
    except Exception:
        pass

    def execute_and_close(action):
        def wrapper():
            action()
            power_window.destroy()
        return wrapper

    # 全部直接执行系统命令，后台静默运行，不启动 cmd、不走 VBS
    def shutdown():
        run_power_action("shutdown")

    def slide_shutdown():
        run_power_action("slide_shutdown")

    def force_shutdown():
        run_power_action("force_shutdown")

    def restart():
        run_power_action("restart")

    def sleep():
        run_power_action("sleep")

    def hibernate():
        run_power_action("hibernate")

    def lock():
        run_power_action("lock")

    def show_power_about():
        about_window = tk.Toplevel(power_window)
        about_window.withdraw()
        about_window.title("关于")

        try:
            about_window.iconbitmap(os.path.abspath("i.ico"))
        except Exception:
            pass

        about_window.geometry("435x320")
        about_window.geometry(f"+{parent.winfo_x() - 35}+{parent.winfo_y() - 20}")
        text = """电源选项介绍：
一键关机：执行关机命令。
滑动关机：向下滑动来关机。
强制关机：强制关闭打开的软件并关机，
但是关机时间较长。
重启：重新启动计算机。
睡眠：使计算机进入睡眠状态。
休眠：将计算机状态保存到硬盘并关闭电源。
锁定：锁定工作站（当前用户）。
---------------------------------------
软件制作：三春牛-创客
软件版本：v3.1.0（《一体机U盘小助手》
          内部嵌入专用版）
原程序制作日期：2025年2月11日"""

        # 先应用主题到 about_window
        apply_theme_to_window(about_window, _is_dark_mode)
        
        # 创建 Label 时，不设置 bg 和 fg，让它继承窗口主题
        about_label = tk.Label(
            about_window,
            text=text,
            font=("楷体", 13),
            justify=tk.LEFT
        )
        about_label.pack(padx=20, pady=20)
        apply_theme_to_window(about_window, _is_dark_mode)
        activate_child_window(about_window, power_window)

    # 标题
    prompt_label = tk.Label(
        power_window,
        text="请选择电源选项",
        font=("楷体", 25)
    )
    prompt_label.pack(pady=10)

    # 一键关机
    shutdown_button = tk.Button(
        power_window,
        text="一键关机",
        command=execute_and_close(shutdown),
        font=("楷体", 24)
    )
    shutdown_button.pack(pady=10)

    # 滑动关机 + 强制关机
    slide_frame = tk.Frame(power_window)
    slide_frame.pack(pady=5)

    slide_button = tk.Button(
        slide_frame,
        text="滑动关机",
        command=execute_and_close(slide_shutdown),
        font=("楷体", 18),
        width=10
    )
    slide_button.pack(side=tk.LEFT, padx=5)

    force_button = tk.Button(
        slide_frame,
        text="强制关机",
        command=execute_and_close(force_shutdown),
        font=("楷体", 18),
        width=10
    )
    force_button.pack(side=tk.LEFT, padx=5)

    # 重新启动
    restart_button = tk.Button(
        power_window,
        text="重新启动",
        command=execute_and_close(restart),
        font=("楷体", 17)
    )
    restart_button.pack(pady=5)

    # 睡眠 / 休眠 / 锁定
    button_frame = tk.Frame(power_window)
    button_frame.pack(pady=5)

    sleep_button = tk.Button(
        button_frame,
        text="睡眠",
        command=execute_and_close(sleep),
        width=10,
        font=("楷体", 15)
    )
    sleep_button.pack(side=tk.LEFT, padx=5)

    hibernate_button = tk.Button(
        button_frame,
        text="休眠",
        command=execute_and_close(hibernate),
        width=10,
        font=("楷体", 15)
    )
    hibernate_button.pack(side=tk.LEFT, padx=5)

    lock_button = tk.Button(
        button_frame,
        text="锁定",
        command=execute_and_close(lock),
        width=10,
        font=("楷体", 15)
    )
    lock_button.pack(side=tk.LEFT, padx=5)

    # 关于按钮
    about_button = tk.Button(
        power_window,
        text="关于",
        command=show_power_about,
        font=("楷体", 12)
    )
    about_button.pack(pady=5)
    activate_child_window(power_window, parent)
    apply_theme_to_window(power_window, _is_dark_mode)

# 设置窗口校验相关的模块级状态与函数槽：
# show_settings 内部会把校验需要的句柄放进 _SETTINGS_STATE 并设置
# _SETTINGS_VALIDATE_FN，这样在控件构建期间触发的 tkinter 变量 trace 回调
# 不会因引用尚未绑定的局部名字而抛出 NameError。
_SETTINGS_STATE = {}
_SETTINGS_VALIDATE_FN = None
_MISSING = object()


def _validate():
    """检查位置偏移，非法时禁用关闭按钮。"""
    state = _SETTINGS_STATE
    offset_x_var = state.get("offset_x_var", _MISSING)
    offset_y_var = state.get("offset_y_var", _MISSING)
    settings_win = state.get("settings_win", _MISSING)
    original_close = state.get("original_close", _MISSING)
    screen_width = state.get("screen_width", _MISSING)
    screen_height = state.get("screen_height", _MISSING)
    # 需要的句柄还没准备好时安静返回，避免控件构建期间报错
    if any(v is _MISSING for v in (offset_x_var, offset_y_var,
                                   settings_win, original_close,
                                   screen_width, screen_height)):
        return
    offset_error_label = state.get("offset_error_label", _MISSING)

    offset_valid = True
    try:
        x_val = int(offset_x_var.get().strip())
        y_val = int(offset_y_var.get().strip())
        if not (-screen_width <= x_val <= screen_width and -screen_height <= y_val <= screen_height):
            offset_valid = False
    except Exception:
        offset_valid = False

    # 定时关机的时间由时间输入框自己规整（失焦/回车统一成 HH:MM），
    # 不存在“非法时间”这种状态，所以这里只校验位置偏移。

    if offset_valid:
        if offset_error_label is not _MISSING:
            offset_error_label.pack_forget()
        settings_win.protocol("WM_DELETE_WINDOW", original_close)
        if hasattr(settings_win, 'exit_settings_btn'):
            settings_win.exit_settings_btn.config(state=tk.NORMAL)
    else:
        if offset_error_label is not _MISSING:
            offset_error_label.pack(anchor=tk.W, padx=ui_px(20), pady=(0, ui_px(5)))
        settings_win.protocol("WM_DELETE_WINDOW", lambda: None)
        if hasattr(settings_win, 'exit_settings_btn'):
            settings_win.exit_settings_btn.config(state=tk.DISABLED)


def main():
    # 双击 .py 启动会带个控制台窗口，先把它藏起来（共用终端时不动）
    try:
        hide_console_window()
    except Exception:
        pass
    if not is_admin():
        ctypes.windll.shell32.ShellExecuteW(
            None,
            "runas",
            sys.executable,
            " ".join(sys.argv),
            None,
            1
        )
        sys.exit()
    # 先检查必要 ico
    check_required_icon_files()
    # 再检查并修复配置文件（必要时从旧的中文名 / txt 迁移）
    check_settings_file()
    check_toolbox_file()
    #多开检测
    check_single_instance()
    # 检测程序所在文件夹
    moved = check_app_folder_before_main_window()
    # 如果已经复制到推荐文件夹并启动新程序，当前程序立即退出
    if moved:
        sys.exit()
    # 只有没有迁移时，才继续检测开机自启
    check_startup_autorun_before_main_window()
    root = create_window()

    # 关闭软件时释放互斥体，避免残留句柄导致下次启动被误判为多开
    def _release_instance_mutex(event=None):
        try:
            if _instance_mutex:
                ctypes.windll.kernel32.CloseHandle(_instance_mutex)
        except Exception:
            pass

    try:
        root.bind("<Destroy>", _release_instance_mutex, add=True)
    except Exception:
        pass
    global _main_root
    _main_root = root

    def on_main_window_close():
        """主窗口被关闭（Alt+F4 / 系统关闭）：按「退出程序」作用范围校验密码。"""
        try:
            if not require_password("退出程序", root):
                return
        except Exception as e:
            print(f"关闭前校验密码出错：{e}")
            return
        try:
            root.destroy()
        except Exception:
            pass
        # 兜底：窗口已经销毁，但 Tk 的事件循环可能还停在某个回调里，
        # 直接结束进程，避免出现「窗口没了、进程还在」的假死。
        try:
            os._exit(0)
        except Exception:
            pass

    try:
        root.protocol("WM_DELETE_WINDOW", on_main_window_close)
    except Exception:
        pass

    style = ttk.Style()
    style.theme_use('clam')
    # 头部
    header_frame = tk.Frame(root)
    header_frame.pack(pady=2)
    icon_img = load_app_icon()
    if icon_img:
        icon_label = tk.Label(header_frame, image=icon_img)
        icon_label.image = icon_img
        icon_label.pack(side=tk.LEFT, padx=(0, 5))
    title_label = tk.Label(header_frame, text="一体机U盘小助手", font=("楷体", 14))
    title_label.pack(side=tk.LEFT)

    # 关机按钮
    shutdown_btn = tk.Button(
        root,
        text="电源选项",
        font=("微软雅黑", 13, "bold"),
        command=lambda: show_power_options(root),
        width=13,
        height=1,
        pady=0
    )
    shutdown_btn.pack(pady=7)

    # U盘选择框
    drive_frame = tk.Frame(root)
    drive_frame.pack()
    tk.Label(drive_frame, text="选择U盘：", font=("楷体", 10)).pack(side=tk.LEFT)
    drive_var = tk.StringVar()
    drive_combobox = ttk.Combobox(drive_frame, textvariable=drive_var, state="readonly", width=25)
    drive_combobox.pack(side=tk.LEFT)
    # U盘容量进度条区域
    progress_frame = tk.Frame(root)
    progress_frame.pack(pady=(8, 2))

    PROGRESS_WIDTH = 260
    PROGRESS_HEIGHT = 14

    capacity_canvas = tk.Canvas(
        progress_frame,
        width=PROGRESS_WIDTH,
        height=PROGRESS_HEIGHT,
        highlightthickness=0,
        bg=root.cget("bg")
    )
    capacity_canvas._is_capacity_canvas = True
    capacity_canvas.pack()

    capacity_text = tk.Label(
        root,
        text="请插入U盘",
        font=("楷体", 9),
        fg="#555555"
    )
    capacity_text.pack(pady=(2, 4))

    progress_anim_after_id = None
    current_progress_percent = 0
    last_progress_drive = None

    def format_size(size_bytes):
        """自动转换 B / KB / MB / GB / TB"""
        units = ["B", "KB", "MB", "GB", "TB"]
        size = float(size_bytes)
        unit_index = 0

        while size >= 1024 and unit_index < len(units) - 1:
            size /= 1024
            unit_index += 1

        if unit_index == 0:
            return f"{int(size)}{units[unit_index]}"
        else:
            return f"{size:.1f}{units[unit_index]}"

    def get_capacity_color(percent):
        """根据已用容量比例返回颜色"""
        if percent < 50:
            return "#22C55E"   # 绿色
        elif percent < 70:
            return "#3B82F6"   # 蓝色
        elif percent < 90:
            return "#FACC15"   # 黄色
        else:
            return "#EF4444"   # 红色

    def draw_capacity_progress(percent):
        nonlocal capacity_canvas, PROGRESS_WIDTH, PROGRESS_HEIGHT  # 如果需要
        global _is_dark_mode
        percent = max(0, min(100, percent))
        capacity_canvas.delete("all")
        bg_color = THEME_DARK_BG if _is_dark_mode else "#EDEDED"
        capacity_canvas.create_rectangle(
            0, 0, PROGRESS_WIDTH, PROGRESS_HEIGHT,
            outline="#BFBFBF", fill=bg_color
        )
        # 已用容量条
        fill_width = int(PROGRESS_WIDTH * percent / 100)
        if fill_width > 0:
            capacity_canvas.create_rectangle(
                0, 0, fill_width, PROGRESS_HEIGHT,
                outline="", fill=get_capacity_color(percent)
            )
        # 边框
        capacity_canvas.create_rectangle(
            0, 0, PROGRESS_WIDTH, PROGRESS_HEIGHT,
            outline="#A0A0A0"
        )

    def get_drive_capacity(drive_letter):
        """获取U盘容量信息"""
        try:
            total, used, free = shutil.disk_usage(f"{drive_letter}:\\")
            used_percent = used / total * 100 if total > 0 else 0
            return total, used, free, used_percent
        except Exception:
            return None

    def animate_capacity_progress(target_percent, text):
        """0.5秒左右从0动画到目标容量"""
        nonlocal progress_anim_after_id, current_progress_percent

        if progress_anim_after_id is not None:
            try:
                root.after_cancel(progress_anim_after_id)
            except Exception:
                pass
            progress_anim_after_id = None

        duration = 500
        steps = 25
        interval = duration // steps

        current_progress_percent = 0
        draw_capacity_progress(0)
        capacity_text.config(text=text)

        def step(i=1):
            nonlocal progress_anim_after_id, current_progress_percent

            percent = target_percent * i / steps
            current_progress_percent = percent
            draw_capacity_progress(percent)

            if i < steps:
                progress_anim_after_id = root.after(interval, lambda: step(i + 1))
            else:
                current_progress_percent = target_percent
                draw_capacity_progress(target_percent)
                progress_anim_after_id = None

        progress_anim_after_id = root.after(interval, step)

    def update_capacity_display(animated=True, force=False):
        """根据当前选择的U盘更新容量显示"""
        nonlocal last_progress_drive, current_progress_percent, progress_anim_after_id

        current_value = drive_var.get()

        if not current_value:
            last_progress_drive = None

            if progress_anim_after_id is not None:
                try:
                    root.after_cancel(progress_anim_after_id)
                except Exception:
                    pass
                progress_anim_after_id = None

            current_progress_percent = 0
            draw_capacity_progress(0)
            capacity_text.config(text="请插入U盘")
            return

        drive_letter = current_value[0]

        if not os.path.exists(f"{drive_letter}:\\"):
            last_progress_drive = None
            current_progress_percent = 0
            draw_capacity_progress(0)
            capacity_text.config(text="请插入U盘")
            return

        capacity_info = get_drive_capacity(drive_letter)

        if not capacity_info:
            last_progress_drive = None
            current_progress_percent = 0
            draw_capacity_progress(0)
            capacity_text.config(text="无法读取U盘容量")
            return

        total, used, free, used_percent = capacity_info
        text = f"{format_size(free)} 可用，共 {format_size(total)}"

        selection_changed = last_progress_drive != drive_letter

        last_progress_drive = drive_letter

        if animated and selection_changed:
            animate_capacity_progress(used_percent, text)
        else:
            if progress_anim_after_id is not None:
                try:
                    root.after_cancel(progress_anim_after_id)
                except Exception:
                    pass
                progress_anim_after_id = None

            current_progress_percent = used_percent
            draw_capacity_progress(used_percent)
            capacity_text.config(text=text)
    root.update_capacity_display = update_capacity_display
    def on_drive_selected(event=None):
        update_capacity_display(animated=True, force=True)

    drive_combobox.bind("<<ComboboxSelected>>", on_drive_selected)

    draw_capacity_progress(0)
    
    # 打开/弹出按钮
    btn_frame = tk.Frame(root)
    btn_frame.pack(pady=10)
    def open_selected_drive():
        if not drive_var.get():
            return

        drive_letter = drive_var.get()[0]

        if os.path.exists(f"{drive_letter}:\\"):
            os.startfile(f"{drive_letter}:\\")
        else:
            show_windows_notification("操作失败", "U盘不存在或已被移除", success=False)
            refresh_drives()

    open_btn = tk.Button(
        btn_frame,
        text="打开U盘",
        state=tk.DISABLED,
        command=open_selected_drive
    )
    open_btn.pack(side=tk.LEFT, padx=5)

    # 弹出进行中标记：防止每秒一次的 refresh_drives 把刚禁用的按钮又打开
    eject_in_progress = False

    def eject_drive():
        nonlocal eject_in_progress
        if not drive_var.get():
            return

        drive_letter = drive_var.get()[0]

        # 立即禁用按钮，并在整个弹出过程中保持禁用
        eject_in_progress = True
        open_btn["state"] = tk.DISABLED
        eject_btn["state"] = tk.DISABLED

        success, msg = safe_eject(drive_letter)

        if success:
            show_windows_notification("操作成功", msg, success=True)
        else:
            show_windows_notification("操作失败", msg, success=False)
            eject_in_progress = False
            refresh_drives()
            return

        # 弹出后立即把容量条清零
        drive_var.set("")
        drive_combobox.set("")
        draw_capacity_progress(0)
        capacity_text.config(text="请插入U盘")

        def verify_removed():
            nonlocal eject_in_progress
            if not drive_exists(drive_letter):
                drive_var.set("")
                drive_combobox.set("")
                draw_capacity_progress(0)
                capacity_text.config(text="请插入U盘")
                open_btn["state"] = tk.DISABLED
                eject_btn["state"] = tk.DISABLED
                eject_in_progress = False
                refresh_drives()
            else:
                root.after(200, verify_removed)

        root.after(200, verify_removed)

    eject_btn = tk.Button(btn_frame, text="弹出U盘", state=tk.DISABLED, command=eject_drive)
    eject_btn.pack(side=tk.LEFT, padx=5)

    # 打开此电脑
    def open_computer():
        os.startfile("::{20D04FE0-3AEA-1069-A2D8-08002B30309D}")
    new_btn_frame = tk.Frame(root)
    new_btn_frame.pack(pady=5)
    computer_btn = tk.Button(new_btn_frame, text="打开此电脑", font=("楷体", 11),
                             command=open_computer, width=10, height=1)
    computer_btn.pack(side=tk.LEFT, padx=5)

    def show_toolbox():
        toolbox = tk.Toplevel()
        toolbox.withdraw()
        toolbox.title("工具箱")
        # 应用当前主题
        apply_theme_to_window(toolbox, _is_dark_mode)
        try:
            toolbox.iconbitmap("tool.ico")
        except Exception:
            pass
        
        # 初始大小和最小尺寸（按屏幕分辨率缩放，避免小屏超出屏幕）
        win_width = ui_px(1000)
        win_height = ui_px(960)
        screen_width = toolbox.winfo_screenwidth()
        screen_height = toolbox.winfo_screenheight()
        win_width = min(win_width, max(320, screen_width - ui_px(20)))
        win_height = min(win_height, max(240, screen_height - ui_px(40)))
        toolbox.minsize(ui_px(640), ui_px(480))
        toolbox.resizable(True, True)

        # 与主窗口右下角对齐（place_toplevel 内部已做屏幕边界兜底）
        place_toplevel(toolbox, 1000, 960, align="bottom-right", parent=root)

        # ---- 滚动区域布局（使用 grid，增加底部按钮行）----
        # 第0行：canvas（可滚动内容区）
        # 第1行：水平滚动条
        # 第2行：底部按钮（不参与滚动）
        # 垂直滚动条跨越第0、1两行
        
        main_canvas = tk.Canvas(toolbox, highlightthickness=0)
        v_scrollbar = tk.Scrollbar(
            toolbox, orient=tk.VERTICAL, width=ui_px(20),
            bd=1, relief=tk.RAISED, highlightthickness=0, takefocus=0,
            command=lambda *a: _canvas_scroll_command(main_canvas, *a))
        h_scrollbar = tk.Scrollbar(
            toolbox, orient=tk.HORIZONTAL, width=ui_px(20),
            bd=1, relief=tk.RAISED, highlightthickness=0, takefocus=0,
            command=main_canvas.xview)
        main_canvas.configure(yscrollcommand=v_scrollbar.set, xscrollcommand=h_scrollbar.set)
        
        # 放置控件
        main_canvas.grid(row=0, column=0, sticky="nsew")
        v_scrollbar.grid(row=0, column=1, rowspan=2, sticky="ns")   # 跨越两行
        h_scrollbar.grid(row=1, column=0, sticky="ew")
        
        # 底部按钮（第2行，跨两列）
        btn_exit = tk.Button(
            toolbox,
            text="退出工具箱",
            bg="black",
            fg="white",
            activebackground="black",
            activeforeground="white",
            disabledforeground="#A8A8A8",
            highlightbackground="black",
            highlightcolor="white",
            relief=tk.RAISED,
            bd=1,
            font=("楷体", 9),
            width=12,
            command=toolbox.destroy
        )
        btn_exit._fixed_bg = True   # 添加标志
        btn_exit.grid(row=2, column=0, columnspan=2, pady=8)
        
        # 配置行/列权重
        toolbox.grid_rowconfigure(0, weight=1)   # canvas 可扩展
        toolbox.grid_rowconfigure(1, weight=0)   # 水平滚动条不扩展
        toolbox.grid_rowconfigure(2, weight=0)   # 底部按钮不扩展
        toolbox.grid_columnconfigure(0, weight=1)
        toolbox.grid_columnconfigure(1, weight=0)
        
        # 内部容器 Frame
        inner_frame = tk.Frame(main_canvas)
        main_canvas.create_window((0, 0), window=inner_frame, anchor="nw")
        
        def configure_scroll_region(event=None):
            # 高度至少取可视高度，顶部固定为 0，避免滚到顶端以外留白
            try:
                bbox = main_canvas.bbox("all") or (0, 0, 1, 1)
                width = max(bbox[2], main_canvas.winfo_width(), 1)
                height = max(bbox[3], main_canvas.winfo_height(), 1)
                main_canvas.configure(scrollregion=(0, 0, width, height))
            except Exception:
                pass
        inner_frame.bind("<Configure>", configure_scroll_region)

        # 鼠标滚轮支持（垂直滚动走夹紧后的实现）
        def _on_mousewheel(event):
            _canvas_on_wheel(main_canvas, event)
        def _on_mousewheel_horiz(event):
            first, last = main_canvas.xview()
            delta = getattr(event, "delta", 0) or 0
            if (delta > 0 and first <= 0.0) or (delta < 0 and last >= 1.0):
                return "break"
            main_canvas.xview_scroll(int(-1 * (delta / 120)), "units")
            return "break"
        toolbox.bind("<MouseWheel>", _on_mousewheel)
        toolbox.bind("<Shift-MouseWheel>", _on_mousewheel_horiz)
        
        # ---- 辅助函数（保持不变）----
        def open_with_auto_close(open_func, *args, **kwargs):
            """点按钮之后再去启动目标程序。

            启动动作不在按钮回调里直接做：os.startfile / ShellExecute 打开一个
            正在启动的程序（例如 Windows 安全中心）可能要等好几秒，界面会假死；
            窗口也不在回调里直接销毁，交给事件循环处理，否则容易出 Tk 状态错乱
            （曾出现 PyEval_RestoreThread / GIL 报错的闪退）。
            """
            def _safe_close():
                try:
                    if toolbox.winfo_exists():
                        toolbox.destroy()
                except Exception:
                    pass

            def _launch():
                error = None
                try:
                    open_func(*args, **kwargs)
                except Exception as exc:  # 启动失败只提示，不影响工具箱
                    error = exc
                if error is not None:
                    try:
                        messagebox.showerror("错误", "操作失败：%s" % error,
                                             parent=toolbox)
                    except Exception:
                        pass
                auto_close = read_setting_value("工具箱打开工具后自动关闭工具箱（推荐）")
                if auto_close == "1":
                    try:
                        toolbox.after(250, _safe_close)
                    except Exception:
                        _safe_close()

            try:
                toolbox.after(20, _launch)
            except Exception:
                _launch()
        
        def sensitive_open(open_func):
            if messagebox.askyesno(
                "敏感操作警告",
                "您即将打开敏感系统工具，请谨慎操作。\n如果您不知道您在做什么，请不要打开它。\n请确认，是否真的要打开工具？",
                parent=toolbox,
                icon='warning'
            ):
                open_func()
        
        # 具体功能实现
        def restart_explorer():
            subprocess.run(["taskkill", "/f", "/im", "explorer.exe"], 
                           creationflags=subprocess.CREATE_NO_WINDOW)
            subprocess.Popen(["explorer.exe"])
        
        def open_run():
            subprocess.Popen(
                ["explorer", "shell:::{2559a1f3-21d7-11d4-bdaf-00c04f60b9f0}"],
                creationflags=subprocess.CREATE_NO_WINDOW
            )
        
        def open_startup_folder():
            subprocess.Popen(["explorer", "shell:startup"])
        
        def open_windows_settings():
            os.startfile("ms-settings:")
        
        def open_uri(uri):
            """用协议唤起系统界面（ms-settings:、windowsdefender: 等）。

            关键点：必须走一个“隐藏的 cmd + start”，它启动后立刻返回，
            不会像 os.startfile 那样卡在协议处理里等目标程序起来（否则界面假死，
            再赶上用户马上关窗口就会崩）。`start ""` 的第一个空引号是窗口标题占位，
            配合 CREATE_NO_WINDOW 不会闪黑窗口。
            """
            try:
                subprocess.Popen('start "" %s' % uri, shell=True,
                                 creationflags=subprocess.CREATE_NO_WINDOW)
                return
            except Exception:
                pass
            os.startfile(uri)

        def open_control_panel():
            subprocess.Popen(["control"])
        
        def open_device_manager():
            subprocess.Popen(["mmc", "devmgmt.msc"],
                             creationflags=subprocess.CREATE_NO_WINDOW)
        
        def open_disk_management():
            # 不能直接 Popen("diskmgmt.msc")：.msc 不是可执行文件，
            # 会抛 WinError 193「不是有效的 Win32 应用程序」，等同于打不开。
            subprocess.Popen(["mmc", "diskmgmt.msc"],
                             creationflags=subprocess.CREATE_NO_WINDOW)
        
        def open_cmd():
            subprocess.Popen("cmd.exe")
        
        def open_powershell():
            subprocess.Popen("powershell.exe")
        
        def open_security_center():
            # 用协议直接唤起；走 explorer 不阻塞，也不闪黑窗口
            open_uri("windowsdefender:")
        
        def open_registry():
            subprocess.Popen("regedit.exe")
        
        def open_services():
            subprocess.Popen(["mmc", "services.msc"],
                             creationflags=subprocess.CREATE_NO_WINDOW)
        
        def open_resource_monitor():
            subprocess.Popen("resmon.exe")
        
        def open_task_manager():
            subprocess.Popen("taskmgr.exe")
        
        def open_ms_store():
            open_uri("ms-windows-store:")
        
        def open_software(path_key):
            raw = read_setting_value(path_key)
            if raw and raw.startswith("【") and raw.endswith("】"):
                path = raw[1:-1]
            else:
                path = raw
            if path and os.path.exists(path):
                os.startfile(path)
            else:
                messagebox.showerror("错误", f"未找到 {path_key} 的路径，请先在设置中配置。", parent=toolbox)
        
        def open_classisland_url(url, is_test=False):
            if is_test:
                messagebox.showinfo(
                    "ClassIsland 测试",
                    "这是测试ClassIsland中URL是否正常注册的功能。\n如果运行后出现ClassIsland的“测试导航”窗口，说明测试成功，可以点击后面的三个按钮以实现对应功能；\n如果运行此 URL 后无效，请自行打开 classIsland 的应用设置，并打开“注册 URL 协议”开关，然后再次进行测试。",
                    parent=toolbox
                )
            webbrowser.open(url)
        
        def open_website(url):
            webbrowser.open(url)
        
        # ---- 内置命令表（系统操作 / 系统工具）----
        sys_actions = {
            "重启资源管理器": (restart_explorer, False),
            "打开启动文件夹": (open_startup_folder, False),
            "运行": (open_run, False),
            "任务管理器": (open_task_manager, False),
            "资源监视器": (open_resource_monitor, False),
            "Windows设置": (open_windows_settings, False),
            "控制面板": (open_control_panel, False),
            "设备管理器": (open_device_manager, False),
            "磁盘管理": (open_disk_management, False),
            "命令提示符": (open_cmd, True),
            "PowerShell": (open_powershell, True),
            "Windows安全中心": (open_security_center, False),
            "注册表编辑器": (open_registry, True),
            "服务": (open_services, True),
        }

        def software_path_for(setting_name):
            """读取设置文件里配置的软件路径（去掉【】）。"""
            raw_path = read_setting_value(setting_name)
            if raw_path and raw_path.startswith("【") and raw_path.endswith("】"):
                raw_path = raw_path[1:-1]
            return raw_path or ""

        # ---- 按配置算出每个类别最终要显示的条目 ----
        # 自定义的软件会并进"常用软件"、网址会并进"常用网站"，
        # 被隐藏的内置项不再显示（可在「软件设置 → 工具箱」里恢复）。
        toolbox_state = read_toolbox_config()
        category_items = {}
        for _category in TOOLBOX_CATEGORIES:
            category_items[_category] = get_toolbox_items(_category, toolbox_state)

        # 计算按钮宽度
        all_texts = []
        for _items in category_items.values():
            for _item in _items:
                all_texts.append(_item["name"])
        max_text_len = max([len(t) for t in all_texts] + [6])
        btn_width = max_text_len + 2

        # 标题和说明文字
        title_label = tk.Label(
            inner_frame,
            text="工   具   箱",
            font=("楷体", 18, "bold")
        )
        title_label.pack(pady=(10, 5))

        hint1 = tk.Label(
            inner_frame,
            text="点击需要的工具即可打开。",
            font=("楷体", 9),
            fg="blue"
        )
        hint1.pack()

        hint2 = tk.Label(
            inner_frame,
            text="打开某些系统应用并修改一些内容属于敏感操作，请谨慎使用。",
            font=("楷体", 9),
            fg="blue"
        )
        hint2.pack()

        hint3 = tk.Label(
            inner_frame,
            text="对于软件不可打开的问题，请确认是否安装了软件，并在“软件设置”中点击“一键获取工具位置”按钮。",
            font=("楷体", 9),
            fg="blue"
        )
        hint3.pack(pady=(0, 10))

        # 辅助函数：添加按钮组（自动处理内置命令、软件、网址、自定义图标）
        def add_button_group(title, fg_color, bg_color, items):
            if not items:
                return
            group = tk.LabelFrame(inner_frame, text=title, font=("楷体", 12), fg=fg_color)
            group.pack(fill=tk.X, padx=10, pady=5)
            slot = 0  # 真正放上去的按钮序号（被跳过的条目不留空格）
            for item in items:
                name = item["name"]
                kind = item["kind"]
                disabled = False
                cmd = None

                if kind == "系统":
                    action, is_sensitive = sys_actions.get(item["source"], (None, False))
                    if action is None:
                        disabled = True
                    else:
                        cmd = (lambda c=action: sensitive_open(c)) if is_sensitive else action
                elif kind == "网址":
                    url = item["target"]
                    if title == "ClassIsland":
                        is_test = item["source"] == "测试URL注册"
                        cmd = lambda u=url, t=is_test: open_classisland_url(u, t)
                    else:
                        cmd = lambda u=url: open_website(u)
                else:  # 软件
                    if title == "常用软件" and item["source"] == "Microsoft Store":
                        cmd = open_ms_store
                    elif toolbox_item_missing(item):
                        # 路径找不到就不在工具箱里显示（设置页会标红，配好路径后自动出现）
                        continue
                    elif item["builtin"] and not item["target"]:
                        cmd = lambda s=item["source"]: open_software(s)
                    else:
                        path = item["target"] or toolbox_item_path(item)
                        cmd = lambda n=name, p=path: open_custom_software(n, p)

                if disabled:
                    btn = tk.Button(group, text=name, bg=bg_color, font=("楷体", 10),
                                    width=btn_width, state=tk.DISABLED, fg="black")
                else:
                    btn = tk.Button(group, text=name, bg=bg_color, font=("楷体", 10),
                                    width=btn_width, fg="black")
                    btn.configure(command=lambda c=cmd: open_with_auto_close(c))
                btn._fixed_bg = True  # 保留彩色背景
                btn.grid(row=slot // 5, column=slot % 5, padx=5, pady=5, sticky="ew")
                slot += 1
            for col in range(5):
                group.grid_columnconfigure(col, weight=1)

        # 添加各组（自定义的软件/网址会自动并进对应类别）
        add_button_group("系统操作", "red", "#FF6B6B", category_items["系统操作"])
        add_button_group("系统工具", "#D4A017", "#FFD966", category_items["系统工具"])
        add_button_group("常用软件", "teal", "#9AD0F5", category_items["常用软件"])
        add_button_group("希沃软件", "green", "#A5D6A5", category_items["希沃软件"])
        add_button_group("ClassIsland", "#00BFFF", "#B0E0E6", category_items["ClassIsland"])
        add_button_group("常用网站", "purple", "#D8BFD8", category_items["常用网站"])

        # 底部留白
        tk.Frame(inner_frame, height=10).pack()

        enable_touch_scroll(main_canvas, inner_frame)
        configure_scroll_region()

        # 深色模式下把内容区（画布/分组/标签）也刷成深色。
        # 浅色模式不重复套用，保持和以前一模一样的观感。
        if _is_dark_mode:
            apply_theme_to_window(toolbox, True)
            # 提示文字原本是深蓝色，深色底上几乎看不清，换成浅蓝
            for _hint in (hint1, hint2, hint3):
                try:
                    _hint.configure(fg="#9CC7FF")
                except Exception:
                    pass

        activate_child_window(toolbox, root)

    toolbox_btn = tk.Button(
        new_btn_frame,
        text="工具箱",
        font=("楷体", 11),
        command=show_toolbox,
        width=10,
        height=1
    )
    toolbox_btn.pack(side=tk.LEFT, padx=5)

    def show_settings():
        """软件设置窗口"""
        global _SETTINGS_VALIDATE_FN, _SETTINGS_STATE
        _SETTINGS_STATE = {}
        _SETTINGS_VALIDATE_FN = None
        settings_win = tk.Toplevel(root)
        settings_win.withdraw()
        settings_win.title("设置")
        try:
            settings_win.iconbitmap("settings.ico")
        except Exception:
            pass
        
        # 尺寸按屏幕分辨率缩放并夹在屏幕内；位置沿用与主窗口右下对齐
        win_width = ui_px(750)
        win_height = ui_px(920)
        screen_width = settings_win.winfo_screenwidth()
        screen_height = settings_win.winfo_screenheight()
        win_width = min(win_width, max(360, screen_width - ui_px(20)))
        win_height = min(win_height, max(300, screen_height - ui_px(40)))
        settings_win.minsize(ui_px(560), ui_px(480))
        settings_win.resizable(True, True)
        place_toplevel(settings_win, 750, 920, align="bottom-right", parent=root)
        apply_theme_to_window(settings_win, _is_dark_mode)

        # 滚动区域
        # ---------- 辅助函数 ----------
        def update_setting_file(setting_name, new_value):
            """new_value 是纯值（不含【】）"""
            if not write_setting_value(setting_name, new_value):
                messagebox.showerror("写入失败", f"无法写入设置项：{setting_name}，请检查 settings.json 是否被占用。", parent=settings_win)
        
        def get_current_setting(setting_name):
            raw = read_setting_value(setting_name)
            if raw is None:
                return ""
            if raw.startswith("【") and raw.endswith("】"):
                return raw[1:-1]
            return raw
        
        # ---------- 界面布局 ----------
        # 预置主题配色与 ttk 全局样式（clam + AiO 样式）
        palette = refresh_ttk_styles()

        # 选项卡容器：常规 / 电源 / 定时关机 / 工具箱 / 安全
        notebook = ttk.Notebook(settings_win, style="AiO.TNotebook")
        notebook.grid(row=0, column=0, columnspan=2, sticky="nsew",
                      padx=ui_px(8), pady=ui_px(8))

        tab_常规 = tk.Frame(notebook, bg=palette["bg"])
        tab_关机 = tk.Frame(notebook, bg=palette["bg"])
        tab_工具箱 = tk.Frame(notebook, bg=palette["bg"])
        tab_安全 = tk.Frame(notebook, bg=palette["bg"])

        notebook.add(tab_常规, text="  常规  ")
        notebook.add(tab_关机, text="  定时电源计划  ")
        notebook.add(tab_工具箱, text="  工具箱  ")
        notebook.add(tab_安全, text="  安全与退出  ")

        # 每个选项卡内部都带垂直滚动，内容多时也不会被截断
        tab_canvases = {}

        def make_scrollable(parent, key):
            canvas = tk.Canvas(parent, highlightthickness=0, bg=palette["bg"])
            # 滚动条统一走 _canvas_scroll_command：它会把位置夹在内容两端，
            # 不会因为滚动范围算多了而把内容拖到顶端以外。
            # 系统原生滚动条（宽 20），深色时由 apply_scrollbar_theme 套深色样式
            vbar = tk.Scrollbar(parent, orient=tk.VERTICAL, width=ui_px(20),
                                bd=1, relief=tk.RAISED, highlightthickness=0,
                                takefocus=0,
                                command=lambda *a, c=canvas: _canvas_scroll_command(c, *a))
            canvas.configure(yscrollcommand=vbar.set)
            canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
            vbar.pack(side=tk.RIGHT, fill=tk.Y)

            holder = tk.Frame(canvas, bg=palette["bg"])
            window_id = canvas.create_window((0, 0), window=holder, anchor="nw")

            def _refresh_region(c=canvas, h=holder):
                # 顶部永远是 0，高度至少等于可视高度：内容不满屏时滚动条
                # 就是满的、拖不动，也就不会出现「已经在顶端还能往上滑」。
                try:
                    width = max(c.winfo_width(), h.winfo_reqwidth(), 1)
                    height = max(h.winfo_reqheight(), c.winfo_height(), 1)
                    c.configure(scrollregion=(0, 0, width, height))
                except Exception:
                    pass

            def _on_config(event, c=canvas):
                try:
                    c.itemconfigure(window_id, width=max(c.winfo_width(), 1))
                except Exception:
                    pass
                _refresh_region()

            holder.bind("<Configure>", lambda e: _refresh_region())
            canvas.bind("<Configure>", _on_config)
            canvas.bind("<MouseWheel>", lambda e, c=canvas: _canvas_on_wheel(c, e))
            vbar.bind("<MouseWheel>", lambda e, c=canvas: _canvas_on_wheel(c, e))
            tab_canvases[key] = (canvas, holder)
            return holder

        # 各选项卡的内容容器
        inner_frame = make_scrollable(tab_常规, "常规")
        body_关机 = make_scrollable(tab_关机, "关机")
        body_工具箱 = make_scrollable(tab_工具箱, "工具箱")
        body_安全 = make_scrollable(tab_安全, "安全")

        def section_title(parent, text):
            tk.Label(parent, text=text, font=("楷体", ui_font(15), "bold"),
                     bg=palette["bg"], fg=palette["fg"]).pack(
                anchor=tk.W, padx=ui_px(12), pady=(ui_px(10), ui_px(2)))

        def section_hint(parent, text):
            tk.Label(parent, text=text, font=("楷体", ui_font(11)),
                     bg=palette["bg"], fg="#3B7DD8", justify=tk.LEFT,
                     wraplength=ui_px(640)).pack(
                anchor=tk.W, padx=ui_px(22), pady=(0, ui_px(4)))


        # ---------------- 安全与退出 ----------------
        section_title(body_安全, "安全与退出")

        pwd_master_var = tk.BooleanVar(
            value=get_current_setting(PASSWORD_MASTER_SETTING) == "1")

        def save_pwd_setting(setting_name, var):
            update_setting_file(setting_name, "1" if var.get() else "0")

        scope_checks = []

        def refresh_scope_state():
            # 总开关关掉时，作用范围的勾选框置灰（值保留，下次打开还在）
            state = tk.NORMAL if pwd_master_var.get() else tk.DISABLED
            for chk in scope_checks:
                try:
                    chk.config(state=state)
                except Exception:
                    pass

        def on_master_toggle():
            # 勾上总开关：先弹窗设置一个新密码，设好才算启用
            if pwd_master_var.get():
                plain = ask_new_password(settings_win, "设置管理员密码")
                if not plain:
                    pwd_master_var.set(False)
                    refresh_scope_state()
                    return
                if not set_stored_password(plain):
                    messagebox.showerror(
                        "失败", "写入 settings.json 失败，请检查文件是否被占用。",
                        parent=settings_win)
                    pwd_master_var.set(False)
                    refresh_scope_state()
                    return
                _UNLOCKED_SCOPES.clear()
                save_pwd_setting(PASSWORD_MASTER_SETTING, pwd_master_var)
                refresh_scope_state()
                messagebox.showinfo(
                    "已启用", "密码保护已启用，管理员密码已设置。",
                    parent=settings_win)
                return

            # 取消勾选：先验证当前密码，通过后删除密码、关闭保护
            if get_stored_password():
                if not ask_password(settings_win, "请输入当前管理员密码："):
                    pwd_master_var.set(True)
                    refresh_scope_state()
                    return
            if not set_stored_password(""):
                messagebox.showerror(
                    "失败", "写入 settings.json 失败，请检查文件是否被占用。",
                    parent=settings_win)
                pwd_master_var.set(True)
                refresh_scope_state()
                return
            _UNLOCKED_SCOPES.clear()
            pwd_master_var.set(False)
            save_pwd_setting(PASSWORD_MASTER_SETTING, pwd_master_var)
            refresh_scope_state()
            messagebox.showinfo(
                "已关闭", "密码保护已关闭，管理员密码已删除。",
                parent=settings_win)

        def toggle_scope(setting_name, var):
            # 勾上是加严，直接生效；取消勾选是放松保护，需要密码
            if not var.get() and password_protection_enabled():
                if not ask_password(settings_win):
                    var.set(True)
                    return
            save_pwd_setting(setting_name, var)

        tk.Checkbutton(
            body_安全, text="启用密码保护",
            variable=pwd_master_var, command=on_master_toggle,
            font=("楷体", ui_font(12)), bg=palette["bg"], fg=palette["fg"],
            selectcolor=palette["indicator"],
            activebackground=palette["bg"]).pack(
            anchor=tk.W, padx=ui_px(22), pady=ui_px(3))

        section_title(body_安全, "作用范围")
        for scope_name, scope_setting in PASSWORD_SCOPES:
            scope_var = tk.BooleanVar(
                value=get_current_setting(scope_setting) == "1")
            chk = tk.Checkbutton(
                body_安全, text=scope_name, variable=scope_var,
                command=lambda sn=scope_setting, var=scope_var: toggle_scope(sn, var),
                font=("楷体", ui_font(12)), bg=palette["bg"],
                fg=palette["fg"], selectcolor=palette["indicator"],
                activebackground=palette["bg"])
            chk.pack(anchor=tk.W, padx=ui_px(44), pady=ui_px(2))
            scope_checks.append(chk)

        refresh_scope_state()

        def change_exit_password():
            """修改管理员密码：原密码 -> 新密码 -> 确认新密码。"""
            current_enc = get_current_setting("退出密码")
            try:
                current_plain = base64.b64decode(current_enc.encode("utf-8")).decode("utf-8")
            except Exception:
                current_plain = ""
            if not current_plain:
                messagebox.showinfo(
                    "提示",
                    "当前还没有设置管理员密码，直接输入新密码即可。",
                    parent=settings_win)

            win = tk.Toplevel(settings_win)
            win.withdraw()
            win.title("修改管理员密码")
            try:
                win.iconbitmap(get_icon_path("password.ico"))
            except Exception:
                pass
            win.transient(settings_win)
            win.resizable(False, False)

            tk.Label(win, text="修改管理员密码", font=("楷体", ui_font(14), "bold"),
                     bg=palette["bg"], fg=palette["fg"]).pack(
                pady=(ui_px(14), ui_px(6)))

            # 同样用 grid：中文标签要按文字宽度自适应，否则「确认新密码」会被裁
            rows = tk.Frame(win, bg=palette["bg"])
            rows.pack(pady=ui_px(4))

            def make_row(row_index, label_text):
                tk.Label(rows, text=label_text,
                         font=("楷体", ui_font(12)), bg=palette["bg"],
                         fg=palette["fg"]).grid(
                    row=row_index, column=0, sticky=tk.E, pady=ui_px(3))
                var = tk.StringVar(value="")
                tk.Entry(rows, show="*", width=18,
                         font=("楷体", ui_font(12)),
                         bg=palette["entry_bg"], fg=palette["entry_fg"],
                         insertbackground=palette["entry_fg"],
                         textvariable=var).grid(
                    row=row_index, column=1, padx=ui_px(6))
                return var

            old_var = make_row(0, "原密码：")
            new_var = make_row(1, "新密码：")
            confirm_var = make_row(2, "确认新密码：")

            def do_save():
                old = old_var.get()
                new = new_var.get()
                confirm = confirm_var.get()
                if current_plain and old != current_plain:
                    messagebox.showerror("错误", "原密码不正确", parent=win)
                    return
                if not new:
                    messagebox.showerror("错误", "新密码不能为空", parent=win)
                    return
                if new != confirm:
                    messagebox.showerror("错误", "两次输入的新密码不一致", parent=win)
                    return
                if set_stored_password(new):
                    _UNLOCKED_SCOPES.clear()
                    messagebox.showinfo("成功", "管理员密码已更新", parent=win)
                    win.destroy()
                else:
                    messagebox.showerror(
                        "失败", "写入 settings.json 失败，请检查文件是否被占用。",
                        parent=win)

            btn_row = tk.Frame(win, bg=palette["bg"])
            btn_row.pack(pady=(ui_px(10), ui_px(12)))
            tk.Button(btn_row, text="确定", font=("楷体", ui_font(11)),
                      width=8, pady=ui_px(3),
                      command=do_save).pack(side=tk.LEFT, padx=ui_px(6))
            tk.Button(btn_row, text="取消", font=("楷体", ui_font(11)),
                      width=8, pady=ui_px(3),
                      command=win.destroy).pack(side=tk.LEFT, padx=ui_px(6))

            win.update_idletasks()
            dialog_w = max(ui_px(420), win.winfo_reqwidth() + ui_px(28))
            dialog_h = win.winfo_reqheight() + ui_px(14)
            place_toplevel(win, dialog_w, dialog_h, align="center-parent",
                           parent=settings_win)
            apply_theme_to_window(win)
            activate_child_window(win, settings_win)

        def exit_program():
            """退出程序（受密码保护）。"""
            if not require_password("退出程序", settings_win):
                return
            try:
                settings_win.destroy()
            except Exception:
                pass
            try:
                root.destroy()
            except Exception:
                pass
            try:
                os._exit(0)
            except Exception:
                pass

        btn_row = tk.Frame(body_安全, bg=palette["bg"])
        btn_row.pack(anchor=tk.W, padx=ui_px(22), pady=(ui_px(14), ui_px(6)))
        tk.Button(btn_row, text="修改管理员密码", font=("楷体", ui_font(12)),
                  padx=ui_px(14), pady=ui_px(5),
                  command=change_exit_password).pack(side=tk.LEFT, padx=(0, ui_px(10)))

        btn_exit_app = tk.Button(btn_row, text="退出程序",
                                 font=("楷体", ui_font(12)),
                                 padx=ui_px(18), pady=ui_px(5),
                                 bg="#E53935", fg="#FFFFFF",
                                 activebackground="#C62828",
                                 activeforeground="#FFFFFF",
                                 command=exit_program)
        btn_exit_app._fixed_bg = True
        btn_exit_app.pack(side=tk.LEFT)
        section_title(inner_frame, "常规设置")
        section_hint(inner_frame, "改完后立即生效；带「重启生效」的项需要重新打开软件。")

        # 1. 开机自启动
        auto_start_var = tk.BooleanVar(value=has_app_startup_shortcut())
        def toggle_auto_start():
            if auto_start_var.get():
                if not create_startup_shortcut():
                    messagebox.showerror("设置失败", "创建开机自启快捷方式失败", parent=settings_win)
                    auto_start_var.set(False)
            else:
                # 取消开机自启动属于敏感操作：没通过密码就把勾选恢复回去
                if not require_password("取消开机自启动", settings_win):
                    auto_start_var.set(True)
                    return
                startup_folder = get_current_user_startup_folder()
                shortcut_path = os.path.join(startup_folder, "一体机U盘小助手.lnk")
                if os.path.exists(shortcut_path):
                    try:
                        os.remove(shortcut_path)
                    except Exception:
                        pass
        tk.Checkbutton(inner_frame, text="开机自启动", variable=auto_start_var,
                       command=toggle_auto_start, font=("楷体", ui_font(12)),
                       bg=palette["bg"], fg=palette["fg"],
                       selectcolor=palette["indicator"], activebackground=palette["bg"]
                       ).pack(anchor=tk.W, padx=ui_px(20), pady=2)

        # 2. 其他复选框
        chk_startup_check = tk.BooleanVar(value=get_current_setting("启动时检测是否已设置开机自启并弹窗（推荐）") == "1")
        chk_folder_check = tk.BooleanVar(value=get_current_setting("启动时检测程序所在文件夹并弹窗提示（推荐）") == "1")

        def make_check_callback(setting_name, var):
            def callback():
                update_setting_file(setting_name, "1" if var.get() else "0")
            return callback

        tk.Checkbutton(inner_frame, text="启动时检测是否已设置开机自启并弹窗", variable=chk_startup_check,
                       command=make_check_callback("启动时检测是否已设置开机自启并弹窗（推荐）", chk_startup_check),
                       font=("楷体", ui_font(12)), bg=palette["bg"], fg=palette["fg"],
                       selectcolor=palette["indicator"], activebackground=palette["bg"]
                       ).pack(anchor=tk.W, padx=ui_px(20), pady=2)
        tk.Checkbutton(inner_frame, text="启动时检测程序所在文件夹并弹窗提示", variable=chk_folder_check,
                       command=make_check_callback("启动时检测程序所在文件夹并弹窗提示（推荐）", chk_folder_check),
                       font=("楷体", ui_font(12)), bg=palette["bg"], fg=palette["fg"],
                       selectcolor=palette["indicator"], activebackground=palette["bg"]
                       ).pack(anchor=tk.W, padx=ui_px(20), pady=2)

        # 3. 窗口位置
        section_title(inner_frame, "窗口位置")
        section_hint(inner_frame, "位置偏移以所选位置为原点，向右为 +x、向下为 +y；修改后下次启动或点「立即应用」生效。")
        frame_pos = tk.Frame(inner_frame, bg=palette["bg"])
        frame_pos.pack(anchor=tk.W, padx=ui_px(20), pady=ui_px(5), fill=tk.X)
        tk.Label(frame_pos, text="窗口位置：", font=("楷体", ui_font(12)),
                 bg=palette["bg"], fg=palette["fg"]).pack(side=tk.LEFT)
        pos_values = ["左上角", "中上", "右上角", "左下角", "中下", "右下角",
                      "右下角（预留管家助手位置）"]
        pos_map = {"左上角": "1", "中上": "2", "右上角": "3", "左下角": "4",
                   "中下": "5", "右下角": "6", "右下角（预留管家助手位置）": "7"}
        rev_pos_map = {v: k for k, v in pos_map.items()}
        current_pos_code = get_current_setting("窗口位置")
        pos_var = tk.StringVar(value=rev_pos_map.get(current_pos_code, "右下角"))

        def pos_changed(event=None):
            update_setting_file("窗口位置", pos_map[pos_var.get()])

        pos_combo = ttk.Combobox(frame_pos, textvariable=pos_var, values=pos_values,
                                 state="readonly", width=22, style="AiO.TCombobox")
        pos_combo.pack(side=tk.LEFT, padx=ui_px(5))
        pos_combo.bind("<<ComboboxSelected>>", pos_changed)

        # 4. 位置偏移
        frame_offset = tk.Frame(inner_frame, bg=palette["bg"])
        frame_offset.pack(anchor=tk.W, padx=ui_px(20), pady=ui_px(5), fill=tk.X)
        tk.Label(frame_offset, text="位置偏移：  x：", font=("楷体", ui_font(12)),
                 bg=palette["bg"], fg=palette["fg"]).pack(side=tk.LEFT)

        offset_str = get_current_setting("位置偏移")
        try:
            offset_x, offset_y = map(int, offset_str.split(","))
        except Exception:
            offset_x, offset_y = 0, 0

        offset_x_var = tk.StringVar(value=str(offset_x))
        offset_y_var = tk.StringVar(value=str(offset_y))

        original_close = settings_win.protocol("WM_DELETE_WINDOW")

        def validate_offset(*args):
            x_str = offset_x_var.get().strip()
            y_str = offset_y_var.get().strip()
            try:
                x_val = int(x_str)
                y_val = int(y_str)
                if -screen_width <= x_val <= screen_width and -screen_height <= y_val <= screen_height:
                    update_setting_file("位置偏移", f"{x_val},{y_val}")
            except Exception:
                pass
            if _SETTINGS_VALIDATE_FN:
                _SETTINGS_VALIDATE_FN()

        offset_x_var.trace_add('write', validate_offset)
        offset_y_var.trace_add('write', validate_offset)

        spin_x = tk.Spinbox(frame_offset, from_=-screen_width, to=screen_width,
                            width=6, textvariable=offset_x_var,
                            font=("楷体", ui_font(12)), bg=palette["entry_bg"],
                            fg=palette["entry_fg"], insertbackground=palette["entry_fg"])
        spin_x.pack(side=tk.LEFT, padx=ui_px(2))
        spin_x.bind("<KeyRelease>", lambda e: validate_offset())
        tk.Label(frame_offset, text="  y：", font=("楷体", ui_font(12)),
                 bg=palette["bg"], fg=palette["fg"]).pack(side=tk.LEFT)
        spin_y = tk.Spinbox(frame_offset, from_=-screen_height, to=screen_height,
                            width=6, textvariable=offset_y_var,
                            font=("楷体", ui_font(12)), bg=palette["entry_bg"],
                            fg=palette["entry_fg"], insertbackground=palette["entry_fg"])
        spin_y.pack(side=tk.LEFT, padx=ui_px(2))
        spin_y.bind("<KeyRelease>", lambda e: validate_offset())

        def apply_position_now():
            try:
                apply_window_position(root, ui_px(380), ui_px(370))
                hide_from_taskbar(root)
            except Exception as e:
                messagebox.showerror("应用失败", f"无法应用窗口位置：{e}", parent=settings_win)

        tk.Button(frame_offset, text="立即应用", font=("楷体", ui_font(11)),
                  command=apply_position_now).pack(side=tk.LEFT, padx=ui_px(10))

        # 把校验需要的句柄写进模块级状态字典，供 _validate 读取；
        # _SETTINGS_VALIDATE_FN 在控件全部建好后才设置，避免 trace 在构建期间
        # 引用尚未绑定的名字
        _SETTINGS_STATE.update({
            "offset_x_var": offset_x_var,
            "offset_y_var": offset_y_var,
            "settings_win": settings_win,
            "original_close": original_close,
            "screen_width": screen_width,
            "screen_height": screen_height,
        })

        validate_offset()

        # 5. 外观（颜色模式 / 自定义颜色）
        section_title(inner_frame, "外观")
        frame_color_mode = tk.Frame(inner_frame, bg=palette["bg"])
        frame_color_mode.pack(anchor=tk.W, padx=ui_px(20), pady=ui_px(5), fill=tk.X)
        tk.Label(frame_color_mode, text="颜色模式：", font=("楷体", ui_font(12)),
                 bg=palette["bg"], fg=palette["fg"]).pack(side=tk.LEFT)
        color_mode_var = tk.StringVar(value=get_current_setting("颜色模式"))

        def color_mode_changed():
            mode = color_mode_var.get()
            update_setting_file("颜色模式", mode)
            custom_color_btn.config(state=(tk.NORMAL if mode == "2" else tk.DISABLED))
            refresh_theme()

        tk.Radiobutton(frame_color_mode, text="浅色", variable=color_mode_var, value="1",
                       command=color_mode_changed, font=("楷体", ui_font(11)),
                       bg=palette["bg"], fg=palette["fg"],
                       selectcolor=palette["indicator"], activebackground=palette["bg"]
                       ).pack(side=tk.LEFT, padx=2)
        tk.Radiobutton(frame_color_mode, text="深色", variable=color_mode_var, value="0",
                       command=color_mode_changed, font=("楷体", ui_font(11)),
                       bg=palette["bg"], fg=palette["fg"],
                       selectcolor=palette["indicator"], activebackground=palette["bg"]
                       ).pack(side=tk.LEFT, padx=2)
        tk.Radiobutton(frame_color_mode, text="自定义颜色", variable=color_mode_var, value="2",
                       command=color_mode_changed, font=("楷体", ui_font(11)),
                       bg=palette["bg"], fg=palette["fg"],
                       selectcolor=palette["indicator"], activebackground=palette["bg"]
                       ).pack(side=tk.LEFT, padx=2)

        frame_custom_color = tk.Frame(inner_frame, bg=palette["bg"])
        frame_custom_color.pack(anchor=tk.W, padx=ui_px(20), pady=ui_px(5), fill=tk.X)
        tk.Label(frame_custom_color, text="自定义颜色：", font=("楷体", ui_font(12)),
                 bg=palette["bg"], fg=palette["fg"]).pack(side=tk.LEFT)
        custom_color_var = tk.StringVar(value=get_current_setting("自定义颜色") or "#caffff")

        def choose_color():
            from tkinter import colorchooser
            initial = custom_color_var.get() or "#caffff"
            if not initial.startswith("#"):
                initial = "#caffff"
            result = colorchooser.askcolor(title="选择颜色", parent=settings_win,
                                           initialcolor=initial)
            # 用户点取消时 result 为 (None, None)，必须判断，否则会写入非法颜色
            if not result or not result[1]:
                return
            hex_color = result[1]
            custom_color_var.set(hex_color)
            update_setting_file("自定义颜色", hex_color)
            try:
                custom_color_btn.config(bg=hex_color, text=hex_color)
            except Exception:
                pass
            refresh_theme()

        custom_color_btn = tk.Button(frame_custom_color, text=custom_color_var.get(),
                                     bg=custom_color_var.get(), width=12,
                                     font=("楷体", ui_font(11)), command=choose_color)
        custom_color_btn.pack(side=tk.LEFT, padx=ui_px(5))
        if color_mode_var.get() != "2":
            custom_color_btn.config(state=tk.DISABLED)


        # ---------- 不透明度（常规选项卡）----------
        section_title(inner_frame, "不透明度")
        auto_alpha_var = tk.BooleanVar(value=get_current_setting("是否自动调整不透明度（推荐）") == "1")

        def auto_alpha_changed():
            update_setting_file("是否自动调整不透明度（推荐）", "1" if auto_alpha_var.get() else "0")
            inactive_alpha_slider.config(state=(tk.NORMAL if auto_alpha_var.get() else tk.DISABLED))
            refresh_window_alpha()

        tk.Checkbutton(inner_frame, text="自动调整不透明度（不操作时变淡）", variable=auto_alpha_var,
                       command=auto_alpha_changed, font=("楷体", ui_font(12)),
                       bg=palette["bg"], fg=palette["fg"],
                       selectcolor=palette["indicator"], activebackground=palette["bg"]
                       ).pack(anchor=tk.W, padx=ui_px(20), pady=2)

        frame_inactive = tk.Frame(inner_frame, bg=palette["bg"])
        frame_inactive.pack(anchor=tk.W, padx=ui_px(20), pady=ui_px(5), fill=tk.X)
        tk.Label(frame_inactive, text="无操作不透明度：", font=("楷体", ui_font(12)),
                 bg=palette["bg"], fg=palette["fg"]).pack(side=tk.LEFT)
        inactive_alpha_val = get_current_setting("设置的不透明度")
        try:
            inactive_alpha = int(str(inactive_alpha_val).rstrip('%'))
        except Exception:
            inactive_alpha = 80
        inactive_alpha_var = tk.IntVar(value=inactive_alpha)

        def inactive_alpha_changed(val=None):
            val = inactive_alpha_var.get()
            update_setting_file("设置的不透明度", f"{val}%")
            inactive_label.config(text=f"{val}%")
            refresh_window_alpha()

        inactive_alpha_slider = tk.Scale(frame_inactive, from_=10, to=100, orient=tk.HORIZONTAL,
                                        variable=inactive_alpha_var, command=inactive_alpha_changed,
                                        length=ui_px(200), font=("楷体", ui_font(10)))
        inactive_alpha_slider.pack(side=tk.LEFT, padx=ui_px(5))
        inactive_label = tk.Label(frame_inactive, text=f"{inactive_alpha}%", width=4,
                                  font=("楷体", ui_font(11)), bg=palette["bg"], fg=palette["fg"])
        inactive_label.pack(side=tk.LEFT)
        if not auto_alpha_var.get():
            inactive_alpha_slider.config(state=tk.DISABLED)

        frame_normal = tk.Frame(inner_frame, bg=palette["bg"])
        frame_normal.pack(anchor=tk.W, padx=ui_px(20), pady=ui_px(5), fill=tk.X)
        tk.Label(frame_normal, text="正常不透明度：", font=("楷体", ui_font(12)),
                 bg=palette["bg"], fg=palette["fg"]).pack(side=tk.LEFT)
        normal_alpha_val = get_current_setting("正常的不透明度")
        try:
            normal_alpha = int(str(normal_alpha_val).rstrip('%'))
        except Exception:
            normal_alpha = 95
        normal_alpha_var = tk.IntVar(value=normal_alpha)

        def normal_alpha_changed(val=None):
            val = normal_alpha_var.get()
            update_setting_file("正常的不透明度", f"{val}%")
            normal_label.config(text=f"{val}%")
            refresh_window_alpha()

        normal_slider = tk.Scale(frame_normal, from_=10, to=100, orient=tk.HORIZONTAL,
                                 variable=normal_alpha_var, command=normal_alpha_changed,
                                 length=ui_px(200), font=("楷体", ui_font(10)))
        normal_slider.pack(side=tk.LEFT, padx=ui_px(5))
        normal_label = tk.Label(frame_normal, text=f"{normal_alpha}%", width=4,
                                font=("楷体", ui_font(11)), bg=palette["bg"], fg=palette["fg"])
        normal_label.pack(side=tk.LEFT)

        # ---------- 定时电源计划选项卡 ----------
        section_title(body_关机, "定时电源计划")

        plans_frame = tk.Frame(body_关机, bg=palette["bg"])
        plans_frame.pack(fill=tk.X, padx=ui_px(18), pady=ui_px(2))

        # 每行一个计划：(小时变量, 分钟变量)
        plan_vars = []
        _SETTINGS_STATE["shutdown_plan_vars"] = plan_vars

        def spin_number(text, upper):
            """把输入框里的文字化成 0..upper 的整数，空值/乱码/越界都不会报错。"""
            try:
                value = int(str(text).strip())
            except Exception:
                return 0
            if value < 0:
                return 0
            if value > upper:
                return upper
            return value

        def row_time_values():
            """界面上每一行的时间（只看输入框）。"""
            values = []
            for hour_var, minute_var in plan_vars:
                values.append(format_clock(spin_number(hour_var.get(), 23),
                                           spin_number(minute_var.get(), 59)))
            return values

        def current_plans():
            """界面上每一行的完整计划：时间取输入框，类型/星期沿用文件里的。"""
            stored = read_power_plans()
            plans = []
            for index, value in enumerate(row_time_values()):
                base = stored[index] if index < len(stored) else None
                plans.append({
                    "时间": value,
                    "类型": (base or {}).get("类型", POWER_PLAN_DEFAULT_KIND),
                    "星期": list((base or {}).get("星期")
                                or POWER_PLAN_ALL_WEEKDAYS),
                })
            return plans

        def persist_time_plans():
            write_power_plans(current_plans())

        def apply_plan_changes(index, kind=None, weekdays=None):
            """改某一条的电源类型 / 星期范围（「更多」窗口里用）。"""
            plans = current_plans()
            if not (0 <= index < len(plans)):
                return
            if kind in POWER_PLAN_KIND_KEYS:
                plans[index]["类型"] = kind
            if weekdays is not None:
                days = sorted({int(day) for day in weekdays
                               if str(day).isdigit() and 0 <= int(day) <= 6})
                plans[index]["星期"] = days or list(POWER_PLAN_ALL_WEEKDAYS)
            write_power_plans(plans)
            rebuild_plan_rows()

        def suggest_new_plan():
            """新计划的建议时间：已有计划就往后推 1 小时，否则下一个整点。"""
            existing = []
            for value in row_time_values():
                parsed = parse_clock_text(value)
                if parsed:
                    existing.append(parsed)
            if existing:
                hour, minute = max(existing)
                return format_clock((hour + 1) % 24, minute)
            now = datetime.datetime.now()
            return format_clock((now.hour + 1) % 24, 0)

        def attach_spin_guard(spin, var, upper):
            """防错：只能输入数字；空值、越界、乱敲的都自动纠正，绝不抛异常。"""
            def allow(proposed):
                return proposed == "" or (proposed.isdigit()
                                          and len(proposed) <= 2)

            spin.configure(validate="key",
                           validatecommand=(spin.register(allow), "%P"))

            def normalize(_event=None):
                text = str(var.get()).strip()
                value = spin_number(text, upper)
                if text != "%02d" % value:
                    var.set("%02d" % value)
                persist_time_plans()

            def normalize_later(_event=None):
                # 微调按钮 / 上下方向键改完数值后，等 Tk 处理完再补齐成两位
                spin.after_idle(normalize)

            def on_change(*_args):
                # 一旦出现合法的两位数字就立刻写回设置文件
                text = str(var.get()).strip()
                if text.isdigit() and len(text) == 2:
                    persist_time_plans()

            var.trace_add("write", on_change)
            spin.bind("<FocusOut>", normalize)
            spin.bind("<Return>", normalize)
            spin.bind("<Up>", normalize_later)
            spin.bind("<Down>", normalize_later)
            spin.bind("<ButtonRelease-1>", normalize_later)

            def on_pointer_press(_event=None):
                # 手指/触控笔点进来才弹键盘，用鼠标点不弹
                if is_touch_input():
                    spin.after(80, show_touch_keyboard)

            spin.bind("<ButtonPress-1>", on_pointer_press, add="+")

        def make_time_spinners(parent, hour_var, minute_var):
            """小时、分钟两个数值输入框（可手打数字，也可用上下按钮微调）。"""
            hour_spin = tk.Spinbox(parent, from_=0, to=23, width=4,
                                   textvariable=hour_var, justify="center",
                                   format="%02.0f",
                                   font=("楷体", ui_font(13)),
                                   bg=palette["entry_bg"],
                                   fg=palette["entry_fg"],
                                   buttonbackground=palette["bg"],
                                   insertbackground=palette["entry_fg"],
                                   highlightbackground=palette["border"],
                                   highlightcolor=palette["select_bg"])
            hour_spin.pack(side=tk.LEFT, padx=ui_px(2), ipady=ui_px(6))
            tk.Label(parent, text="时", font=("楷体", ui_font(11)),
                     bg=palette["bg"], fg=palette["fg"]
                     ).pack(side=tk.LEFT, padx=ui_px(3))

            minute_spin = tk.Spinbox(parent, from_=0, to=59, width=4,
                                     textvariable=minute_var, justify="center",
                                     format="%02.0f",
                                     font=("楷体", ui_font(13)),
                                     bg=palette["entry_bg"],
                                     fg=palette["entry_fg"],
                                     buttonbackground=palette["bg"],
                                     insertbackground=palette["entry_fg"],
                                     highlightbackground=palette["border"],
                                     highlightcolor=palette["select_bg"])
            minute_spin.pack(side=tk.LEFT, padx=ui_px(2), ipady=ui_px(6))
            tk.Label(parent, text="分", font=("楷体", ui_font(11)),
                     bg=palette["bg"], fg=palette["fg"]
                     ).pack(side=tk.LEFT, padx=(ui_px(3), ui_px(10)))

            attach_spin_guard(hour_spin, hour_var, 23)
            attach_spin_guard(minute_spin, minute_var, 59)
            return hour_spin, minute_spin

        def move_plan(index, delta):
            """把第 index 条与相邻的一条交换位置（列表顺序就是显示顺序）。"""
            plans = current_plans()
            target = index + delta
            if not (0 <= index < len(plans)) or not (0 <= target < len(plans)):
                return
            plans[index], plans[target] = plans[target], plans[index]
            write_power_plans(plans)
            rebuild_plan_rows()

        def remove_plan(index):
            plans = current_plans()
            if 0 <= index < len(plans):
                plans.pop(index)
            write_power_plans(plans)
            rebuild_plan_rows()

        def add_plan():
            plans = current_plans()
            plans.append(power_plan_new(suggest_new_plan()))
            write_power_plans(plans)
            rebuild_plan_rows()

        def show_plan_options(index):
            """「更多」：电源类型、星期范围、删除计划。"""
            plans = current_plans()
            if not (0 <= index < len(plans)):
                return
            plan = plans[index]
            win = tk.Toplevel(settings_win)
            win.withdraw()
            win.title("更多设置")
            win.iconbitmap(get_icon_path("settings.ico"))
            win.resizable(True, True)

            body = tk.Frame(win, bg=palette["bg"])
            body.pack(fill=tk.BOTH, expand=True, padx=ui_px(20),
                      pady=ui_px(14))

            tk.Label(body, text="电源类型", font=("楷体", ui_font(12)),
                     bg=palette["bg"], fg=palette["fg"]).pack(anchor=tk.W)
            kind_labels = [name for _key, name in POWER_PLAN_KINDS]
            kind_var = tk.StringVar(value=power_plan_kind_label(plan["类型"]))
            kind_box = ttk.Combobox(body, textvariable=kind_var,
                                    values=kind_labels, state="readonly",
                                    width=14, font=("楷体", ui_font(12)),
                                    style="AiO.TCombobox")
            kind_box.pack(anchor=tk.W, pady=(ui_px(3), ui_px(12)))

            tk.Label(body, text="星期范围", font=("楷体", ui_font(12)),
                     bg=palette["bg"], fg=palette["fg"]).pack(anchor=tk.W)
            weekday_row = tk.Frame(body, bg=palette["bg"])
            weekday_row.pack(anchor=tk.W, pady=(ui_px(3), ui_px(14)))
            weekday_vars = []
            weekday_checks = []
            guard = {"busy": False}

            def push_changes(*_args):
                if guard["busy"]:
                    return
                guard["busy"] = True
                try:
                    chosen = [day for day, var in enumerate(weekday_vars)
                              if bool(var.get())]
                    if not chosen:
                        # 一天都不勾就没法执行，自动回退成全选。
                        # 这里不能在勾选框自己的回调里同步改它（Tk 内部状态会错乱），
                        # 放到空闲时再统一勾上。
                        guard["busy"] = False
                        weekday_row.after_idle(
                            lambda: recheck_all(index, kind_var))
                        return
                    apply_plan_changes(
                        index,
                        kind=power_plan_kind_from_label(kind_var.get()),
                        weekdays=chosen)
                finally:
                    guard["busy"] = False

            for day, name in enumerate(WEEKDAY_LABELS):
                var = tk.BooleanVar(value=day in plan["星期"])
                chk = tk.Checkbutton(weekday_row, text="周" + name, variable=var,
                                     font=("楷体", ui_font(11)),
                                     bg=palette["bg"], fg=palette["fg"],
                                     activebackground=palette["bg"],
                                     activeforeground=palette["fg"],
                                     selectcolor=palette["indicator"],
                                     highlightthickness=0, bd=0)
                chk.pack(side=tk.LEFT, padx=ui_px(3))
                # 控件内部的勾选状态要和变量对齐，不然点它可能点不动
                if day in plan["星期"]:
                    chk.select()
                else:
                    chk.deselect()
                weekday_vars.append(var)
                weekday_checks.append(chk)

            def recheck_all(plan_index, kind_variable):
                """一天都没勾时的兜底：全部勾上再写盘。"""
                guard["busy"] = True
                try:
                    for chk in weekday_checks:
                        chk.select()
                finally:
                    guard["busy"] = False
                apply_plan_changes(
                    plan_index,
                    kind=power_plan_kind_from_label(kind_variable.get()),
                    weekdays=list(POWER_PLAN_ALL_WEEKDAYS))
            kind_box.bind("<<ComboboxSelected>>", push_changes)
            for var in weekday_vars:
                var.trace_add("write", push_changes)

            def delete_and_close(_event=None):
                win.destroy()
                remove_plan(index)

            button_row = tk.Frame(body, bg=palette["bg"])
            button_row.pack(fill=tk.X)
            delete_btn = tk.Button(button_row, text="删除计划",
                                   font=("楷体", ui_font(12)),
                                   bg="#E53935", fg="#FFFFFF",
                                   activebackground="#C62828",
                                   activeforeground="#FFFFFF",
                                   highlightbackground="#E53935",
                                   relief=tk.RAISED, bd=1,
                                   padx=ui_px(16), pady=ui_px(7),
                                   command=delete_and_close)
            # 固定底色，免得套用主题时又被刷成窗口色
            delete_btn._fixed_bg = True
            delete_btn.pack(side=tk.LEFT)

            win.update_idletasks()
            width = max(ui_px(430), win.winfo_reqwidth() + ui_px(30))
            height = win.winfo_reqheight() + ui_px(16)
            place_toplevel(win, width, height, align="center-parent",
                           parent=settings_win)
            apply_theme_to_window(win)
            activate_child_window(win, settings_win)

        def rebuild_plan_rows():
            # 颜色模式可能在窗口打开后被改过，这里按当前主题重取一次调色板；
            # 否则重建出来的行还是旧配色（深色窗口上会突然出现一块浅色）。
            nonlocal palette
            palette = refresh_ttk_styles()
            for child in plans_frame.winfo_children():
                child.destroy()
            del plan_vars[:]

            plans = read_power_plans()
            total_plans = len(plans)
            for index, plan in enumerate(plans, start=1):
                hour, minute = parse_clock_text(plan["时间"]) or (8, 0)
                hour_var = tk.StringVar(value="%02d" % hour)
                minute_var = tk.StringVar(value="%02d" % minute)
                plan_vars.append((hour_var, minute_var))

                # 一行放：序号 + 时间 + 上移/下移/更多；
                # 电源类型、星期范围和删除都在「更多」窗口里。
                row = tk.Frame(plans_frame, bg=palette["bg"])
                row.pack(anchor=tk.W, fill=tk.X, pady=ui_px(5))

                # 左边就是序号
                tk.Label(row, text=str(index), width=3, anchor=tk.W,
                         font=("楷体", ui_font(13)), bg=palette["bg"],
                         fg=palette["fg"]).pack(side=tk.LEFT)

                make_time_spinners(row, hour_var, minute_var)

                # 手动排序：第一行不能上移，最后一行不能下移（按钮小一些）
                for move_label, move_delta in (("上移", -1), ("下移", 1)):
                    move_btn = tk.Button(
                        row, text=move_label,
                        font=("楷体", ui_font(11)),
                        bg=palette["bg"], fg=palette["fg"],
                        activebackground=palette["hover_bg"],
                        activeforeground=palette["fg"],
                        disabledforeground="#9A9A9A",
                        highlightbackground=palette["bg"],
                        padx=ui_px(6), pady=ui_px(3),
                        command=lambda i=index - 1, d=move_delta:
                        move_plan(i, d))
                    if (move_delta < 0 and index <= 1) or (
                            move_delta > 0 and index >= total_plans):
                        move_btn.configure(state=tk.DISABLED)
                    move_btn.pack(side=tk.LEFT, padx=(ui_px(4), 0))

                # 「更多」：电源类型 + 星期范围 + 删除计划
                more_btn = tk.Button(
                    row, text="更多", font=("楷体", ui_font(11)),
                    bg=palette["bg"], fg=palette["fg"],
                    activebackground=palette["hover_bg"],
                    activeforeground=palette["fg"],
                    highlightbackground=palette["bg"],
                    padx=ui_px(8), pady=ui_px(3),
                    command=lambda i=index - 1: show_plan_options(i))
                more_btn.pack(side=tk.LEFT, padx=(ui_px(6), 0))

            if not plan_vars:
                tk.Label(plans_frame, text="（当前没有定时电源计划）",
                         font=("楷体", ui_font(11)), bg=palette["bg"],
                         fg="#3B7DD8").pack(anchor=tk.W, padx=ui_px(2),
                                            pady=ui_px(2))

        tk.Button(body_关机, text="＋ 添加定时电源计划",
                  font=("楷体", ui_font(12)),
                  bg=palette["bg"], fg=palette["fg"],
                  activebackground=palette["hover_bg"],
                  activeforeground=palette["fg"],
                  highlightbackground=palette["bg"],
                  padx=ui_px(18), pady=ui_px(9),
                  command=add_plan).pack(anchor=tk.W, padx=ui_px(18),
                                         pady=(ui_px(10), ui_px(6)))

        rebuild_plan_rows()

        # 完整版校验函数已提升到模块级：_validate()

        if _SETTINGS_VALIDATE_FN:
            _SETTINGS_VALIDATE_FN()

        # ---------- 工具箱选项卡 ----------
        section_title(body_工具箱, "工具箱")

        # 一键获取工具位置（绿色按钮，放在这一页最上面）
        toolbox_auto_row = tk.Frame(body_工具箱, bg=palette["bg"])
        toolbox_auto_row.pack(fill=tk.X, padx=ui_px(20), pady=(ui_px(2), 0))
        toolbox_auto_btn = tk.Button(
            toolbox_auto_row, text="一键获取工具位置",
            font=("楷体", ui_font(12), "bold"),
            bg="#4CAF50", fg="#FFFFFF",
            activebackground="#43A047", activeforeground="#FFFFFF",
            padx=ui_px(12), pady=ui_px(4),
            command=lambda: toolbox_auto_locate())
        toolbox_auto_btn.pack(side=tk.LEFT)
        toolbox_auto_btn._fixed_bg = True

        section_hint(body_工具箱,
                     "软件第一次用之前先点一下「一键获取工具位置」：程序会自动在注册表和默认安装目录里"
                     "找软件路径并填好。找不到路径的条目会在下面的列表里标红，勾上它再点「配置路径」"
                     "就能单独指定。勾选左边的方框可以选择条目（点名字不会选中），下面一排按钮对"
                     "勾选的条目批量生效。")

        toolbox_cat_row = tk.Frame(body_工具箱, bg=palette["bg"])
        toolbox_cat_row.pack(fill=tk.X, padx=ui_px(20), pady=(ui_px(4), 0))
        tk.Label(toolbox_cat_row, text="类别：", font=("楷体", ui_font(12)),
                 bg=palette["bg"], fg=palette["fg"]).pack(side=tk.LEFT)
        toolbox_category_var = tk.StringVar(value=TOOLBOX_CATEGORIES[0])
        toolbox_category_box = ttk.Combobox(toolbox_cat_row,
                                            textvariable=toolbox_category_var,
                                            values=list(TOOLBOX_CATEGORIES),
                                            state="readonly", width=13,
                                            font=("楷体", ui_font(12)),
                                            style="AiO.TCombobox")
        toolbox_category_box.pack(side=tk.LEFT, padx=ui_px(4))
        toolbox_summary_label = tk.Label(toolbox_cat_row, text="",
                                         font=("楷体", ui_font(11)),
                                         bg=palette["bg"], fg=palette["fg"])
        toolbox_summary_label.pack(side=tk.LEFT, padx=ui_px(10))

        def toolbox_current_category():
            current = toolbox_category_var.get()
            return current if current in TOOLBOX_CATEGORIES else TOOLBOX_CATEGORIES[0]

        # 列表区：每行 = 复选框 + 名称 + 状态。
        # 点名字不会选中，只有左边的复选框能选，方便批量操作。
        toolbox_list_holder = tk.Frame(body_工具箱, bg=palette["entry_bg"],
                                       bd=1, relief=tk.SOLID, highlightthickness=0)
        toolbox_list_holder.pack(fill=tk.X, padx=ui_px(20), pady=ui_px(4))

        toolbox_empty_label = tk.Label(toolbox_list_holder,
                                       text="（这个类别里没有条目）",
                                       font=("楷体", ui_font(12)),
                                       bg=palette["entry_bg"],
                                       fg=palette["entry_fg"], anchor="w")
        toolbox_empty_label.pack(anchor="w", padx=ui_px(10), pady=ui_px(8))

        toolbox_items = []
        toolbox_rows = []        # [(条目, 复选框, BooleanVar), ...]
        toolbox_checked = set()  # 勾选的键（刷新后保留）

        def toolbox_item_key(item):
            """条目的稳定标识：内置按原始名称，自定义按名称+目标。"""
            if item["builtin"]:
                return ("B", item["source"])
            return ("C", item["name"], item["target"])

        def toolbox_marked_items():
            return [item for item in toolbox_items
                    if toolbox_item_key(item) in toolbox_checked]

        def toolbox_one_marked():
            marked = toolbox_marked_items()
            return marked[0] if len(marked) == 1 else None

        def toolbox_status_text(item):
            """列表右侧的状态文字（颜色跟着状态走）。"""
            if item["missing"]:
                return "路径异常 · 勾上后点「配置路径」", "#E53935"
            if item.get("hidden"):
                return "已隐藏", palette["disabled_fg"]
            if not item["builtin"]:
                return "自定义", palette["entry_fg"]
            if item["overridden"]:
                return "已修改", palette["entry_fg"]
            return "内置", palette["entry_fg"]

        def on_row_toggle(key, var):
            if var.get():
                toolbox_checked.add(key)
            else:
                toolbox_checked.discard(key)
            update_toolbox_buttons()
            update_toolbox_summary()

        def update_toolbox_summary():
            category = toolbox_current_category()
            state = read_toolbox_config()
            hidden_count = sum(1 for item in toolbox_items if item.get("hidden"))
            missing_count = sum(1 for item in toolbox_items if item["missing"])
            text = "共 %d 个" % len(toolbox_items)
            if hidden_count:
                text += "，已隐藏 %d 个" % hidden_count
            if missing_count:
                text += "，路径异常 %d 个" % missing_count
            toolbox_summary_label.config(text=text)

        def refresh_toolbox_list(select_name=None):
            nonlocal toolbox_items
            category = toolbox_current_category()
            state = read_toolbox_config()
            toolbox_items = get_toolbox_items(category, state, include_hidden=True)
            for row_widget in toolbox_rows:
                try:
                    row_widget[0].destroy()
                except Exception:
                    pass
            toolbox_rows.clear()
            # 只保留还在列表里的勾选键
            alive = set(toolbox_item_key(item) for item in toolbox_items)
            for key in list(toolbox_checked):
                if key not in alive:
                    toolbox_checked.discard(key)
            toolbox_empty_label.pack_forget()
            if not toolbox_items:
                toolbox_empty_label.pack(anchor="w", padx=ui_px(10), pady=ui_px(8))
            for item in toolbox_items:
                key = toolbox_item_key(item)
                row = tk.Frame(toolbox_list_holder, bg=palette["entry_bg"])
                row.pack(fill=tk.X)
                var = tk.BooleanVar(value=(key in toolbox_checked))
                check = tk.Checkbutton(row, variable=var, onvalue=True, offvalue=False,
                                       bg=palette["entry_bg"],
                                       activebackground=palette["entry_bg"],
                                       selectcolor=palette["indicator"],
                                       highlightthickness=0, bd=0,
                                       command=lambda k=key, v=var: on_row_toggle(k, v))
                check.pack(side=tk.LEFT, padx=(ui_px(6), ui_px(2)), pady=ui_px(6))
                status_text, status_fg = toolbox_status_text(item)
                tk.Label(row, text=status_text, font=("楷体", ui_font(10)),
                         bg=palette["entry_bg"], fg=status_fg,
                         anchor="e").pack(side=tk.RIGHT, padx=(ui_px(6), ui_px(10)))
                if item["missing"]:
                    name_fg = "#E53935"
                elif item.get("hidden"):
                    name_fg = palette["disabled_fg"]
                else:
                    name_fg = palette["entry_fg"]
                name_text = item["name"]
                if select_name and name_text == select_name:
                    name_text = "▶ " + name_text
                tk.Label(row, text=name_text, font=("楷体", ui_font(13)),
                         bg=palette["entry_bg"], fg=name_fg,
                         anchor="w").pack(side=tk.LEFT, fill=tk.X,
                                          expand=True, pady=ui_px(4))
                toolbox_rows.append((row, check, var))
            update_toolbox_summary()
            update_toolbox_buttons()

        def toolbox_mark_only(item):
            """把某个条目设为唯一勾选项（刷新后选中它）。"""
            toolbox_checked.clear()
            toolbox_checked.add(toolbox_item_key(item))

        def toolbox_auto_locate():
            """一键获取工具位置：自动补齐所有找不到路径的软件。"""
            filled, missing = auto_get_tool_paths()
            refresh_toolbox_list()
            lines = []
            if filled:
                lines.append("已自动填好 %d 个：" % len(filled))
                for name, path in filled.items():
                    lines.append("· %s → %s" % (name, path))
            if missing:
                lines.append("")
                lines.append("还有 %d 个没找到（可以在列表里标红的那几条上点「配置路径」手动指定）："
                             % len(missing))
                lines.append("· " + "、".join(missing))
            if not filled and not missing:
                lines.append("所有软件的路径都已经配置好了，不需要再获取。")
            messagebox.showinfo("一键获取工具位置", "\n".join(lines),
                                parent=settings_win)

        def toolbox_edit_dialog(category, item=None):
            """常用软件 / 常用网站的添加与修改对话框；item 为 None 表示新增。"""
            is_site = (category == "常用网站")
            win = tk.Toplevel(settings_win)
            win.withdraw()
            win.title(("修改" if item else "添加") + ("网站" if is_site else "软件"))
            win.transient(settings_win)
            win.resizable(False, False)
            place_toplevel(win, 470, 340, align="center-parent", parent=settings_win)

            tk.Label(win, text="名称：", font=("楷体", ui_font(12)),
                     bg=palette["bg"], fg=palette["fg"]).pack(pady=(ui_px(12), 0))
            name_var = tk.StringVar(value=(item["name"] if item else ""))
            name_entry = tk.Entry(win, width=40, font=("楷体", ui_font(12)),
                                  bg=palette["entry_bg"], fg=palette["entry_fg"],
                                  textvariable=name_var)
            name_entry.pack(pady=ui_px(4))

            if is_site:
                target_title = "链接（http 或 https）："
                initial_target = item["target"] if item else ""
            else:
                target_title = "程序路径（exe 或 lnk）："
                if item and item["builtin"]:
                    initial_target = toolbox_setting_path(item["source"])
                else:
                    initial_target = item["target"] if item else ""
            tk.Label(win, text=target_title, font=("楷体", ui_font(12)),
                     bg=palette["bg"], fg=palette["fg"]).pack(pady=(ui_px(6), 0))
            target_var = tk.StringVar(value=initial_target or "")
            target_entry = tk.Entry(win, width=52, font=("楷体", ui_font(12)),
                                    bg=palette["entry_bg"], fg=palette["entry_fg"],
                                    textvariable=target_var)
            target_entry.pack(pady=ui_px(4))

            if not is_site:
                def browse():
                    from tkinter import filedialog
                    path = filedialog.askopenfilename(
                        title="选择程序", parent=win,
                        filetypes=[("可执行文件", "*.exe"), ("快捷方式", "*.lnk"),
                                   ("所有文件", "*.*")])
                    if path:
                        target_var.set(path.replace('/', '\\'))

                tk.Button(win, text="浏览程序…", font=("楷体", ui_font(11)),
                          command=browse).pack(pady=(0, ui_px(2)))

            def do_save():
                new_name = name_var.get().strip()
                new_target = target_var.get().strip()
                if not new_name:
                    messagebox.showerror("错误", "名称不能为空", parent=win)
                    return
                if not new_target:
                    messagebox.showerror("错误", "地址或路径不能为空", parent=win)
                    return
                if is_site and not new_target.lower().startswith(("http://", "https://")):
                    new_target = "https://" + new_target
                state = read_toolbox_config()
                if item is None:
                    state["custom"].append((new_name, "网址" if is_site else "软件",
                                            new_target))
                elif item["builtin"]:
                    source = item["source"]
                    state["overrides"] = [o for o in state["overrides"]
                                          if not (o[0] == category and o[1] == source)]
                    saved_name = "" if new_name == source else new_name
                    if item["kind"] == "软件":
                        # 软件的路径统一写进设置项（和「一键获取工具位置」一致），
                        # 这样设置页里能看到、下次「一键获取」也不会再覆盖它。
                        if new_target != (initial_target or ""):
                            write_setting_value(source, new_target)
                        if saved_name:
                            state["overrides"].append((category, source,
                                                       saved_name, ""))
                    else:
                        saved_target = ("" if new_target == (initial_target or "")
                                        else new_target)
                        if saved_name or saved_target:
                            state["overrides"].append((category, source,
                                                       saved_name, saved_target))
                else:
                    old_name, old_target = item["name"], item["target"]
                    for i, tool in enumerate(state["custom"]):
                        if tool[0] == old_name and tool[2] == old_target:
                            state["custom"][i] = (new_name, tool[1], new_target)
                            break
                if write_toolbox_config(state):
                    toolbox_checked.clear()
                    refresh_toolbox_list(select_name=new_name)
                    win.destroy()
                else:
                    messagebox.showerror("失败", "写入工具箱配置失败", parent=win)

            btn_row = tk.Frame(win, bg=palette["bg"])
            btn_row.pack(pady=ui_px(10))
            tk.Button(btn_row, text="保存", font=("楷体", ui_font(11)),
                      command=do_save).pack(side=tk.LEFT, padx=ui_px(6))
            tk.Button(btn_row, text="取消", font=("楷体", ui_font(11)),
                      command=win.destroy).pack(side=tk.LEFT, padx=ui_px(6))
            win.update_idletasks()
            dlg_w = max(ui_px(400), win.winfo_reqwidth() + ui_px(28))
            dlg_h = min(win.winfo_reqheight() + ui_px(12), ui_px(600))
            place_toplevel(win, dlg_w, dlg_h, align="center-parent",
                           parent=settings_win)
            apply_theme_to_window(win)
            activate_child_window(win, settings_win)

        def toolbox_add():
            """常用软件 / 常用网站 -> 手动添加；其余类别 -> 勾选要加回来的内置按钮。"""
            category = toolbox_current_category()
            if category in TOOLBOX_EDITABLE_CATEGORIES:
                toolbox_edit_dialog(category, None)
            else:
                toolbox_add_builtin_dialog()

        def toolbox_modify():
            """修改勾选的那一个条目（可编辑类别，或任意类别里的软件条目）。"""
            category = toolbox_current_category()
            item = toolbox_one_marked()
            if item is None:
                return
            if item["kind"] != "软件" and category not in TOOLBOX_EDITABLE_CATEGORIES:
                return
            if item["kind"] == "网址" and category not in TOOLBOX_EDITABLE_CATEGORIES:
                return
            toolbox_edit_dialog(category, item)

        def toolbox_configure_path():
            """给勾选的那一个软件条目单独配置/修正路径。"""
            category = toolbox_current_category()
            item = toolbox_one_marked()
            if item is None or item["kind"] != "软件":
                return
            toolbox_edit_dialog(category, item)

        def toolbox_set_hidden(items, hidden_value):
            """把一批条目设为隐藏 / 显示（内置和自定义都走 hidden 列表）。"""
            state = read_toolbox_config()
            changed = False
            for item in items:
                key = (category_of(item), item["source"])
                if hidden_value:
                    if key not in state["hidden"]:
                        state["hidden"].append(key)
                        changed = True
                else:
                    before = len(state["hidden"])
                    state["hidden"] = [h for h in state["hidden"] if h != key]
                    if len(state["hidden"]) != before:
                        changed = True
            return changed, state

        def category_of(item):
            # 条目本身不带类别，统一用当前类别（get_toolbox_items 是按类别取的）
            return toolbox_current_category()

        def toolbox_hide_items():
            marked = [i for i in toolbox_marked_items() if not i.get("hidden")]
            if not marked:
                return
            changed, state = toolbox_set_hidden(marked, True)
            if changed and write_toolbox_config(state):
                refresh_toolbox_list()
            elif changed:
                messagebox.showerror("失败", "写入工具箱配置失败", parent=settings_win)

        def toolbox_show_items():
            marked = [i for i in toolbox_marked_items() if i.get("hidden")]
            if not marked:
                return
            changed, state = toolbox_set_hidden(marked, False)
            if changed and write_toolbox_config(state):
                refresh_toolbox_list()
            elif changed:
                messagebox.showerror("失败", "写入工具箱配置失败", parent=settings_win)

        def toolbox_delete_item():
            marked = toolbox_marked_items()
            if not marked:
                messagebox.showinfo("提示", "请先勾选要删除的条目", parent=settings_win)
                return
            names = "、".join(item["name"] for item in marked[:6])
            if len(marked) > 6:
                names += " 等 %d 个" % len(marked)
            if not messagebox.askyesno(
                    "确认删除",
                    "确定要删除下面这些吗？\n%s\n\n"
                    "删掉的内置条目可以用「添加」勾选加回来，也可以点「重置本类别」全部恢复；"
                    "如果只是想暂时不显示，用「隐藏」更好。" % names,
                    parent=settings_win):
                return
            category = toolbox_current_category()
            state = read_toolbox_config()
            for item in marked:
                if item["builtin"]:
                    if (category, item["source"]) not in state["hidden"]:
                        state["hidden"].append((category, item["source"]))
                    state["overrides"] = [o for o in state["overrides"]
                                          if not (o[0] == category and o[1] == item["source"])]
                else:
                    state["custom"] = [c for c in state["custom"]
                                       if not (c[0] == item["name"] and c[1] == item["kind"]
                                               and c[2] == item["target"])]
            if write_toolbox_config(state):
                toolbox_checked.clear()
                refresh_toolbox_list()
            else:
                messagebox.showerror("失败", "写入工具箱配置失败", parent=settings_win)

        def toolbox_add_builtin_dialog():
            """固定类别（系统操作 / 系统工具 / 希沃软件 / ClassIsland）用勾选框加回内置按钮。"""
            category = toolbox_current_category()
            state = read_toolbox_config()
            hidden = toolbox_hidden_builtins(category, state)
            if not hidden:
                messagebox.showinfo("提示",
                                    "「%s」的内置按钮都在，没有需要添加的。" % category,
                                    parent=settings_win)
                return
            win = tk.Toplevel(settings_win)
            win.withdraw()
            win.title("添加内置按钮")
            win.transient(settings_win)
            win.resizable(False, False)
            place_toplevel(win, 400, 430, align="center-parent", parent=settings_win)
            tk.Label(win, text="勾选要加回工具箱的内置按钮（「%s」）：" % category,
                     font=("楷体", ui_font(12)), bg=palette["bg"],
                     fg=palette["fg"], anchor="w", justify="left",
                     wraplength=ui_px(360)).pack(anchor="w", padx=ui_px(14),
                                                 pady=(ui_px(10), ui_px(6)))

            check_area = tk.Frame(win, bg=palette["bg"])
            check_area.pack(fill=tk.X, padx=ui_px(18))
            pairs = []
            for name in hidden:
                var = tk.BooleanVar(value=False)
                tk.Checkbutton(check_area, text=name, variable=var,
                               font=("楷体", ui_font(12)), bg=palette["bg"],
                               fg=palette["fg"], selectcolor=palette["indicator"],
                               activebackground=palette["bg"],
                               anchor="w").pack(fill=tk.X)
                pairs.append((name, var))

            def set_all(value):
                for _name, var in pairs:
                    var.set(value)

            def do_add():
                picks = [name for name, var in pairs if var.get()]
                if not picks:
                    messagebox.showinfo("提示", "请先勾选要加回来的按钮", parent=win)
                    return
                st = read_toolbox_config()
                st["hidden"] = [h for h in st["hidden"]
                                if not (h[0] == category and h[1] in picks)]
                if write_toolbox_config(st):
                    refresh_toolbox_list(select_name=picks[0])
                    win.destroy()
                else:
                    messagebox.showerror("失败", "写入工具箱配置失败", parent=win)

            pick_row = tk.Frame(win, bg=palette["bg"])
            pick_row.pack(pady=(ui_px(4), 0))
            tk.Button(pick_row, text="全选", font=("楷体", ui_font(11)),
                      command=lambda: set_all(True)).pack(side=tk.LEFT, padx=ui_px(6))
            tk.Button(pick_row, text="全不选", font=("楷体", ui_font(11)),
                      command=lambda: set_all(False)).pack(side=tk.LEFT, padx=ui_px(6))
            btn_row = tk.Frame(win, bg=palette["bg"])
            btn_row.pack(pady=ui_px(8))
            tk.Button(btn_row, text="添加", font=("楷体", ui_font(11)),
                      command=do_add).pack(side=tk.LEFT, padx=ui_px(6))
            tk.Button(btn_row, text="取消", font=("楷体", ui_font(11)),
                      command=win.destroy).pack(side=tk.LEFT, padx=ui_px(6))
            win.update_idletasks()
            dlg_w = max(ui_px(400), win.winfo_reqwidth() + ui_px(28))
            dlg_h = min(win.winfo_reqheight() + ui_px(12), ui_px(600))
            place_toplevel(win, dlg_w, dlg_h, align="center-parent",
                           parent=settings_win)
            apply_theme_to_window(win)
            activate_child_window(win, settings_win)

        def toolbox_reset_category():
            """把当前类别整体恢复默认：删掉/隐藏的加回来、改过的还原（不需要勾选条目）。"""
            category = toolbox_current_category()
            state = read_toolbox_config()
            changed = ([h for h in state["hidden"] if h[0] == category] +
                       [o for o in state["overrides"] if o[0] == category])
            if not changed:
                messagebox.showinfo("提示",
                                    "「%s」已经是默认状态，不需要重置。" % category,
                                    parent=settings_win)
                return
            tip = ("确定把「%s」恢复成默认吗？\n\n"
                   "· 删掉/隐藏的内置按钮会全部加回来\n"
                   "· 改过的名称或地址会还原" % category)
            if category in TOOLBOX_EDITABLE_CATEGORIES:
                tip += "\n· 自己添加的条目会保留（要删请用「删除」）"
            if not messagebox.askyesno("重置本类别", tip, parent=settings_win):
                return
            state["hidden"] = [h for h in state["hidden"] if h[0] != category]
            state["overrides"] = [o for o in state["overrides"] if o[0] != category]
            if write_toolbox_config(state):
                toolbox_checked.clear()
                refresh_toolbox_list()
            else:
                messagebox.showerror("失败", "写入工具箱配置失败", parent=settings_win)

        def toolbox_move(delta):
            """只有自己添加的条目可以调整先后顺序。"""
            item = toolbox_one_marked()
            if item is None or item["builtin"]:
                return
            state = read_toolbox_config()
            custom = state["custom"]
            same = [i for i, c in enumerate(custom) if c[1] == item["kind"]]
            pos = [i for i in same if custom[i][0] == item["name"]
                   and custom[i][2] == item["target"]]
            if not pos:
                return
            p = same.index(pos[0])
            q = p + delta
            if not (0 <= q < len(same)):
                return
            i1, i2 = same[p], same[q]
            custom[i1], custom[i2] = custom[i2], custom[i1]
            if write_toolbox_config(state):
                refresh_toolbox_list(select_name=item["name"])

        def toolbox_check_all(value=True):
            toolbox_checked.clear()
            if value:
                for item in toolbox_items:
                    toolbox_checked.add(toolbox_item_key(item))
            for row, check, var in toolbox_rows:
                var.set(value)
            update_toolbox_buttons()
            update_toolbox_summary()

        def update_toolbox_buttons():
            """按勾选情况刷按钮状态：做不了的直接禁用，不做"点了再弹说明"。"""
            category = toolbox_current_category()
            marked = toolbox_marked_items()
            one = toolbox_one_marked()
            state = read_toolbox_config()
            editable = category in TOOLBOX_EDITABLE_CATEGORIES
            can_add = editable or bool(toolbox_hidden_builtins(category, state))
            can_modify = bool(one is not None and
                              (editable or one["kind"] == "软件"))
            can_path = bool(one is not None and one["kind"] == "软件")
            can_delete = bool(marked)
            can_hide = any(not item.get("hidden") for item in marked)
            can_show = any(item.get("hidden") for item in marked)
            can_move = bool(one is not None and not one["builtin"])
            can_reset = (any(h[0] == category for h in state["hidden"]) or
                         any(o[0] == category for o in state["overrides"]))
            for btn, ok in (
                (toolbox_add_btn, can_add),
                (toolbox_modify_btn, can_modify),
                (toolbox_path_btn, can_path),
                (toolbox_delete_btn, can_delete),
                (toolbox_hide_btn, can_hide),
                (toolbox_show_btn, can_show),
                (toolbox_up_btn, can_move),
                (toolbox_down_btn, can_move),
                (toolbox_reset_btn, can_reset),
            ):
                try:
                    btn.config(state=(tk.NORMAL if ok else tk.DISABLED))
                except Exception:
                    pass

        tool_btn_row = tk.Frame(body_工具箱, bg=palette["bg"])
        tool_btn_row.pack(fill=tk.X, padx=ui_px(18), pady=(ui_px(8), ui_px(2)))
        # 第一排：单条/批量的主要操作
        toolbox_add_btn = tk.Button(tool_btn_row, text="添加",
                                    font=("楷体", ui_font(12)), width=6,
                                    pady=ui_px(3), command=toolbox_add)
        toolbox_add_btn.pack(side=tk.LEFT, padx=ui_px(2))
        toolbox_modify_btn = tk.Button(tool_btn_row, text="修改",
                                       font=("楷体", ui_font(12)), width=6,
                                       pady=ui_px(3), command=toolbox_modify)
        toolbox_modify_btn.pack(side=tk.LEFT, padx=ui_px(2))
        toolbox_path_btn = tk.Button(tool_btn_row, text="配置路径",
                                     font=("楷体", ui_font(12)), width=8,
                                     pady=ui_px(3), command=toolbox_configure_path)
        toolbox_path_btn.pack(side=tk.LEFT, padx=ui_px(2))
        toolbox_delete_btn = tk.Button(tool_btn_row, text="删除",
                                       font=("楷体", ui_font(12)), width=6,
                                       pady=ui_px(3), command=toolbox_delete_item)
        toolbox_delete_btn.pack(side=tk.LEFT, padx=ui_px(2))

        tool_btn_row2 = tk.Frame(body_工具箱, bg=palette["bg"])
        tool_btn_row2.pack(fill=tk.X, padx=ui_px(18), pady=(ui_px(2), ui_px(2)))
        # 第二排：隐藏/显示 + 批量勾选 + 排序 + 重置
        toolbox_hide_btn = tk.Button(tool_btn_row2, text="隐藏",
                                     font=("楷体", ui_font(12)), width=6,
                                     pady=ui_px(3), command=toolbox_hide_items)
        toolbox_hide_btn.pack(side=tk.LEFT, padx=ui_px(2))
        toolbox_show_btn = tk.Button(tool_btn_row2, text="显示",
                                     font=("楷体", ui_font(12)), width=6,
                                     pady=ui_px(3), command=toolbox_show_items)
        toolbox_show_btn.pack(side=tk.LEFT, padx=ui_px(2))
        tk.Button(tool_btn_row2, text="全选", font=("楷体", ui_font(12)), width=5,
                  pady=ui_px(3),
                  command=lambda: toolbox_check_all(True)).pack(side=tk.LEFT, padx=ui_px(2))
        tk.Button(tool_btn_row2, text="全不选", font=("楷体", ui_font(12)), width=6,
                  pady=ui_px(3),
                  command=lambda: toolbox_check_all(False)).pack(side=tk.LEFT, padx=ui_px(2))
        toolbox_up_btn = tk.Button(tool_btn_row2, text="上移",
                                   font=("楷体", ui_font(12)), width=5,
                                   pady=ui_px(3), command=lambda: toolbox_move(-1))
        toolbox_up_btn.pack(side=tk.LEFT, padx=ui_px(2))
        toolbox_down_btn = tk.Button(tool_btn_row2, text="下移",
                                     font=("楷体", ui_font(12)), width=5,
                                     pady=ui_px(3), command=lambda: toolbox_move(1))
        toolbox_down_btn.pack(side=tk.LEFT, padx=ui_px(2))
        toolbox_reset_btn = tk.Button(tool_btn_row2, text="重置本类别",
                                      font=("楷体", ui_font(12)), width=10,
                                      pady=ui_px(3), command=toolbox_reset_category)
        toolbox_reset_btn.pack(side=tk.LEFT, padx=ui_px(2))
        tk.Button(tool_btn_row2, text="刷新", font=("楷体", ui_font(12)), width=5,
                  pady=ui_px(3),
                  command=lambda: refresh_toolbox_list()).pack(side=tk.LEFT, padx=ui_px(2))

        toolbox_category_box.bind("<<ComboboxSelected>>",
                                  lambda e: refresh_toolbox_list())

        refresh_toolbox_list()

        # 内容都建好之后，再给每个选项卡开启手指拖动滚动（带惯性）
        for _canvas, _holder in tab_canvases.values():
            enable_touch_scroll(_canvas, _holder)
            _canvas.event_generate("<Configure>")

        # ---------- 选项卡保护：定时电源计划 / 工具箱 ----------
        # 这两个页面都是直接改配置的敏感操作，按设置决定切过去时要不要密码；
        # 没通过的直接退回上一个选项卡。
        _TAB_SCOPE = {
            "定时电源计划": "修改定时电源计划",
            "工具箱": "修改工具箱",
        }
        _tab_guard = {"busy": False, "last": notebook.index("current")}

        def on_tab_changed(event=None):
            if _tab_guard["busy"]:
                return
            try:
                idx = notebook.index("current")
                label = str(notebook.tab(idx, "text")).strip()
            except Exception:
                return
            scope = _TAB_SCOPE.get(label)
            if not scope or require_password(scope, settings_win):
                _tab_guard["last"] = idx
                return
            # 没通过密码：退回上一个选项卡
            _tab_guard["busy"] = True
            try:
                notebook.select(_tab_guard["last"])
            except Exception:
                pass
            finally:
                _tab_guard["busy"] = False

        notebook.bind("<<NotebookTabChanged>>", on_tab_changed)

        # ---------- 固定底部栏（始终可见，不随选项卡滚动）----------
        footer = tk.Frame(settings_win, bg=palette["bg"])
        footer.grid(row=1, column=0, columnspan=2, sticky="ew", padx=ui_px(8),
                    pady=(0, ui_px(8)))

        offset_error_label = tk.Label(footer, text="位置偏移数值不正确，请检查！",
                                      font=("楷体", ui_font(11)), fg="red",
                                      bg=palette["bg"])
        offset_error_label.pack_forget()

        # 底部错误标签建好后登记到模块级状态，供 _validate 更新提示
        _SETTINGS_STATE["offset_error_label"] = offset_error_label

        exit_settings_btn = tk.Button(footer, text="退出设置",
                                      command=settings_win.destroy,
                                      font=("楷体", ui_font(12)), bg="black", fg="white",
                                      activebackground="black", activeforeground="white",
                                      disabledforeground="#A8A8A8",
                                      highlightbackground="black", highlightcolor="white",
                                      relief=tk.RAISED, bd=1,
                                      width=16)
        exit_settings_btn._fixed_bg = True
        exit_settings_btn.pack(pady=ui_px(4))
        settings_win.exit_settings_btn = exit_settings_btn

        settings_win.grid_rowconfigure(0, weight=1)
        settings_win.grid_rowconfigure(1, weight=0)
        settings_win.grid_columnconfigure(0, weight=1)

        # 控件全部建好后再启用模块级校验函数槽
        _SETTINGS_VALIDATE_FN = _validate

        # 首次校验放在定时关机槽位都建好之后，这样初始状态才准确
        if _SETTINGS_VALIDATE_FN:
            _SETTINGS_VALIDATE_FN()

        # 确保所有控件（包括动态添加的）都应用当前主题
        apply_theme_to_window(settings_win, _is_dark_mode)

        # 设置页的字号整体上调一级（8/9/10 → 10/11/12），ttk 控件不吃
        # tk 的 font 选项，这里按窗口再统一补一次。
        apply_widget_font(settings_win, ("楷体", ui_font(11)))

        activate_child_window(settings_win, root)
    # 修改退出按钮功能
    # 底部按钮区域
    bottom_frame = tk.Frame(root)
    bottom_frame.pack(side=tk.BOTTOM, pady=5)
    
    def open_settings_guarded():
        # 打开设置属于敏感操作：按设置决定要不要先输入密码
        if require_password("打开软件设置", root):
            show_settings()

    settings_btn = tk.Button(
        bottom_frame,
        text="软件设置",
        font=("楷体", 10),
        command=open_settings_guarded,   # 调用设置窗口（需要时先验证密码）
        width=10,
        height=1
    )
    settings_btn.pack(side=tk.LEFT, padx=5)
    
    # 关于按钮
    def show_about():
        about_window = tk.Toplevel()
        about_window.withdraw()
        try:
            # owner 先设好：owned window 不会被放进任务栏
            about_window.transient(root)
        except Exception:
            pass
        about_window.title("关于软件")
        about_window.iconbitmap("i.ico")
        # 先应用主题（这样 text_widget 的背景和前景会被设置）
        apply_theme_to_window(about_window, _is_dark_mode)
        
        # 创建文本控件
        text_widget = tk.Text(
            about_window,
            font=("楷体", 10),
            wrap=tk.NONE,
            borderwidth=0,
            padx=20,
            pady=20
        )
        text_widget.pack(fill=tk.BOTH, expand=True)
        
        # 配置标签：红色行不受主题影响保持红色；蓝色下划线超链接也保持蓝色
        text_widget.tag_config("red", foreground="red")
        text_widget.tag_config("blue", foreground="blue", underline=True)
        # 设置默认文字的标签（可选，但主题已经设置了前景色）
        # 无需额外设置
        
        # 绑定超链接
        def open_url(event):
            webbrowser.open_new("https://www.bilibili.com/video/BV1nR8WzZE3r/")
        text_widget.tag_bind("blue", "<Button-1>", open_url)
        
        # 拆分内容为多行
        content_lines = [
            "使用方法：",
            "1. 选择要操作的盘；",
            "2. 点击“打开U盘”浏览文件；",
            "3. 点击“弹出U盘”安全移除设备；",
            "4. 点击“电源选项”执行电源操作；",
            "5. 点击“打开此电脑”以打开此电脑；",
            "6. 点击“工具箱”实现更多功能；",
            "7. 在“软件设置”里分标签页调整各项设置，",
            "    可以设置窗口位置、定时电源计划，",
            "    也能自己增删工具箱里的工具。",
            "8. 学会使用软件，请不要随意退出软件。",  # 需要标红的行
            "版本：v3.1.0（2026年8月2日）",
            "    （内部预览版）",
            "软件仅限个人学习使用，内部使用，请勿\n转载，严禁商用，谢谢！"
        ]
    
        # 插入文本
        text_widget.config(state=tk.NORMAL)
        for idx, line in enumerate(content_lines, start=1):
            if idx == 11:  # 第 8 点应用红色
                text_widget.insert(tk.END, line + "\n", "red")
            else:
                text_widget.insert(tk.END, line + "\n")
        
        # 单独插入作者行并添加超链接
        text_widget.insert(tk.END, "作者：", "")
        text_widget.insert(tk.END, "三春牛-创客", "blue")
        text_widget.config(state=tk.DISABLED)

        # 按内容自适应窗口大小，避免文字被截断（内容变多时窗口自动变高）
        # bbox 只有在窗口真正显示后才有值，所以先挪到屏幕外量一次，
        # 量完再摆到正确位置——这样用户看不到窗口先闪一下再跳位。
        about_window.geometry("+-4000+-4000")
        about_window.deiconify()
        about_window.update()
        total_lines = int(text_widget.index("end-1c").split(".")[0])
        content_w = 0
        content_h = 0
        for line_no in range(1, total_lines + 1):
            box = text_widget.bbox("%d.end-1c" % line_no)
            if box:
                content_w = max(content_w, box[0] + box[2])
                content_h = max(content_h, box[1] + box[3])
        if content_h <= 0 or content_w <= 0:
            # 兜底：控件还没排版成功时按字体行高估算
            body_font = tkfont.Font(font=text_widget.cget("font"))
            line_space = max(1, body_font.metrics("linespace"))
            content_h = total_lines * line_space
            content_w = max([body_font.measure(line) for line in
                             text_widget.get("1.0", "end-1c").split("\n")] + [0])
        need_w = max(ui_px(420), content_w + ui_px(46))
        need_h = content_h + ui_px(50)
        screen_w = about_window.winfo_screenwidth()
        screen_h = about_window.winfo_screenheight()
        need_w = min(need_w, screen_w - ui_px(40))
        need_h = min(need_h, screen_h - ui_px(80))
        about_window.geometry("%dx%d+%d+%d" % (need_w, need_h,
                                               root.winfo_x(), root.winfo_y()))
        
        # 设置不可选中文本
        text_widget.bind("<Button-1>", lambda e: "break")
        text_widget.bind("<Key>", lambda e: "break")
        apply_theme_to_window(about_window, _is_dark_mode)
        activate_child_window(about_window, root)
    about_btn = tk.Button(
        bottom_frame,
        text="关于软件",
        font=("楷体", 10),
        command=show_about,
        width=10,
        height=1
    )
    about_btn.pack(side=tk.LEFT, padx=5)

    # 自动刷新函数
    def refresh_drives():
        nonlocal eject_in_progress
        drives = get_removable_drives()
        old_selection = drive_var.get()

        drive_combobox["values"] = drives

        if drives:
            if old_selection in drives:
                drive_var.set(old_selection)
            else:
                drive_var.set(drives[0])

            # 弹出过程中不要重新启用按钮，否则用户可能重复点击
            if not eject_in_progress:
                open_btn["state"] = tk.NORMAL
                eject_btn["state"] = tk.NORMAL

            new_selection = drive_var.get()

            # 新插入U盘或当前选择变化时，执行0.5秒动画
            if new_selection != old_selection:
                update_capacity_display(animated=True, force=True)
            else:
                # 选择没变时静默刷新容量，防止复制文件后容量不更新
                update_capacity_display(animated=False, force=True)

        else:
            drive_var.set("")
            drive_combobox.set("")

            open_btn["state"] = tk.DISABLED
            eject_btn["state"] = tk.DISABLED

            draw_capacity_progress(0)
            capacity_text.config(text="请插入U盘")

        root.after(1000, refresh_drives)

    # 启动定时关机检查（每分钟一次）
    def schedule_check():
        check_scheduled_shutdown(root)
        root.after(60000, schedule_check)  # 60秒
        
    schedule_check()
    refresh_drives()
    
    # 应用主题（浅色/深色模式）
    apply_theme_to_window(root)
    # 初始化窗口透明度（根据设置自动调整）
    init_window_alpha(root)
    
    root.mainloop()

if __name__ == "__main__":
    # 设置工作目录
    app_dir = set_working_directory()
    
    # ----- 修复打包后 Tcl/Tk 路径问题（必须在任何 tkinter 导入之前）-----
    if getattr(sys, 'frozen', False):
        base_dir = sys._MEIPASS
        tcl_root = os.path.join(base_dir, 'tcl')
        if os.path.exists(tcl_root):
            # 递归查找 init.tcl 和 tk.tcl
            for root, dirs, files in os.walk(tcl_root):
                if 'init.tcl' in files:
                    os.environ['TCL_LIBRARY'] = root
                if 'tk.tcl' in files:
                    os.environ['TK_LIBRARY'] = root
        else:
            # 尝试其他位置
            alt = os.path.join(base_dir, 'lib', 'tcl')
            if os.path.exists(alt):
                for root, dirs, files in os.walk(alt):
                    if 'init.tcl' in files:
                        os.environ['TCL_LIBRARY'] = root
                    if 'tk.tcl' in files:
                        os.environ['TK_LIBRARY'] = root
    # ----- 环境变量设置结束 -----
    # 调用主函数
    main()