"""Bounded date-template rendering; templates never execute code."""

import re
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .providers.base import ProviderError

DEFAULT_TEMPLATE = "{YYYY}{MM}{DD}"
DEFAULT_TIMEZONE = "Asia/Shanghai"
DATE_SHORTCUTS = {0: "今天", -1: "昨天", 1: "明天", -2: "前天"}
TOKENS = {"YYYY", "YY", "MM", "DD", "HH", "mm"}
PARTS = re.compile(r"\{([^{}]*)\}")


def validate_generator(config):
    if not isinstance(config, dict) or config.get("mode") not in ("disabled", "date"):
        raise ProviderError("请选择有效的签到码生成方式")
    template = config.get("template", DEFAULT_TEMPLATE)
    timezone = config.get("timezone", DEFAULT_TIMEZONE)
    shortcut_order = config.get("shortcutOrder", list(DATE_SHORTCUTS))
    if (
        not isinstance(shortcut_order, list)
        or len(shortcut_order) != len(DATE_SHORTCUTS)
        or any(type(offset) is not int for offset in shortcut_order)
        or set(shortcut_order) != DATE_SHORTCUTS.keys()
    ):
        raise ProviderError("日期快捷选项的顺序必须包含今天、昨天、明天和前天各一次")
    disabled_shortcuts = config.get("disabledShortcuts", [])
    if (
        not isinstance(disabled_shortcuts, list)
        or any(type(offset) is not int or offset not in DATE_SHORTCUTS for offset in disabled_shortcuts)
        or len(disabled_shortcuts) != len(set(disabled_shortcuts))
    ):
        raise ProviderError("禁用项必须是有效且不重复的日期快捷选项")
    if not isinstance(template, str) or not 1 <= len(template) <= 128:
        raise ProviderError("签到码模板需要 1–128 个字符")
    for token in PARTS.findall(template):
        if token not in TOKENS:
            raise ProviderError(f"不支持的占位符：{{{token}}}")
    literal = PARTS.sub("", template)
    if any(char not in "0123456789" for char in literal):
        raise ProviderError("模板只支持数字和日期时间占位符，请检查花括号及大小写")
    if not isinstance(timezone, str) or not 1 <= len(timezone) <= 64:
        raise ProviderError("请填写有效的 IANA 时区，例如 Asia/Shanghai")
    try:
        ZoneInfo(timezone)
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise ProviderError("无法识别该时区，请使用 Asia/Shanghai、UTC 等 IANA 时区") from exc
    # Each supported token has the same output width as its name.
    length = len(literal) + sum(len(token) for token in PARTS.findall(template))
    if not 1 <= length <= 32:
        raise ProviderError("生成的签到码需要 1–32 位数字")
    return {
        "mode": config["mode"],
        "template": template,
        "timezone": timezone,
        "shortcutOrder": shortcut_order.copy(),
        "disabledShortcuts": disabled_shortcuts.copy(),
    }


def generate_sign_code(config, *, now=None, calendar_date=None, day_offset=0):
    config = validate_generator(config)
    if config["mode"] != "date":
        raise ProviderError("请先在课程设置中启用日期时间模板")
    zone = ZoneInfo(config["timezone"])
    current = datetime.now(zone) if now is None else now.astimezone(zone)
    selected_date = current.date() + timedelta(days=day_offset) if calendar_date is None else calendar_date
    values = {
        "YYYY": f"{selected_date.year:04d}",
        "YY": f"{selected_date.year % 100:02d}",
        "MM": f"{selected_date.month:02d}",
        "DD": f"{selected_date.day:02d}",
        "HH": f"{current.hour:02d}",
        "mm": f"{current.minute:02d}",
    }
    return PARTS.sub(lambda match: values[match[1]], config["template"]), current


def generate_sign_code_sequence(config, *, now=None):
    validated = validate_generator(config)
    if validated["mode"] != "date":
        raise ProviderError("请先在课程设置中启用日期时间模板")
    disabled = set(validated["disabledShortcuts"])
    offsets = [offset for offset in validated["shortcutOrder"] if offset not in disabled]
    if not offsets:
        raise ProviderError("没有可用的日期快捷选项，请在课程设置中至少启用一项")
    zone = ZoneInfo(validated["timezone"])
    current = datetime.now(zone) if now is None else now.astimezone(zone)
    codes = []
    for offset in offsets:
        code, _ = generate_sign_code(validated, now=current, day_offset=offset)
        if code not in codes:
            codes.append(code)
    return codes, current
