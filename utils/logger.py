"""统一日志出口：每条日志带本地时间戳，并支持用 LOG_LEVEL 过滤级别。

- 时间戳格式与 ``docker-entrypoint.sh`` 保持一致（``YYYY-MM-DD HH:MM:SS``），容器日志里方便对时；
- 级别顺序 ``debug < info(=success/step) < warn < error``，默认 ``info``；
- ``LOG_LEVEL=debug`` 或 ``DEBUG_MODE=true`` 时输出全部细节；
- ``site_scope('站点名')`` 可在 with 块内给日志加 ``[站点名]`` 前缀，区分多站点来源。
"""

import contextlib
import contextvars
import os
from datetime import datetime

_TIMESTAMP_FORMAT = '%Y-%m-%d %H:%M:%S'

# 当前日志所属站点：由 site_scope() 设置，输出时作为 `[站点]` 前缀，
# 多站点混跑时一眼能看出每条日志来自哪个站点的账号批次。
_SITE: contextvars.ContextVar[str] = contextvars.ContextVar('log_site', default='')

# 级别 -> 过滤权重（越大越重要）
_RANKS = {'debug': 10, 'info': 20, 'success': 20, 'step': 20, 'warn': 30, 'error': 40}

# 级别 -> 默认标签，沿用原有 [TAG] 风格，方便继续按标签 grep
_DEFAULT_TAGS = {
	'debug': 'DEBUG',
	'info': 'INFO',
	'success': 'SUCCESS',
	'step': 'PROCESSING',
	'warn': 'WARN',
	'error': 'FAILED',
}


def is_debug_enabled() -> bool:
	"""是否开启调试模式，读取 DEBUG_MODE，默认 false。"""
	raw = os.getenv('DEBUG_MODE', '').strip().lower()
	return raw in {'1', 'true', 'yes', 'on'}


def current_level() -> str:
	"""当前生效的日志级别名：LOG_LEVEL 优先，DEBUG_MODE 打开时降级到 debug。"""
	raw = os.getenv('LOG_LEVEL', '').strip().lower()
	if raw in _RANKS:
		return raw
	return 'debug' if is_debug_enabled() else 'info'


def _threshold() -> int:
	return _RANKS[current_level()]


def log(message: object = '', level: str = 'info', tag: str = '') -> None:
	"""输出一条带时间戳的日志；低于当前阈值的级别直接丢弃。

	多行消息只在首行加前缀，长文本（通知内容、横幅）仍然保持可读。
	"""
	if level not in _RANKS:
		level = 'info'
	if _RANKS[level] < _threshold():
		return
	text = str(message)
	# 纯空行/空白不输出前缀，避免出现只有 `[INFO]` 的空日志行
	if not text.strip():
		return

	label = tag or _DEFAULT_TAGS[level]
	stamp = datetime.now().strftime(_TIMESTAMP_FORMAT)
	lines = text.splitlines()
	# 跳过前导空行，保证时间戳始终落在第一行有内容的文本上
	while lines and not lines[0].strip():
		lines.pop(0)
	site = _SITE.get()
	prefix = f'[{site}] ' if site else ''
	print(f'{stamp} [{label}] {prefix}{lines[0]}', flush=True)
	for line in lines[1:]:
		print(line, flush=True)


@contextlib.contextmanager
def site_scope(site: str):
	"""在 with 块内给所有日志加 `[站点]` 前缀，块结束后自动恢复。

	``asyncio.to_thread`` 会复制当前上下文，因此线程内打出的日志同样带前缀。
	"""
	token = _SITE.set((site or '').strip())
	try:
		yield
	finally:
		_SITE.reset(token)


def current_site() -> str:
	"""当前生效的站点名，未设置时返回空串。"""
	return _SITE.get()


def debug(message: object = '', tag: str = '') -> None:
	"""调试级日志：仅在 LOG_LEVEL=debug 或 DEBUG_MODE=true 时输出。"""
	log(message, 'debug', tag)


def info(message: object = '', tag: str = '') -> None:
	"""常规信息，默认级别。"""
	log(message, 'info', tag)


def step(message: object = '', tag: str = '') -> None:
	"""流程进度（对应原来的 [PROCESSING]）。"""
	log(message, 'step', tag)


def success(message: object = '', tag: str = '') -> None:
	"""成功结果（对应原来的 [SUCCESS]），过滤级别与 info 相同。"""
	log(message, 'success', tag)


def warn(message: object = '', tag: str = '') -> None:
	"""告警：可能失败或需要人工关注。"""
	log(message, 'warn', tag)


def error(message: object = '', tag: str = '') -> None:
	"""失败（对应原来的 [FAILED]）。"""
	log(message, 'error', tag)
