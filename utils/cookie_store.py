#!/usr/bin/env python3
"""cookie 状态持久化。

cookie 认证模式下，浏览器会带上账号配置里的 session cookies 访问站点，
服务端在会话滑动过期时下发的刷新值只能由浏览器拿到。
这里负责把浏览器内的最新 cookie 落盘，让下一轮任务优先复用，
从而减少手工重新抓取 cookie 的次数。
"""

import hashlib
import json
import os
from datetime import datetime
from pathlib import Path

from utils.logger import warn

DEFAULT_STATE_FILE = 'cookies_state.json'


def get_state_path(path: str | Path | None = None) -> Path:
	"""返回 cookie 状态文件路径，可用 CHECKIN_COOKIE_STATE_FILE 覆盖。"""
	if path:
		return Path(path)
	return Path(os.getenv('CHECKIN_COOKIE_STATE_FILE', DEFAULT_STATE_FILE))


def build_account_key(provider: str, account_name: str) -> str:
	"""生成账号在状态文件中的唯一键。"""
	return f'{provider}:{account_name}'


def compute_seed_hash(cookies: dict) -> str:
	"""计算配置中初始 cookies 的指纹，用于判断 secret 是否被人工更新。"""
	payload = json.dumps(cookies, sort_keys=True, separators=(',', ':'), ensure_ascii=False)
	return hashlib.sha256(payload.encode('utf-8')).hexdigest()[:16]


def load_state(path: str | Path | None = None) -> dict:
	"""读取 cookie 状态，文件不存在或损坏时返回空字典。"""
	state_path = get_state_path(path)
	try:
		if not state_path.exists():
			return {}
		with open(state_path, encoding='utf-8') as f:
			data = json.load(f)
	except Exception as e:
		warn(f'Failed to read cookie state ({state_path}): {str(e)[:80]}')
		return {}
	if not isinstance(data, dict):
		warn(f'Cookie state file has unexpected format: {state_path}')
		return {}
	return data


def save_state(state: dict, path: str | Path | None = None) -> bool:
	"""写入 cookie 状态（尽力收紧文件权限），失败时返回 False 而不抛出。"""
	state_path = get_state_path(path)
	try:
		state_path.parent.mkdir(parents=True, exist_ok=True)
		with open(state_path, 'w', encoding='utf-8') as f:
			json.dump(state, f, ensure_ascii=False, indent=2, sort_keys=True)
	except Exception as e:
		warn(f'Failed to save cookie state ({state_path}): {str(e)[:80]}')
		return False
	try:
		os.chmod(state_path, 0o600)
	except Exception:  # nosec B110  # Windows 等平台可能不支持 chmod
		pass
	return True


def resolve_cookies(account_key: str, seed_cookies: dict, state: dict) -> tuple[dict, str]:
	"""挑选本轮使用的 cookies，返回 (cookies, 来源标记)。

	- secret 未变更：使用上次回写的缓存（可能已被服务端刷新，有效期更长）
	- secret 被人工更新：以 secret 为准，避免旧缓存覆盖新配置
	"""
	seed_cookies = dict(seed_cookies or {})
	entry = state.get(account_key)
	if isinstance(entry, dict):
		cached = entry.get('cookies')
		if isinstance(cached, dict) and cached:
			if entry.get('seed') == compute_seed_hash(seed_cookies):
				return dict(cached), 'cache'
			return seed_cookies, 'seed-changed'
	return seed_cookies, 'seed'


def update_cookies(account_key: str, seed_cookies: dict, latest_cookies: dict, state: dict) -> bool:
	"""用浏览器内的最新 cookie 更新状态，返回状态是否真的发生变化。"""
	if not latest_cookies:
		return False

	seed_hash = compute_seed_hash(dict(seed_cookies or {}))
	entry = state.get(account_key)
	previous = entry.get('cookies') if isinstance(entry, dict) else None
	previous = previous if isinstance(previous, dict) else {}
	if previous == latest_cookies and isinstance(entry, dict) and entry.get('seed') == seed_hash:
		return False

	state[account_key] = {
		'seed': seed_hash,
		'cookies': dict(latest_cookies),
		'updated_at': datetime.now().isoformat(timespec='seconds'),
	}
	return True
