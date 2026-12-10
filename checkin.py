#!/usr/bin/env python3
"""
AnyRouter.top 自动签到脚本
"""

import asyncio
import hashlib
import json
import os
import sys
import time
from datetime import datetime

try:  # Windows 本地开发没有 fcntl，运行时锁降级为不加锁
	import fcntl
except ImportError:  # pragma: no cover - 平台差异
	fcntl = None

if hasattr(sys.stdout, 'reconfigure'):
	sys.stdout.reconfigure(line_buffering=True)
if hasattr(sys.stderr, 'reconfigure'):
	sys.stderr.reconfigure(line_buffering=True)

import httpx
from cloakbrowser import launch_async
from dotenv import load_dotenv

from utils.browser import (
	BrowserLoginResult,
	check_in_in_browser,
	fetch_user_info_in_browser,
	inject_domain_cookies,
	inject_github_cookies,
	launch_login_context,
	load_browser_login_settings,
	login_with_email_form,
	login_with_github_oauth,
	navigate_login_page,
	prepare_browser_page,
	save_login_screenshot,
	take_pending_screenshots,
	verify_browser_login,
	wait_for_waf_ready,
)
from utils.config import AccountConfig, AppConfig, load_accounts_config
from utils.cookie_store import build_account_key, resolve_cookies, update_cookies
from utils.cookie_store import load_state as load_cookie_state
from utils.cookie_store import save_state as save_cookie_state
from utils.debug import is_debug_enabled
from utils.logger import debug, error, info, site_scope, step, success, warn
from utils.notify import notify
from utils.proxy import get_playwright_proxy, get_proxy_server

load_dotenv()

BALANCE_HASH_FILE = 'balance_hash.txt'


def load_balance_hash():
	"""加载余额hash"""
	try:
		if os.path.exists(BALANCE_HASH_FILE):
			with open(BALANCE_HASH_FILE, 'r', encoding='utf-8') as f:
				return f.read().strip()
	except Exception:  # nosec B110
		pass
	return None


def save_balance_hash(balance_hash):
	"""保存余额hash"""
	try:
		with open(BALANCE_HASH_FILE, 'w', encoding='utf-8') as f:
			f.write(balance_hash)
	except Exception as e:
		info(f'Warning: Failed to save balance hash: {e}')


def generate_balance_hash(balances):
	"""生成余额数据的hash"""
	simple_balances = (
		{k: {'quota': v.get('quota'), 'used': v.get('used')} for k, v in balances.items()} if balances else {}
	)
	balance_json = json.dumps(simple_balances, sort_keys=True, separators=(',', ':'))
	return hashlib.sha256(balance_json.encode('utf-8')).hexdigest()[:16]


def parse_cookies(cookies_data):
	"""解析 cookies 数据"""
	if isinstance(cookies_data, dict):
		return cookies_data

	if isinstance(cookies_data, str):
		cookies_dict = {}
		for cookie in cookies_data.split(';'):
			if '=' in cookie:
				key, value = cookie.strip().split('=', 1)
				cookies_dict[key] = value
		return cookies_dict
	return {}


async def get_waf_cookies_with_browser(
	account_name: str,
	login_url: str,
	required_cookies: list[str],
	*,
	use_proxy: bool = False,
):
	"""使用浏览器获取 WAF cookies"""
	step(f'{account_name}: Starting browser to get WAF cookies...')

	launch_kwargs: dict = {'headless': True}
	proxy = get_playwright_proxy(use_proxy=use_proxy)
	if proxy:
		launch_kwargs['proxy'] = proxy
	browser = await launch_async(**launch_kwargs)

	try:
		page = await browser.new_page()
		await prepare_browser_page(page)
		step(f'{account_name}: Access login page to get initial cookies...')

		await page.goto(login_url, wait_until='domcontentloaded')
		await wait_for_waf_ready(page)

		cookies = await page.context.cookies()

		waf_cookies = {}
		for cookie in cookies:
			cookie_name = cookie.get('name')
			cookie_value = cookie.get('value')
			if cookie_name in required_cookies and cookie_value is not None:
				waf_cookies[cookie_name] = cookie_value

		info(f'{account_name}: Got {len(waf_cookies)} WAF cookies')

		missing_cookies = [c for c in required_cookies if c not in waf_cookies]

		if missing_cookies:
			error(f'{account_name}: Missing WAF cookies: {missing_cookies}')
			await browser.close()
			return None

		success(f'{account_name}: Successfully got all WAF cookies')
		await browser.close()
		return waf_cookies

	except Exception as e:
		error(f'{account_name}: Error occurred while getting WAF cookies: {e}')
		await browser.close()
		return None


async def login_with_credentials(
	account_name: str,
	provider_config,
	provider_name: str,
	email: str,
	password: str,
	*,
	keep_browser_open: bool = False,
) -> BrowserLoginResult | None:
	"""使用邮箱密码通过浏览器登录，返回 cookies 与拦截到的 api user id。

	每轮定时任务都强制执行完整的账密表单登录，不复用历史会话。
	``keep_browser_open=True`` 时不关闭 context/page，让调用方在浏览器内继续
	完成签到与查询（用于绕过 WAF 对外部 HTTP 客户端的指纹拦截）。
	"""
	step(f'{account_name}: Logging in with email/password...')

	login_url = f'{provider_config.domain}{provider_config.login_path}'
	settings = load_browser_login_settings(
		account_name,
		provider_name,
		persist_profile=provider_config.persist_profile,
	)
	timeout_ms = settings.wait_timeout_ms

	debug(
		f'{account_name}: Browser profile={settings.profile_dir}, '
		f'persist={settings.persist_profile}, headless={settings.headless}, '
		f'humanize={settings.humanize}, timeout={timeout_ms}ms'
	)

	info(
		f'{account_name}: Provider proxy={"enabled" if provider_config.use_proxy else "disabled"} '
		f'({provider_name})'
	)

	try:
		context = await launch_login_context(settings, use_proxy=provider_config.use_proxy)
	except Exception as e:
		error(f'{account_name}: Browser launch failed: {e}')
		return None

	page = None
	try:
		page = await context.new_page()
		await prepare_browser_page(page)
		await navigate_login_page(
			page,
			login_url,
			timeout_ms,
			provider=provider_name,
			account_name=account_name,
		)

		await save_login_screenshot(page, provider_name, account_name, 'before-email-login')
		await login_with_email_form(
			page,
			email,
			password,
			timeout_ms,
			provider=provider_name,
			account_name=account_name,
		)

		console_url = f'{provider_config.domain}/console'
		user_profile = await verify_browser_login(page, console_url, timeout_ms)
		if not user_profile:
			cookies = await context.cookies()
			cookie_names = [c.get('name') for c in cookies if c.get('name')]
			error(f'{account_name}: Login failed - /api/user/self not verified')
			debug(f'{account_name}: Current URL: {page.url}')
			debug(f'{account_name}: Got cookies: {cookie_names}')
			await save_login_screenshot(page, provider_name, account_name, 'not-authenticated')
			await context.close()
			return None

		cookies = await context.cookies()
		all_cookies = {
			cookie.get('name'): cookie.get('value') for cookie in cookies if cookie.get('name') and cookie.get('value')
		}
		api_user = str(user_profile['id']) if user_profile.get('id') is not None else None

		success_msg = f'{account_name}: Login successful, got {len(all_cookies)} cookies'
		if is_debug_enabled() and api_user:
			success_msg += f', api_user={api_user}'
		success(success_msg)
		if keep_browser_open:
			return BrowserLoginResult(cookies=all_cookies, api_user=api_user, context=context, page=page)
		await context.close()
		return BrowserLoginResult(cookies=all_cookies, api_user=api_user)

	except Exception as e:
		error(f'{account_name}: Error during login: {e}')
		if page is not None:
			await save_login_screenshot(page, provider_name, account_name, 'login-error')
		await context.close()
		return None


async def login_with_github(
	account_name: str,
	provider_config,
	provider_name: str,
	github_cookies: dict,
) -> BrowserLoginResult | None:
	"""使用 GitHub 会话 cookies 通过浏览器 OAuth 登录，返回 cookies 与 api user id。"""
	step(f'{account_name}: Logging in with GitHub OAuth (session cookies)...')

	login_url = f'{provider_config.domain}{provider_config.login_path}'
	settings = load_browser_login_settings(
		account_name,
		provider_name,
		persist_profile=provider_config.persist_profile,
	)
	timeout_ms = settings.wait_timeout_ms

	debug(
		f'{account_name}: Browser profile={settings.profile_dir}, '
		f'persist={settings.persist_profile}, headless={settings.headless}, '
		f'humanize={settings.humanize}, timeout={timeout_ms}ms'
	)

	info(
		f'{account_name}: Provider proxy={"enabled" if provider_config.use_proxy else "disabled"} '
		f'({provider_name})'
	)

	try:
		context = await launch_login_context(
			settings,
			use_proxy=provider_config.use_proxy,
			proxy_bypass=os.getenv('CHECKIN_PROXY_BYPASS', 'github.com').strip() or None,
		)
	except Exception as e:
		error(f'{account_name}: Browser launch failed: {e}')
		return None

	page = None
	try:
		# Inject GitHub session cookies before navigating
		await inject_github_cookies(context, github_cookies)

		page = await context.new_page()
		await prepare_browser_page(page)
		await navigate_login_page(
			page,
			login_url,
			timeout_ms,
			provider=provider_name,
			account_name=account_name,
		)

		await save_login_screenshot(page, provider_name, account_name, 'before-github-login')
		# Extract domain for OAuth redirect detection
		from urllib.parse import urlparse

		expected_domain = urlparse(provider_config.domain).netloc
		page = await login_with_github_oauth(
			page,
			github_cookies,
			timeout_ms,
			provider=provider_name,
			account_name=account_name,
			expected_domain=expected_domain,
		)

		console_url = f'{provider_config.domain}/console'
		user_profile = await verify_browser_login(page, console_url, timeout_ms)
		if not user_profile:
			cookies = await context.cookies()
			cookie_names = [c.get('name') for c in cookies if c.get('name')]
			error(f'{account_name}: GitHub login failed - /api/user/self not verified')
			debug(f'{account_name}: Current URL: {page.url}')
			debug(f'{account_name}: Got cookies: {cookie_names}')
			await save_login_screenshot(page, provider_name, account_name, 'github-not-authenticated')
			await context.close()
			return None

		cookies = await context.cookies()
		all_cookies = {
			cookie.get('name'): cookie.get('value') for cookie in cookies if cookie.get('name') and cookie.get('value')
		}
		api_user = str(user_profile['id']) if user_profile.get('id') is not None else None

		success_msg = f'{account_name}: GitHub login successful, got {len(all_cookies)} cookies'
		if is_debug_enabled() and api_user:
			success_msg += f', api_user={api_user}'
		success(success_msg)
		await context.close()
		return BrowserLoginResult(cookies=all_cookies, api_user=api_user)

	except Exception as e:
		error(f'{account_name}: Error during GitHub login: {e}')
		if page is not None:
			await save_login_screenshot(page, provider_name, account_name, 'github-login-error')
		await context.close()
		return None


def get_user_info(client, headers, user_info_url: str):
	"""获取用户信息"""
	try:
		response = client.get(user_info_url, headers=headers, timeout=30)

		if response.status_code == 200:
			data = response.json()
			if data.get('success'):
				user_data = data.get('data', {})
				quota = round(user_data.get('quota', 0) / 500000, 2)
				used_quota = round(user_data.get('used_quota', 0) / 500000, 2)
				return {
					'success': True,
					'quota': quota,
					'used_quota': used_quota,
					'display': f':money: Current balance: ${quota}, Used: ${used_quota}',
				}
			message = data.get('message') or 'Unknown error'
			return {'success': False, 'error': f'Failed to get user info: {message}'}

		error = f'Failed to get user info: HTTP {response.status_code}'
		try:
			message = (response.json() or {}).get('message')
		except Exception:  # nosec B110
			message = None
		if message:
			error = f'{error} - {message}'
		return {'success': False, 'error': error}
	except Exception as e:
		return {'success': False, 'error': f'Failed to get user info: {str(e)[:50]}...'}


async def prepare_cookies(account_name: str, provider_config, user_cookies: dict) -> dict | None:
	"""准备请求所需的 cookies（可能包含 WAF cookies）"""
	waf_cookies = {}

	if provider_config.needs_waf_cookies():
		login_url = f'{provider_config.domain}{provider_config.login_path}'
		waf_cookies = await get_waf_cookies_with_browser(
			account_name,
			login_url,
			provider_config.waf_cookie_names,
			use_proxy=provider_config.use_proxy,
		)
		if not waf_cookies:
			error(f'{account_name}: Unable to get WAF cookies')
			return None
	else:
		info(f'{account_name}: Bypass WAF not required, using user cookies directly')

	return {**waf_cookies, **user_cookies}


async def check_in_via_browser(
	account_name: str,
	provider_config,
	api_user: str | None,
	page,
) -> tuple[bool, dict | None, dict | None]:
	"""在已登录的浏览器页面内完成签到和余额查询。

	用于绕过某些 WAF（如阿里云）对外部 HTTP 客户端的 TLS/HTTP 指纹拦截——
	通过浏览器内部的 fetch 调用 API，浏览器流量会被放行。

	返回与 ``run_check_in_requests`` 一致：(success, user_info_before, user_info_after)。
	"""
	api_user_header = provider_config.api_user_key
	api_user_value = api_user or provider_config.api_user_key and None

	# 签到前查询余额
	user_info_before = await fetch_user_info_in_browser(
		page,
		provider_config.domain,
		provider_config.user_info_path,
		api_user_header,
		api_user,
	)
	if user_info_before and user_info_before.get('success'):
		info(user_info_before['display'])
	elif user_info_before:
		warn(user_info_before.get('error', 'Unknown error'))

	success = await check_in_in_browser(
		page,
		provider_config.domain,
		provider_config.sign_in_path,
		api_user_header,
		api_user,
	)

	# 签到后查询余额
	user_info_after = await fetch_user_info_in_browser(
		page,
		provider_config.domain,
		provider_config.user_info_path,
		api_user_header,
		api_user,
	)
	if user_info_after and user_info_after.get('success'):
		info(user_info_after['display'])
	elif user_info_after:
		warn(user_info_after.get('error', 'Unknown error'))

	if not success:
		return False, user_info_before, user_info_after

	if not provider_config.needs_manual_check_in():
		info(f'{account_name}: Check-in completed automatically (triggered by user info request)')

	return True, user_info_before, user_info_after


def execute_check_in(client, account_name: str, provider_config, headers: dict):
	"""执行签到请求"""
	info(f'{account_name}: Executing check-in', tag='NETWORK')

	checkin_headers = headers.copy()
	checkin_headers.update({'Content-Type': 'application/json', 'X-Requested-With': 'XMLHttpRequest'})

	sign_in_url = f'{provider_config.domain}{provider_config.sign_in_path}'
	response = client.post(sign_in_url, headers=checkin_headers, timeout=30)

	info(f'{account_name}: Response status code {response.status_code}', tag='RESPONSE')

	if response.status_code == 200:
		try:
			result = response.json()
			if result.get('ret') == 1 or result.get('code') == 0 or result.get('success'):
				success(f'{account_name}: Check-in successful!')
				return True
			else:
				error_msg = result.get('msg', result.get('message', 'Unknown error'))
				already_checked_keywords = ['已经签到', '已签到', '重复签到', 'already checked', 'already signed']
				if any(keyword in error_msg.lower() for keyword in already_checked_keywords):
					success(f'{account_name}: Already checked in today')
					return True
				error(f'{account_name}: Check-in failed - {error_msg}')
				return False
		except json.JSONDecodeError:
			if 'success' in response.text.lower():
				success(f'{account_name}: Check-in successful!')
				return True
			else:
				error(f'{account_name}: Check-in failed - Invalid response format')
				return False
	else:
		error(f'{account_name}: Check-in failed - HTTP {response.status_code}')
		return False


def format_check_in_notification(detail: dict) -> str:
	"""格式化签到通知消息"""
	lines = [
		f'[CHECK-IN] {detail["name"]}',
		'  ━━━━━━━━━━━━━━━━━━━━',
		'  签到前',
		f'     余额: ${detail["before_quota"]:.2f}  |  累计消耗: ${detail["before_used"]:.2f}',
		'  签到后',
		f'     余额: ${detail["after_quota"]:.2f}  |  累计消耗: ${detail["after_used"]:.2f}',
	]

	has_reward = detail['check_in_reward'] != 0
	has_usage = detail['usage_increase'] != 0

	if has_reward or has_usage:
		lines.append('  ━━━━━━━━━━━━━━━━━━━━')

		if not has_reward and has_usage:
			lines.append('  今日已签到（期间有使用）')

		if has_reward:
			lines.append(f'  签到获得: +${detail["check_in_reward"]:.2f}')

		if has_usage:
			lines.append(f'  期间消耗: ${detail["usage_increase"]:.2f}')

		if detail['balance_change'] != 0:
			change_symbol = '+' if detail['balance_change'] > 0 else ''
			lines.append(f'  余额变化: {change_symbol}${detail["balance_change"]:.2f}')
	else:
		lines.extend(['  ━━━━━━━━━━━━━━━━━━━━', '  今日已签到，无变化'])

	return '\n'.join(lines)


def group_accounts_by_provider(
	accounts: list[AccountConfig],
) -> list[tuple[str, list[tuple[int, AccountConfig]]]]:
	"""按站点分组账号：同一站点的账号排在同一批连续处理。

	分组保持配置文件里的首次出现顺序，组内也保持原顺序，避免打乱用户预期。
	返回 ``[(站点名, [(原始索引, 账号), ...]), ...]``。
	"""
	groups: dict[str, list[tuple[int, AccountConfig]]] = {}
	for index, account in enumerate(accounts):
		groups.setdefault(account.provider or 'anyrouter', []).append((index, account))
	return list(groups.items())


def _format_money(value: float | None) -> str:
	"""额度统一格式化成两位小数的美元金额，缺失时返回占位符。"""
	if not isinstance(value, (int, float)):
		return '-'
	return f'${value:.2f}'


def format_account_summary(
	site: str,
	account_name: str,
	account_ok: bool,
	before: dict | None,
	after: dict | None,
	auth_method: str = '',
) -> str:
	"""单账号结果行：站点 / 账号 / 签到前后额度，一行即可看出这轮结果。

	示例：``站点：pinche 账号：哈哈哈 签到前额度：$1.23 签到后额度：$1.73
	累计消耗额度：$4.56 本次签到额度：+$0.50``
	"""
	parts = [f'站点：{site}', f'账号：{account_name}']
	before_ok = bool(before and before.get('success'))
	after_ok = bool(after and after.get('success'))
	if not after_ok:
		reason = str(after.get('error', '')).strip() if isinstance(after, dict) else ''
		if reason:
			parts.append(f'结果：失败（{reason[:80]}）')
		elif auth_method:
			parts.append(f'结果：失败（未取到账号额度，认证方式 {auth_method}，请检查凭据/网络）')
		else:
			parts.append('结果：失败（未取到账号额度，请检查令牌/网络）')
		return ' '.join(parts)

	after_quota = after['quota']
	after_used = after['used_quota']
	if not account_ok:
		parts.append('结果：失败')
	parts.append(f'签到前额度：{_format_money(before["quota"]) if before_ok else "-"}')
	parts.append(f'签到后额度：{_format_money(after_quota)}')

	used_text = f'累计消耗额度：{_format_money(after_used)}'
	reward_text = '本次签到额度：-'
	if before_ok:
		before_used = before['used_quota']
		usage_increase = after_used - before_used
		if usage_increase > 0:
			used_text += f'（本轮 +{_format_money(usage_increase)}）'
		reward = (after_quota + after_used) - (before['quota'] + before_used)
		sign = '+' if reward >= 0 else '-'
		reward_text = f'本次签到额度：{sign}{_format_money(abs(reward))}'
		if reward == 0 and account_ok:
			reward_text += '（今日已签到）'
	parts.extend([used_text, reward_text])
	return ' '.join(parts)

async def _check_in_with_password(
	account: AccountConfig,
	account_name: str,
	provider_config,
) -> tuple[bool, dict | None, dict | None]:
	"""账密认证：每轮强制执行完整的邮箱密码表单登录，再在浏览器内完成签到。"""
	info(f'{account_name}: Using auth method -> email/password', tag='AUTH')
	info(f'{account_name}: Attempting email/password login...')
	assert account.email is not None and account.password is not None
	login_result = await login_with_credentials(
		account_name,
		provider_config,
		account.provider,
		account.email,
		account.password,
		keep_browser_open=True,
	)
	if not login_result:
		error(f'{account_name}: Email/password login failed')
		return False, None, None

	info(f'{account_name}: Check-in via browser (bypassing WAF client fingerprint check)')
	try:
		return await check_in_via_browser(
			account_name,
			provider_config,
			login_result.api_user,
			login_result.page,
		)
	finally:
		if login_result.context is not None:
			try:
				await login_result.context.close()
			except Exception:  # nosec B110
				pass


async def _check_in_with_cookie(
	account: AccountConfig,
	account_name: str,
	provider_config,
) -> tuple[bool, dict | None, dict | None]:
	"""cookie 认证：注入已有 session cookies 到浏览器，在浏览器内签到并回写刷新后的 cookies。

	走浏览器而不是裸 httpx 的原因：
	- 站点若存在 WAF，浏览器流量天然被放行，无需预先判断有没有 WAF；
	- 会话滑动过期时服务端下发的刷新 cookie 只有浏览器能拿到，读回落盘后下一轮可继续复用。
	"""
	seed_cookies = parse_cookies(account.cookies)
	if not seed_cookies:
		error(f'{account_name}: cookies 为空或格式无法解析')
		return False, None, None
	if not account.api_user:
		error(f'{account_name}: cookie 认证必须配置 api_user')
		return False, None, None

	account_key = build_account_key(account.provider, account_name)
	state = load_cookie_state()
	cookies, cookie_source = resolve_cookies(account_key, seed_cookies, state)
	source_text = {'cache': '本地缓存', 'seed-changed': '配置已更新，忽略缓存', 'seed': '配置'}.get(
		cookie_source, cookie_source
	)
	info(f'{account_name}: Using auth method -> session cookies ({source_text}, {len(cookies)} cookie(s))', tag='AUTH')

	settings = load_browser_login_settings(account_name, account.provider, persist_profile=False)
	timeout_ms = settings.wait_timeout_ms
	try:
		context = await launch_login_context(settings, use_proxy=provider_config.use_proxy)
	except Exception as e:
		error(f'{account_name}: Browser launch failed: {e}')
		return False, None, None

	page = None
	try:
		page = await context.new_page()
		await prepare_browser_page(page)

		injected = await inject_domain_cookies(context, cookies, provider_config.domain)
		if not injected:
			error(f'{account_name}: 没有可注入的 cookie')
			return False, None, None

		console_url = f'{provider_config.domain}/console'
		user_profile = await verify_browser_login(page, console_url, timeout_ms)
		if not user_profile:
			await save_login_screenshot(page, account.provider, account_name, 'cookie-invalid')
			error(f'{account_name}: cookies 已失效，请重新登录站点获取 cookies 并更新配置')
			return False, None, {
				'success': False,
				'error': 'cookies 已失效，请重新登录站点获取 cookies 并更新 ANYROUTER_ACCOUNTS',
			}

		api_user = account.api_user
		if not api_user and user_profile.get('id') is not None:
			api_user = str(user_profile['id'])

		info(f'{account_name}: Check-in via browser (cookie session)')
		result = await check_in_via_browser(account_name, provider_config, api_user, page)

		refreshed = await context.cookies()
		latest_cookies = {c.get('name'): c.get('value') for c in refreshed if c.get('name') and c.get('value')}
		if update_cookies(account_key, seed_cookies, latest_cookies, state) and save_cookie_state(state):
			info(f'{account_name}: cookies 已回写 {len(latest_cookies)} 个，下轮优先复用')
		return result

	except Exception as e:
		error(f'{account_name}: cookie 认证执行异常: {e}')
		if page is not None:
			await save_login_screenshot(page, account.provider, account_name, 'cookie-checkin-error')
		return False, None, None
	finally:
		try:
			await context.close()
		except Exception:  # nosec B110
			pass


async def _check_in_with_token(
	account: AccountConfig,
	account_name: str,
	provider_config,
) -> tuple[bool, dict | None, dict | None]:
	"""access token 认证：只用 Authorization + New-Api-User 两个请求头，全程走 httpx，无需浏览器。

	适用于控制台以访问令牌（access token）鉴权的 NewAPI/OneAPI 系站点：
	- ``token`` 填站点后台「个人设置 → 访问令牌」生成的值；
	- ``api_user`` 用于 ``new-api-user`` 请求头，缺失时站点返回「未提供 New-Api-User」；
	- provider 的 ``sign_in_path`` 为空时（签到由用户信息接口触发），只请求 ``user_info_path``。
	"""
	if not account.token:
		error(f'{account_name}: token 认证必须配置 token')
		return False, None, None
	if not account.api_user:
		error(f'{account_name}: token 认证必须配置 api_user（用于请求头 {provider_config.api_user_key}）')
		return False, None, None

	auth_headers = {
		'Authorization': account.token.strip(),
		provider_config.api_user_key: account.api_user,
	}
	info(f'{account_name}: Using auth method -> access token', tag='AUTH')
	info(f'{account_name}: Check-in via HTTP API (no browser required)')

	success, user_info_before, user_info_after = await asyncio.to_thread(
		run_check_in_requests,
		{},
		account,
		account_name,
		provider_config,
		api_user_override=account.api_user,
		use_proxy=provider_config.use_proxy,
		extra_headers=auth_headers,
	)

	if not success:
		error_text = str(user_info_after.get('error', '')) if isinstance(user_info_after, dict) else ''
		if '401' in error_text or 'access token' in error_text.lower() or 'New-Api-User' in error_text:
			warn(
				f'{account_name}: 访问令牌可能已失效或未配置 api_user，请在站点后台重新生成后更新配置（token）',
				tag='HINT',
			)

	return success, user_info_before, user_info_after


def _now() -> float:
	"""当前时间戳（便于测试替换）。"""
	return time.time()


def _format_ts(value: float | None) -> str:
	"""时间戳转本地时间字符串，缺省时显示占位符。"""
	if not isinstance(value, (int, float)) or value <= 0:
		return '-'
	try:
		return datetime.fromtimestamp(value).strftime('%Y-%m-%d %H:%M:%S')
	except (OverflowError, OSError, ValueError):
		return '-'


def _state_entry(state: dict, account_key: str) -> dict:
	"""取出某账号的状态条目，兼容旧版纯 dict（只有 refresh_token 一个键）。"""
	entry = state.get(account_key)
	if isinstance(entry, dict):
		return entry
	if isinstance(entry, str) and entry:
		return {'refresh_token': entry}
	return {}


def _load_refresh_state() -> dict:
	"""读取 refresh token 状态（站点换发新 cookie 时落盘，下一轮优先复用）。"""
	path = os.getenv('CHECKIN_REFRESH_STATE_FILE', 'refresh_state.json')
	try:
		with open(path, encoding='utf-8') as handle:
			data = json.load(handle)
		return data if isinstance(data, dict) else {}
	except Exception:  # nosec B110
		return {}


def _save_refresh_state(state: dict) -> bool:
	path = os.getenv('CHECKIN_REFRESH_STATE_FILE', 'refresh_state.json')
	try:
		directory = os.path.dirname(path)
		if directory:
			os.makedirs(directory, exist_ok=True)
		# 先写临时文件再原子替换，避免进程被杀时留下半个 JSON
		tmp_path = f'{path}.tmp'
		with open(tmp_path, 'w', encoding='utf-8') as handle:
			json.dump(state, handle, ensure_ascii=False, indent=2)
		os.replace(tmp_path, path)
		return True
	except Exception as e:
		warn(f'Failed to save refresh state: {e}')
		return False


def _ordered_candidates(entry: dict, refresh_token: str) -> list[tuple[str, str]]:
	"""按可信度排出候选值：当前值 → 上一代值 → 配置值。

	站点并非「用一次就作废」——实测同一个旧值连续刷新 4 次仍全部 200，
	所以上一代值往往依然可用。把它当作兜底来源，可以在新值丢失时避免整条链失效。
	"""
	candidates: list[tuple[str, str]] = []
	for value, source in (
		(entry.get('refresh_token'), 'state'),
		(entry.get('previous_refresh_token'), 'state-prev'),
		(refresh_token, 'config'),
	):
		if value and all(value != item[0] for item in candidates):
			candidates.append((value, source))
	return candidates


def _demote_candidate(entry: dict, value: str, source: str) -> None:
	"""某个来源被判无效时：若它是当前值，就把上一代提升为当前值，避免继续用它。"""
	if source != 'state':
		return
	previous = entry.get('previous_refresh_token')
	if previous and previous != value:
		entry['refresh_token'] = previous
		entry.pop('previous_refresh_token', None)



# 站点用业务错误码区分失败原因，比 HTTP 状态码精确：来源校验失败发生在令牌校验之前，
# 换令牌、等重试都不会好，必须调整请求头或跟进站点接口变更。
_ORIGIN_ERROR_CODES = frozenset({'AUTH_ORIGIN_FORBIDDEN'})


def _extract_error(response) -> tuple[str, str]:
	"""从失败响应里取业务错误码与提示；不是 JSON 时退回 HTTP 状态。"""
	message = f'HTTP {response.status_code}'
	try:
		payload = response.json()
	except Exception:
		return '', message
	if not isinstance(payload, dict):
		return '', message
	code = str(payload.get('code') or '')
	detail = payload.get('message')
	if not detail and isinstance(payload.get('error'), dict):
		detail = payload['error'].get('message')
	if detail:
		message = f'{message} {detail}'
	return code, message


def _classify_refresh_error(status_code: int, code: str) -> str:
	"""归类刷新失败：origin=来源被拒，invalid=令牌无效，transient=可重试。"""
	if code in _ORIGIN_ERROR_CODES:
		return 'origin'
	if status_code in (401, 403):
		return 'invalid'
	return 'transient'


def _refresh_once(provider_config, cookie_value: str):
	"""单次刷新尝试。

	返回 (access_token, rotated, expires_at, status_code, message, error_code)；
	error_code 是站点返回的业务错误码，取不到时为空串。
	"""
	url = f'{provider_config.domain}{provider_config.refresh_path}'
	# 部分站点（如 pinche）会校验请求来源，缺 Origin/Referer 直接返回
	# 403 AUTH_ORIGIN_FORBIDDEN，令牌本身有效也换不到 access token。
	headers = {
		'Cookie': f'{provider_config.refresh_cookie_name}={cookie_value}',
		'Content-Type': 'application/json',
		'Accept': 'application/json, text/plain, */*',
		'Origin': provider_config.domain,
		'Referer': f'{provider_config.domain}/console',
		'User-Agent': 'Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/138.0.0.0 Safari/537.36',
	}
	client_kwargs: dict = {'timeout': 30.0}
	proxy_url = get_proxy_server(use_proxy=provider_config.use_proxy)
	if proxy_url:
		client_kwargs['proxy'] = proxy_url

	try:
		with httpx.Client(**client_kwargs) as client:
			response = client.post(url, headers=headers, json={})
	except Exception as e:
		# 0 表示没有拿到 HTTP 状态：网络抖动 / 超时 / DNS，服务端可能已经轮换，但响应丢了
		return None, None, None, 0, f'请求异常 {str(e)[:60]}', ''

	if response.status_code != 200:
		code, message = _extract_error(response)
		return None, None, None, response.status_code, message, code

	try:
		payload = response.json()
	except Exception:
		return None, None, None, response.status_code, '返回非 JSON', ''

	data = payload.get('data') or {}
	access_token = data.get('access_token')
	if not payload.get('success') or not isinstance(access_token, str) or not access_token:
		return None, None, None, response.status_code, str(payload.get('message') or '未返回 access_token'), ''

	rotated = None
	for raw in response.headers.get_list('set-cookie'):
		prefix = f'{provider_config.refresh_cookie_name}='
		if raw.startswith(prefix):
			value = raw[len(prefix) :].split(';', 1)[0]
			if value and value != cookie_value:
				rotated = value
			break

	expires_at = data.get('access_expires_at')
	if not isinstance(expires_at, int | float):
		expires_at = None
	return access_token, rotated, expires_at, response.status_code, '', ''


def _mark_refresh_origin_blocked(state: dict, account_key: str, message: str) -> None:
	"""记录「站点拒绝请求来源」：与令牌无关，同一提示只报一次，避免每轮刷屏。"""
	entry = _state_entry(state, account_key)
	if entry.get('origin_blocked_message') == message:
		return
	entry['origin_blocked_message'] = message
	entry['origin_blocked_at'] = _now()
	state[account_key] = entry
	_save_refresh_state(state)
	error(
		f'站点拒绝请求来源（{message}）：这不是令牌失效，换令牌或等待重试都不会恢复。'
		'请确认 provider 的 domain 与站点一致（Origin/Referer 由此生成），'
		'或站点已调整接口校验规则需要同步跟进',
		tag='REFRESH',
	)


def _mark_refresh_invalid(state: dict, account_key: str) -> None:
	"""记录「令牌已被服务端判无效」，同一代令牌只在首次记日志，避免每轮刷屏。"""
	entry = _state_entry(state, account_key)
	generation = int(entry.get('generation') or 0)
	if entry.get('invalid_generation') == generation and entry.get('invalid_reported'):
		return
	entry['invalid_generation'] = generation
	entry['invalid_reported'] = True
	entry['invalid_at'] = _now()
	# 已经明确失效了，未确认标记不再有意义，否则每轮都会重复提示「上轮未确认」
	entry.pop('unconfirmed_since', None)
	entry.pop('unconfirmed_reason', None)
	entry.pop('unconfirmed_key', None)
	state[account_key] = entry
	_save_refresh_state(state)
	last_ok = _format_ts(entry.get('last_success_at'))
	error(
		f'refresh token 已失效（第 {generation} 代，最后一次成功 {last_ok}），'
		'轮换链已断，必须重新登录站点复制 cookies 更新配置；在此之前不再重复报告',
		tag='REFRESH',
	)


def _mark_refresh_unconfirmed(state: dict, account_key: str, source: str, message: str) -> None:
	"""记录「本轮刷新未确认」：网络/5xx 失败，服务端可能已轮换但响应丢失。"""
	entry = _state_entry(state, account_key)
	generation = int(entry.get('generation') or 0)
	key = (generation, source)
	if entry.get('unconfirmed_key') == repr(key):
		return
	entry['unconfirmed_since'] = entry.get('unconfirmed_since') or _now()
	entry['unconfirmed_reason'] = message
	entry['unconfirmed_key'] = repr(key)
	state[account_key] = entry
	_save_refresh_state(state)
	warn(
		f'刷新未确认（第 {generation} 代，来源 {source}）：{message}；'
		'若下一轮返回 401，说明轮换值已丢失，需要人工更新 refresh_token',
		tag='REFRESH',
	)


def _refresh_access_token(account_key: str, provider_config, refresh_token: str) -> str | None:
	"""用登录态 refresh cookie 换取短效 access token（同步，供 asyncio.to_thread 调用）。

	优先用状态文件里最新的（轮换后的）值；一旦失效（401/403）自动回退到配置里的值，
	避免状态文件里的旧值挡住新配置；成功后把当前可用值写回状态文件。

	对失败做分级处理：

	- 401/403：值被服务端明确判无效，回退下一个来源，全部无效才记为「失效」；
	- 网络异常/5xx：服务端可能已轮换但响应丢了，旧值仍保留，只标记「未确认」，下轮再试。
	"""
	state = _load_refresh_state()
	entry = _state_entry(state, account_key)
	state_value = entry.get('refresh_token')
	unconfirmed_since = entry.get('unconfirmed_since')
	if unconfirmed_since:
		warn(
			f'上轮刷新未确认（{entry.get("unconfirmed_reason") or "网络异常"}，起始 {_format_ts(unconfirmed_since)}），'
			'本轮继续用同一令牌试探',
			tag='REFRESH',
		)

	candidates = _ordered_candidates(entry, refresh_token)
	if not candidates:
		error('refresh token 为空')
		return None

	attempts: list[tuple[str, int, str, str]] = []
	for value, source in candidates:
		access_token, rotated, expires_at, status, message, error_code = _refresh_once(provider_config, value)
		if not access_token:
			reason = _classify_refresh_error(status, error_code)
			attempts.append((source, status, message, reason))
			if reason == 'origin':
				# 来源校验发生在令牌校验之前：换来源、等下一轮都不会好，直接给出明确原因
				_mark_refresh_origin_blocked(state, account_key, message)
				return None
			if reason == 'invalid':
				warn(f'{source} 中的 refresh token 无效（{message}），尝试下一个来源')
				_demote_candidate(entry, value, source)
				continue
			# 无状态码（网络层失败）或 5xx：服务端可能已轮换，旧值作废但仍保留在 state 里
			warn(f'{source} 中的 refresh token 刷新未确认（{message}），保留现值待下轮重试')
			_mark_refresh_unconfirmed(state, account_key, source, message)
			return None

		if source == 'config' and state_value:
			info('状态文件里的 refresh token 已失效，已改用配置中的值')

		new_value = rotated or value
		entry = _state_entry(state, account_key)
		generation = int(entry.get('generation') or 0)
		previous = entry.get('previous_refresh_token')
		if rotated and new_value != entry.get('refresh_token'):
			generation += 1
			# 站点不会「用一次就作废」旧值（实测可连续复用），保留上一代作为兜底来源：
			# 万一新值在某次响应里丢失，下一轮还能退回上一代继续刷新。
			previous = entry.get('refresh_token') or previous
		# 每轮成功都刷新时间戳，便于定位轮换链断在哪一刻
		entry.update(
			refresh_token=new_value,
			generation=generation,
			last_success_at=_now(),
			last_access_expires_at=expires_at,
			consecutive_invalid=0,
		)
		if previous and previous != new_value:
			entry['previous_refresh_token'] = previous
		else:
			entry.pop('previous_refresh_token', None)
		entry.pop('unconfirmed_since', None)
		entry.pop('unconfirmed_reason', None)
		entry.pop('unconfirmed_key', None)
		# 成功即说明来源校验已通过，清掉之前的拦截标记
		entry.pop('origin_blocked_message', None)
		entry.pop('origin_blocked_at', None)
		state[account_key] = entry
		state_file = os.getenv('CHECKIN_REFRESH_STATE_FILE')
		if _save_refresh_state(state) and rotated and new_value != state_value:
			info(f'refresh token 已保存（第 {generation} 代，轮换后的新值；上一代已留作兜底）到 {state_file}')

		if expires_at:
			info(f'access token 已刷新，有效期至 {_format_ts(expires_at)}')
		else:
			info('access token 已刷新')
		return access_token

	# 所有来源都被明确判为无效（401/403，且不是来源校验失败）：轮换链已断，需要人工更新
	if attempts and all(reason == 'invalid' for *_, reason in attempts):
		_mark_refresh_invalid(state, account_key)
	return None


async def _check_in_with_refresh(
	account: AccountConfig,
	account_name: str,
	provider_config,
) -> tuple[bool, dict | None, dict | None]:
	"""refresh token 认证：用登录态 cookie 换短效 access token，再走 HTTP 签到，无需浏览器。

	适用于登录态存放在 HttpOnly cookie、控制台用短效 JWT（`Authorization: Bearer ...`）鉴权的站点。
	"""
	if not account.refresh_token:
		error(f'{account_name}: refresh 认证必须配置 refresh_token')
		return False, None, None
	if not account.api_user:
		error(f'{account_name}: refresh 认证必须配置 api_user（用于请求头 {provider_config.api_user_key}）')
		return False, None, None

	info(f'{account_name}: Using auth method -> refresh token', tag='AUTH')
	account_key = build_account_key(account.provider, account_name)
	access_token = await asyncio.to_thread(_refresh_access_token, account_key, provider_config, account.refresh_token)
	if not access_token:
		warn(
			f'{account_name}: refresh token 可能已失效，请从浏览器 cookie（{provider_config.refresh_cookie_name}）'
			'重新复制后更新配置',
			tag='HINT',
		)
		return False, None, None

	auth_value = access_token if access_token.lower().startswith('bearer ') else f'Bearer {access_token}'
	auth_headers = {
		'Authorization': auth_value,
		provider_config.api_user_key: account.api_user,
	}
	info(f'{account_name}: Check-in via HTTP API (no browser required)')

	return await asyncio.to_thread(
		run_check_in_requests,
		{},
		account,
		account_name,
		provider_config,
		api_user_override=account.api_user,
		use_proxy=provider_config.use_proxy,
		extra_headers=auth_headers,
	)


async def check_in_account(account: AccountConfig, account_index: int, app_config: AppConfig):
	"""为单个账号执行签到操作"""
	account_name = account.get_display_name(account_index)
	step(f'Starting to process {account_name}')

	provider_config = app_config.get_provider(account.provider)
	if not provider_config:
		error(f'{account_name}: Provider "{account.provider}" not found in configuration')
		return False, None, None

	info(f'{account_name}: Using provider "{account.provider}" ({provider_config.domain})')

	auth_method = account.resolve_auth_method()
	if auth_method == 'cookie':
		return await _check_in_with_cookie(account, account_name, provider_config)
	if auth_method == 'token':
		return await _check_in_with_token(account, account_name, provider_config)
	if auth_method == 'refresh':
		return await _check_in_with_refresh(account, account_name, provider_config)
	if auth_method == 'password':
		return await _check_in_with_password(account, account_name, provider_config)

	error(
		f'{account_name}: 不支持的认证方式 "{auth_method}"，'
		'请配置 auth / type="password"（email + password）、"cookie"（cookies + api_user）、'
		'"token"（token + api_user）或 "refresh"（refresh_token + api_user）'
	)
	return False, None, None


def run_check_in_requests(
	all_cookies: dict,
	account: AccountConfig,
	account_name: str,
	provider_config,
	*,
	api_user_override: str | None = None,
	use_proxy: bool = False,
	extra_headers: dict | None = None,
) -> tuple[bool, dict | None, dict | None]:
	"""执行 HTTP 签到请求（同步，避免在 async 上下文中使用阻塞 httpx）。"""
	try:
		client_kwargs: dict = {'http2': True, 'timeout': 30.0}
		proxy_url = get_proxy_server(use_proxy=use_proxy)
		if proxy_url:
			client_kwargs['proxy'] = proxy_url
			if is_debug_enabled():
				info(f'{account_name}: HTTP client proxy enabled: {proxy_url}')
			else:
				info(f'{account_name}: HTTP client proxy enabled')
		elif use_proxy:
			warn(f'{account_name}: Provider requires proxy but CHECKIN_PROXY_URL is not set')

		with httpx.Client(**client_kwargs) as client:
			client.cookies.update(all_cookies)

			headers = {
				'User-Agent': 'Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/138.0.0.0 Safari/537.36',
				'Accept': 'application/json, text/plain, */*',
				'Accept-Language': 'zh-CN,zh;q=0.9,en;q=0.8',
				'Accept-Encoding': 'gzip, deflate, br, zstd',
				'Referer': provider_config.domain,
				'Origin': provider_config.domain,
				'Connection': 'keep-alive',
				'Sec-Fetch-Dest': 'empty',
				'Sec-Fetch-Mode': 'cors',
				'Sec-Fetch-Site': 'same-origin',
			}

			api_user = api_user_override or account.api_user
			if api_user:
				headers[provider_config.api_user_key] = api_user
			if extra_headers:
				headers.update(extra_headers)

			user_info_url = f'{provider_config.domain}{provider_config.user_info_path}'
			user_info_before = get_user_info(client, headers, user_info_url)
			if user_info_before and user_info_before.get('success'):
				info(user_info_before['display'])
			elif user_info_before:
				warn(user_info_before.get('error', 'Unknown error'))

			if provider_config.needs_manual_check_in():
				success = execute_check_in(client, account_name, provider_config, headers)
				user_info_after = get_user_info(client, headers, user_info_url)
				return success, user_info_before, user_info_after

			user_info_after = get_user_info(client, headers, user_info_url)
			if user_info_after and user_info_after.get('success'):
				info(f'{account_name}: Check-in completed automatically (triggered by user info request)')
				return True, user_info_before, user_info_after
			error = user_info_after.get('error', 'Unknown error') if user_info_after else 'Unknown error'
			error(f'{account_name}: Auto check-in failed - {error}')
			return False, user_info_before, user_info_after

	except Exception as e:
		error(f'{account_name}: Error occurred during check-in process - {str(e)[:50]}...')
		return False, None, None


async def main():
	"""主函数"""
	if is_debug_enabled():
		info('DEBUG_MODE enabled')
		proxy_server = os.getenv('CHECKIN_PROXY_URL', '').strip()
		if proxy_server:
			info(f'Proxy endpoint available: {proxy_server} (enabled per provider use_proxy)')
		else:
			info('CHECKIN_PROXY_URL not set; providers with use_proxy=true will run without proxy')
	else:
		info('Debug mode disabled (set DEBUG_MODE=true to enable screenshots and verbose logs)')

	info('AnyRouter.top multi-account auto check-in script started', tag='SYSTEM')
	info(f'Execution time: {datetime.now().strftime("%Y-%m-%d %H:%M:%S")}', tag='TIME')

	app_config = AppConfig.load_from_env()
	info(f'Loaded {len(app_config.providers)} provider configuration(s)')
	if is_debug_enabled():
		for provider_name, provider in sorted(app_config.providers.items()):
			info(f'Provider "{provider_name}": use_proxy={provider.use_proxy}')

	accounts = load_accounts_config()
	if not accounts:
		error_msg = '[FAILED] Unable to load account configuration, program exits'
		error(error_msg)
		notify.push_message('AnyRouter Check-in Alert', error_msg, msg_type='text')
		sys.exit(1)

	info(f'Found {len(accounts)} account configurations')

	last_balance_hash = load_balance_hash()

	success_count = 0
	total_count = len(accounts)
	notification_content = []
	current_balances = {}
	account_check_in_details = {}
	need_notify = False
	balance_changed = False

	account_groups = group_accounts_by_provider(accounts)
	info(
		'站点分组：' + ', '.join(f'{site}×{len(group)}' for site, group in account_groups),
		tag='GROUP',
	)

	for site, group in account_groups:
		provider_config = app_config.get_provider(site)
		domain = provider_config.domain if provider_config else '未配置'
		with site_scope(site):
			step(f'===== 站点 {site}（{domain}）本批 {len(group)} 个账号 =====')
			site_success = 0
			for i, account in group:
				account_key = f'account_{i + 1}'
				account_name = account.get_display_name(i)
				try:
					account_ok, user_info_before, user_info_after = await check_in_account(account, i, app_config)
					if account_ok:
						success_count += 1
						site_success += 1

					should_notify_this_account = False

					if not account_ok:
						should_notify_this_account = True
						need_notify = True
						info(f'{account_name} failed, will send notification', tag='NOTIFY')

					if user_info_after and user_info_after.get('success'):
						current_quota = user_info_after['quota']
						current_used = user_info_after['used_quota']
						current_balances[account_key] = {'quota': current_quota, 'used': current_used}

						if user_info_before and user_info_before.get('success'):
							before_quota = user_info_before['quota']
							before_used = user_info_before['used_quota']
							after_quota = user_info_after['quota']
							after_used = user_info_after['used_quota']

							total_before = before_quota + before_used
							total_after = after_quota + after_used

							check_in_reward = total_after - total_before
							usage_increase = after_used - before_used
							balance_change = after_quota - before_quota

							account_check_in_details[account_key] = {
								'name': account_name,
								'before_quota': before_quota,
								'before_used': before_used,
								'after_quota': after_quota,
								'after_used': after_used,
								'check_in_reward': check_in_reward,
								'usage_increase': usage_increase,
								'balance_change': balance_change,
								'success': account_ok,
							}

					# 每个账号固定输出一行结果，方便按站点/账号 grep
					account_summary = format_account_summary(
						site,
						account_name,
						account_ok,
						user_info_before,
						user_info_after,
						account.resolve_auth_method() or '',
					)
					if account_ok:
						success(account_summary)
					else:
						error(account_summary)

					if should_notify_this_account:
						status = '[SUCCESS]' if account_ok else '[FAIL]'
						account_result = f'{status} {account_name}'
						if user_info_after and user_info_after.get('success'):
							account_result += f'\n{user_info_after["display"]}'
						elif user_info_after:
							account_result += f'\n{user_info_after.get("error", "Unknown error")}'
						notification_content.append(account_result)

				except Exception as e:
					error(f'{account_name} processing exception: {e}')
					error(format_account_summary(site, account_name, False, None, None))
					need_notify = True
					notification_content.append(f'[FAIL] {account_name} exception: {str(e)[:50]}...')

			info(f'站点 {site} 本批完成：{site_success}/{len(group)} 成功', tag='GROUP')
	info(f'本轮汇总：{success_count}/{total_count} 成功', tag='STATS')


	current_balance_hash = generate_balance_hash(current_balances) if current_balances else None
	if current_balance_hash:
		if last_balance_hash is None:
			balance_changed = True
			need_notify = True
			info('First run detected, will send notification with current balances', tag='NOTIFY')
		elif current_balance_hash != last_balance_hash:
			balance_changed = True
			need_notify = True
			info('Balance changes detected, will send notification', tag='NOTIFY')
		else:
			info('No balance changes detected')

	if balance_changed:
		for i, account in enumerate(accounts):
			account_key = f'account_{i + 1}'
			if account_key in account_check_in_details:
				detail = account_check_in_details[account_key]
				account_name = detail['name']
				account_result = format_check_in_notification(detail)
				if not any(account_name in item for item in notification_content):
					notification_content.append(account_result)

	if current_balance_hash:
		save_balance_hash(current_balance_hash)

	if need_notify and notification_content:
		summary = [
			'[STATS] Check-in result statistics:',
			f'[SUCCESS] Success: {success_count}/{total_count}',
			f'[FAIL] Failed: {total_count - success_count}/{total_count}',
		]

		if success_count == total_count:
			summary.append('[SUCCESS] All accounts check-in successful!')
		elif success_count > 0:
			summary.append('[WARN] Some accounts check-in successful')
		else:
			summary.append('[ERROR] All accounts check-in failed')

		time_info = f'[TIME] Execution time: {datetime.now().strftime("%Y-%m-%d %H:%M:%S")}'

		notify_content = '\n\n'.join([time_info, '\n'.join(notification_content), '\n'.join(summary)])
		screenshot_paths = take_pending_screenshots() if is_debug_enabled() else []
		if screenshot_paths:
			github_run_id = os.getenv('GITHUB_RUN_ID', '').strip()
			github_repo = os.getenv('GITHUB_REPOSITORY', '').strip()
			screenshot_hint = f'[SCREENSHOT] {len(screenshot_paths)} debug screenshot(s) saved'
			if github_run_id and github_repo:
				run_url = f'https://github.com/{github_repo}/actions/runs/{github_run_id}'
				screenshot_hint += f'. Download artifact `checkin-screenshots-{github_run_id}` from: {run_url}'
			else:
				screenshot_hint += ' to `checkin_screenshots/`'
			notify_content += f'\n\n{screenshot_hint}'

		info(notify_content, tag='NOTIFY')
		notify.push_message('AnyRouter Check-in Alert', notify_content, msg_type='text')
		info('Notification sent due to failures or balance changes', tag='NOTIFY')
	else:
		info('All accounts successful and no balance changes detected, notification skipped')

	sys.exit(0 if success_count > 0 else 1)



def acquire_run_lock():
	"""同一时间只让一个进程刷新/签到，避免 refresh token 并发轮换互相顶掉。"""
	lock_path = os.getenv('CHECKIN_LOCK_FILE', '').strip()
	if not lock_path or fcntl is None:
		return None
	try:
		handle = open(lock_path, 'a+')
	except Exception as e:
		warn(f'无法打开运行锁 {lock_path}: {e}')
		return None
	deadline = time.time() + float(os.getenv('CHECKIN_LOCK_TIMEOUT', '900'))
	waited = False
	while True:
		try:
			fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
			if waited:
				info('已获得运行锁')
			return handle
		except OSError:
			if not waited:
				info('等待其他进程释放运行锁...')
				waited = True
			if time.time() > deadline:
				warn('等待运行锁超时，继续执行（可能与其它进程并发）')
				handle.close()
				return None
			time.sleep(5)


def run_main():
	"""运行主函数：获取运行锁后执行一轮签到。"""
	lock = None
	try:
		lock = acquire_run_lock()
		asyncio.run(main())
	except KeyboardInterrupt:
		warn('Program interrupted by user')
		sys.exit(1)
	except SystemExit:
		raise
	except Exception as e:
		error(f'Error occurred during program execution: {e}')
		sys.exit(1)
	finally:
		if lock is not None:
			try:
				lock.close()
			except Exception:  # nosec B110
				pass


if __name__ == '__main__':
	run_main()
