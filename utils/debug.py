"""调试模式开关：控制敏感日志与调试产物（截图等）。

真正的日志格式化与级别过滤在 :mod:`utils.logger`，这里保留原有入口以免破坏调用方。
"""

from __future__ import annotations

from utils.logger import debug, is_debug_enabled

__all__ = ['debug_print', 'is_debug_enabled']


def debug_print(message: str) -> None:
	"""仅在调试模式下输出日志（带时间戳）。"""
	debug(message)
