"""浏览器登录辅助函数"""

from __future__ import annotations

import asyncio
import json
import os
import re
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from utils.debug import debug_print, is_debug_enabled
from utils.popups import dismiss_popups, setup_popup_guard
from utils.proxy import get_playwright_proxy

if TYPE_CHECKING:
	from playwright.async_api import BrowserContext, Locator, Page

EMAIL_LOGIN_BUTTON_NAMES = (
	re.compile(r'邮箱或用户名'),
	re.compile(r'使用.*邮箱'),
	re.compile(r'Email or Username', re.I),
	re.compile(r'Sign in with Email', re.I),
	re.compile(r'Sign in with Email or Username', re.I),
)
EMAIL_LOGIN_ENTRY_SELECTORS = (
	'.semi-card button:has(.semi-icon-mail):not(form.semi-form button)',
	'.semi-card button:has([aria-label="mail"]):not(form.semi-form button)',
	'.semi-card button.semi-button-primary:has(.semi-icon-mail)',
	'button:has(.semi-icon-mail):not(form.semi-form button)',
)
LOGIN_PAGE_READY_SELECTORS = (
	'.semi-card button:has(.semi-icon-mail)',
	'.semi-card',
	'button:has(.semi-icon-mail)',
)
LOGIN_FORM_SELECTOR = 'form.semi-form'
USERNAME_SELECTORS = ('#username', 'input[name="username"]', 'input[name="email"]', 'input[type="email"]')
PASSWORD_SELECTORS = ('#password', 'input[name="password"]', 'input[type="password"]')  # nosec B105
SUBMIT_SELECTORS = (
	f'{LOGIN_FORM_SELECTOR} button[type="submit"]',
	'button[type="submit"]',
)
SESSION_COOKIE_NAME = 'session'
USER_SELF_API_SUFFIX = '/api/user/self'
CONSOLE_PATH = '/console'
DEFAULT_SCREENSHOT_DIR = 'checkin_screenshots'
DEFAULT_TIMEOUT_MS = 60_000
_pending_notify_screenshots: list[Path] = []
FORM_ACTION_TIMEOUT_MS = 15_000
EMAIL_TAB_TIMEOUT_MS = 8_000
WAF_READY_TIMEOUT_MS = 30_000
SESSION_WAIT_TIMEOUT_MS = 45_000
OAUTH_REDIRECT_TIMEOUT_MS = 60_000

GITHUB_LOGIN_BUTTON_SELECTORS = (
	'button:has(.semi-icon-github)',
	'button:has([aria-label="github"])',
	'a[href*="github.com/login/oauth"]',
	'button:has-text("GitHub")',
	'.semi-card button:has-text("GitHub")',
)
GITHUB_2FA_SELECTORS = ('#app_totp_code', 'input[name="otp"]')

_VISIBLE_CHECK_JS = """
	const isVisible = (el) => {
		if (!el || !el.isConnected) return false;
		const style = window.getComputedStyle(el);
		if (style.display === 'none' || style.visibility === 'hidden' || parseFloat(style.opacity) === 0) {
			return false;
		}
		const rect = el.getBoundingClientRect();
		return rect.width > 0 && rect.height > 0;
	};
	const countVisible = (selector) => [...document.querySelectorAll(selector)].filter(isVisible).length;
"""

_SITE_READY_JS = f"""() => {{
{_VISIBLE_CHECK_JS}
	const text = document.body?.innerText || '';
	const blocked = /请进行验证|为了更好的访问体验|访问受限|Access denied|verify you are human/i.test(text);
	if (blocked) return false;
	const wafBlockers = document.querySelector(
		'iframe[src*="captcha"], iframe[src*="verify"], iframe[src*="slide"], .nc-container, #nocaptcha'
	);
	if (wafBlockers) {{
		const rect = wafBlockers.getBoundingClientRect?.();
		if (rect && rect.width > 0 && rect.height > 0) return false;
	}}
	if (/\\/login/.test(location.pathname)) {{
		return countVisible('.semi-card') > 0 || countVisible('#username') > 0 || countVisible('button') >= 2;
	}}
	return countVisible('a') > 0 || countVisible('button') > 0;
}}"""

_LOGIN_SHELL_READY_JS = f"""() => {{
{_VISIBLE_CHECK_JS}
	const text = document.body?.innerText || '';
	const blocked = /请进行验证|为了更好的访问体验|访问受限|Access denied|verify you are human/i.test(text);
	if (blocked) return false;
	return countVisible('.semi-card') > 0 || countVisible('#username') > 0 || countVisible('button') >= 2;
}}"""

_OPEN_EMAIL_FORM_JS = """() => {
	const isVisible = (el) => {
		if (!el || !el.isConnected) return false;
		const style = window.getComputedStyle(el);
		if (style.display === 'none' || style.visibility === 'hidden' || parseFloat(style.opacity) === 0) {
			return false;
		}
		const rect = el.getBoundingClientRect();
		return rect.width > 0 && rect.height > 0;
	};

	const inDialog = (el) => !!el?.closest('[role="dialog"][aria-modal="true"], .semi-modal-content[role="dialog"]');

	const usernameSelectors = ['#username', 'input[name="username"]', 'input[name="email"]', 'input[type="email"]'];
	const findUsername = () => {
		for (const selector of usernameSelectors) {
			const el = document.querySelector(selector);
			if (isVisible(el)) return el;
		}
		return null;
	};

	if (findUsername()) return true;

	const entrySelectors = [
		'.semi-card button:has(.semi-icon-mail)',
		'.semi-card button:has([aria-label="mail"])',
	];
	for (const selector of entrySelectors) {
		for (const btn of document.querySelectorAll(selector)) {
			if (!isVisible(btn) || inDialog(btn) || btn.closest('form.semi-form')) continue;
			btn.click();
			if (findUsername()) return true;
		}
	}

	for (const tab of document.querySelectorAll('.semi-card .semi-tabs-tab')) {
		if (!isVisible(tab) || inDialog(tab)) continue;
		tab.click();
		if (findUsername()) return true;
	}

	return !!findUsername();
}"""


@dataclass
class BrowserLoginResult:
	cookies: dict[str, str]
	api_user: str | None = None
	context: Any | None = None  # type: ignore[name-defined]  # BrowserContext, kept open for browser-internal check-in
	page: Any | None = None  # type: ignore[name-defined]  # Page, kept open for browser-internal check-in


@dataclass(frozen=True)
class BrowserLoginSettings:
	headless: bool
	humanize: bool
	wait_timeout_ms: int
	profile_dir: Path
	cloakbrowser_binary_path: str | None
	persist_profile: bool


def _env_bool(name: str, default: bool) -> bool:
	raw = os.getenv(name)
	if raw is None:
		return default
	return raw.strip().lower() in {'1', 'true', 'yes', 'on'}


def load_browser_login_settings(
	account_name: str, provider: str, *, persist_profile: bool = True
) -> BrowserLoginSettings:
	profile_base = Path(os.getenv('CHECKIN_BROWSER_PROFILE_DIR', '.browser_profiles'))
	profile_dir = profile_base / provider / account_name
	humanize = _env_bool('CHECKIN_HUMANIZE', True)
	if provider == 'agentrouter':
		humanize = _env_bool('CHECKIN_HUMANIZE_AGENTROUTER', humanize)
	return BrowserLoginSettings(
		headless=_env_bool('CHECKIN_HEADLESS', True),
		humanize=humanize,
		wait_timeout_ms=int(os.getenv('CHECKIN_WAIT_TIMEOUT_MS', str(DEFAULT_TIMEOUT_MS))),
		profile_dir=profile_dir,
		cloakbrowser_binary_path=os.getenv('CLOAKBROWSER_BINARY_PATH', '').strip() or None,
		persist_profile=persist_profile,
	)


def _ensure_binary_path(settings: BrowserLoginSettings) -> None:
	if settings.cloakbrowser_binary_path:
		os.environ['CLOAKBROWSER_BINARY_PATH'] = settings.cloakbrowser_binary_path


class _EphemeralBrowserContext:
	def __init__(self, context: BrowserContext, browser) -> None:
		self._context = context
		self._browser = browser

	def __getattr__(self, name: str):
		return getattr(self._context, name)

	async def close(self, *args, **kwargs) -> None:
		try:
			await self._context.close(*args, **kwargs)
		finally:
			await self._browser.close()


async def launch_login_context(settings: BrowserLoginSettings, *, use_proxy: bool = False, proxy_bypass: str | None = None) -> BrowserContext:
	_ensure_binary_path(settings)

	launch_kwargs: dict = {
		'headless': settings.headless,
		'humanize': settings.humanize,
		'viewport': {'width': 1920, 'height': 1080},
	}
	if settings.humanize:
		launch_kwargs['human_preset'] = 'careful'

	proxy = get_playwright_proxy(use_proxy=use_proxy, bypass=proxy_bypass)
	extra_args: list[str] = []
	if not proxy:
		if use_proxy:
			print('[WARN] Provider requires proxy but CHECKIN_PROXY_URL is not set')
		else:
			# 显式直连：通过 Chromium 原生参数绕过系统级代理（Windows Internet Settings / HTTP_PROXY env），
			# 避免继承不可达代理导致 ERR_PROXY_CONNECTION_FAILED。
			extra_args = ['--proxy-server=direct://', '--proxy-bypass-list=*']
	if proxy:
		launch_kwargs['proxy'] = proxy
		if proxy.get('server') != 'direct://':
			if is_debug_enabled():
				msg = f'[INFO] Browser proxy enabled: {proxy["server"]}'
				if proxy.get('bypass'):
					msg += f' (bypass: {proxy["bypass"]})'
				print(msg)
			else:
				print('[INFO] Browser proxy enabled')
	elif extra_args:
		print('[INFO] Browser forced to direct connection (bypassing system proxy)')

	if extra_args:
		existing_args = launch_kwargs.get('args') or []
		launch_kwargs['args'] = list(existing_args) + extra_args

	if settings.persist_profile:
		from cloakbrowser import launch_persistent_context_async

		settings.profile_dir.mkdir(parents=True, exist_ok=True)
		return await launch_persistent_context_async(str(settings.profile_dir), **launch_kwargs)

	from cloakbrowser import launch_async

	context_kwargs = {'viewport': launch_kwargs.pop('viewport')}
	browser = await launch_async(**launch_kwargs)
	context = await browser.new_context(**context_kwargs)
	return _EphemeralBrowserContext(context, browser)


def get_screenshot_dir() -> Path:
	return Path(os.getenv('CHECKIN_SCREENSHOT_DIR', DEFAULT_SCREENSHOT_DIR))


def _sanitize_screenshot_part(value: str) -> str:
	cleaned = re.sub(r'[^\w.-]+', '_', value.strip())
	return cleaned or 'unknown'


async def save_login_screenshot(
	page: Page,
	provider: str,
	account_name: str,
	label: str,
) -> Path | None:
	if not is_debug_enabled():
		return None

	screenshot_dir = get_screenshot_dir()
	screenshot_dir.mkdir(parents=True, exist_ok=True)
	timestamp = datetime.now().strftime('%Y%m%d_%H%M%S')
	filename = (
		f'{_sanitize_screenshot_part(provider)}_{_sanitize_screenshot_part(account_name)}'
		f'_{timestamp}_{_sanitize_screenshot_part(label)}.png'
	)
	path = screenshot_dir / filename
	try:
		await page.screenshot(path=str(path), full_page=True, timeout=15_000)
		_pending_notify_screenshots.append(path)
		print(f'[INFO] Screenshot saved: {path}')
		return path
	except Exception as exc:
		print(f'[WARN] Failed to save screenshot ({label}): {exc}')
		return None


def take_pending_screenshots() -> list[Path]:
	"""取出待推送的登录截图列表并清空缓存。"""
	paths = list(_pending_notify_screenshots)
	_pending_notify_screenshots.clear()
	return paths


async def prepare_browser_page(page: Page) -> None:
	await setup_popup_guard(page)


async def wait_for_site_ready(page: Page, timeout_ms: int = WAF_READY_TIMEOUT_MS) -> None:
	"""等待 WAF 通过并关闭弹窗。"""
	waf_timeout = min(timeout_ms, WAF_READY_TIMEOUT_MS)
	await page.wait_for_load_state('domcontentloaded', timeout=waf_timeout)
	try:
		await page.wait_for_function(_SITE_READY_JS, timeout=waf_timeout)
	except Exception:
		await asyncio.sleep(3)
	closed = await dismiss_popups(page)
	if closed:
		print(f'[INFO] Dismissed {closed} popup dialog(s)')


async def _wait_for_optional_load_state(page: Page, state: str, timeout_ms: int) -> bool:
	try:
		await page.wait_for_load_state(state, timeout=timeout_ms)
		return True
	except Exception as exc:  # nosec B110
		debug_print(f'[INFO] Optional load state "{state}" not reached within {timeout_ms}ms: {exc}')
		return False


async def _settle_page(page: Page, delay_seconds: float, networkidle_timeout_ms: int) -> None:
	await asyncio.sleep(delay_seconds)
	await _wait_for_optional_load_state(page, 'networkidle', networkidle_timeout_ms)


async def _wait_for_login_shell(page: Page, timeout_ms: int) -> bool:
	shell_timeout = min(timeout_ms, 60_000)
	try:
		await page.wait_for_function(_LOGIN_SHELL_READY_JS, timeout=shell_timeout)
		return True
	except Exception:  # nosec B110
		return False


async def navigate_login_page(
	page: Page,
	login_url: str,
	timeout_ms: int,
	*,
	provider: str = '',
	account_name: str = '',
) -> None:
	"""预热站点、导航登录页并等待 SPA 渲染完成。"""
	from urllib.parse import urlparse

	parsed = urlparse(login_url)
	base_url = f'{parsed.scheme}://{parsed.netloc}/'
	attempt_timeout = min(timeout_ms, 60_000)

	try:
		print(f'[INFO] Warming up {base_url} before login')
		await page.goto(base_url, wait_until='load', timeout=attempt_timeout)
		await _settle_page(page, 3, 15_000)
		closed = await dismiss_popups(page)
		if closed:
			print(f'[INFO] Dismissed {closed} popup dialog(s) during warmup')
	except Exception as exc:
		print(f'[WARN] Warmup navigation failed: {exc}')

	for attempt in range(3):
		print(f'[INFO] Navigating login page (attempt {attempt + 1}/3): {login_url}')
		await page.goto(login_url, wait_until='load', timeout=attempt_timeout)
		await _settle_page(page, 5, 20_000)

		if await _wait_for_login_shell(page, attempt_timeout):
			await wait_for_site_ready(page, timeout_ms)
			if await page.evaluate(_LOGIN_SHELL_READY_JS):
				return

		print(f'[WARN] Login page shell not ready on attempt {attempt + 1}')
		await _log_login_page_state(page)
		if provider and account_name:
			await save_login_screenshot(page, provider, account_name, f'login-shell-attempt-{attempt + 1}')
		if attempt < 2:
			await asyncio.sleep(5)
			try:
				await page.reload(wait_until='load', timeout=attempt_timeout)
			except Exception:  # nosec B110
				pass

	raise TimeoutError(f'Login page never rendered: {login_url}')


async def has_session_cookie(page: Page) -> bool:
	cookies = await page.context.cookies()
	return any(c.get('name') == SESSION_COOKIE_NAME and c.get('value') for c in cookies)


def _extract_user_profile(payload: object) -> dict | None:
	if not isinstance(payload, dict):
		return None
	data = payload.get('data')
	if payload.get('success') is True and isinstance(data, dict) and data.get('id'):
		return data
	if payload.get('id'):
		return payload
	return None


async def _parse_user_self_response(response) -> dict | None:
	if USER_SELF_API_SUFFIX not in response.url or response.status != 200:
		return None
	try:
		payload = await response.json()
	except Exception:  # nosec B110
		return None
	return _extract_user_profile(payload)


async def is_logged_in(page: Page) -> bool:
	"""快速判断：是否在 /console，或仍停留在登录页。"""
	url = page.url.lower()
	if CONSOLE_PATH in url:
		return True
	if '/login' in url or '/signin' in url or '/sign-in' in url:
		return False

	try:
		if await page.locator('.semi-card button:has(.semi-icon-mail)').first.is_visible():
			return False
	except Exception:  # nosec B110
		pass
	return False


async def wait_for_session_cookie(page: Page, timeout_ms: int = SESSION_WAIT_TIMEOUT_MS) -> bool:
	deadline = time.monotonic() + timeout_ms / 1000
	while time.monotonic() < deadline:
		if await has_session_cookie(page):
			return True
		await asyncio.sleep(0.5)
	return False


async def wait_for_logged_in(page: Page, timeout_ms: int = SESSION_WAIT_TIMEOUT_MS) -> bool:
	deadline = time.monotonic() + timeout_ms / 1000
	while time.monotonic() < deadline:
		if await is_logged_in(page):
			return True
		await asyncio.sleep(0.5)
	return False


async def verify_browser_login(page: Page, console_url: str, timeout_ms: int) -> dict | None:
	"""跳转 /console 并拦截 /api/user/self，用浏览器会话确认登录用户。"""
	verify_timeout = min(timeout_ms, SESSION_WAIT_TIMEOUT_MS)
	captured_profile: dict | None = None
	verified = asyncio.Event()

	async def on_response(response) -> None:
		nonlocal captured_profile
		if captured_profile is not None:
			return
		profile = await _parse_user_self_response(response)
		if profile:
			captured_profile = profile
			verified.set()

	page.on('response', on_response)
	try:
		print(f'[INFO] Verifying login via {console_url} and {USER_SELF_API_SUFFIX}')
		await page.goto(console_url, wait_until='load', timeout=min(timeout_ms, 60_000))
		try:
			await page.wait_for_load_state('networkidle', timeout=20_000)
		except Exception:  # nosec B110
			pass

		if captured_profile is None:
			try:
				await asyncio.wait_for(verified.wait(), timeout=verify_timeout / 1000)
			except TimeoutError:
				pass
	finally:
		page.remove_listener('response', on_response)

	if captured_profile:
		if is_debug_enabled():
			user_id = captured_profile.get('id')
			username = captured_profile.get('username', '')
			print(f'[INFO] Login verified via {USER_SELF_API_SUFFIX}: id={user_id}, username={username}')
		else:
			print('[INFO] Login verified')
		return captured_profile

	if CONSOLE_PATH in page.url.lower():
		print(f'[WARN] Reached {CONSOLE_PATH} but {USER_SELF_API_SUFFIX} returned no user profile')
	else:
		debug_print(f'[WARN] Login verification failed: current URL={page.url}')
		print('[WARN] Login verification failed')
	return None


async def wait_for_waf_ready(page: Page, timeout_ms: int = WAF_READY_TIMEOUT_MS) -> None:
	await wait_for_site_ready(page, timeout_ms)


async def _first_visible_locator(page: Page, selectors: tuple[str, ...]) -> Locator | None:
	for selector in selectors:
		locator = page.locator(selector).first
		try:
			if await locator.is_visible():
				return locator
		except Exception:  # nosec B112
			continue
	return None


async def _is_email_form_visible(page: Page) -> bool:
	return await _first_visible_locator(page, USERNAME_SELECTORS) is not None


async def _dismiss_blocking_overlays(page: Page) -> None:
	if await _is_email_form_visible(page):
		return
	for _ in range(3):
		closed = await dismiss_popups(page)
		if closed == 0:
			break
		await asyncio.sleep(0.3)


async def _click_locator(button: Locator) -> bool:
	try:
		await button.scroll_into_view_if_needed()
		await button.click(timeout=FORM_ACTION_TIMEOUT_MS)
		return True
	except Exception:
		try:
			await button.click(force=True, timeout=FORM_ACTION_TIMEOUT_MS)
			return True
		except Exception:  # nosec B112
			return False


async def _wait_for_login_page_ready(page: Page, timeout_ms: int) -> None:
	if await _is_email_form_visible(page):
		return

	remaining_ms = timeout_ms
	for selector in LOGIN_PAGE_READY_SELECTORS:
		if remaining_ms <= 0:
			break
		try:
			await page.locator(selector).first.wait_for(state='visible', timeout=remaining_ms)
			return
		except Exception:  # nosec B112
			continue

	for pattern in EMAIL_LOGIN_BUTTON_NAMES:
		if remaining_ms <= 0:
			break
		try:
			await page.get_by_role('button', name=pattern).first.wait_for(state='visible', timeout=remaining_ms)
			return
		except Exception:  # nosec B112
			continue


async def _click_email_login_entry(page: Page) -> bool:
	for selector in EMAIL_LOGIN_ENTRY_SELECTORS:
		buttons = page.locator(selector)
		button_count = await buttons.count()
		for index in range(button_count):
			button = buttons.nth(index)
			try:
				if await button.is_visible():
					if await _click_locator(button):
						return True
			except Exception:  # nosec B112
				continue

	for pattern in EMAIL_LOGIN_BUTTON_NAMES:
		for scope in (page.locator('.semi-card'), page):
			try:
				button = scope.get_by_role('button', name=pattern).first
				if await button.is_visible() and await _click_locator(button):
					return True
			except Exception:  # nosec B112
				continue

	return False


async def _wait_for_username_input(page: Page, timeout_ms: int) -> bool:
	if timeout_ms <= 0:
		return await _is_email_form_visible(page)

	for selector in USERNAME_SELECTORS:
		try:
			await page.locator(selector).first.wait_for(state='visible', timeout=timeout_ms)
			return True
		except Exception:  # nosec B112
			continue
	return False


async def _log_login_page_state(page: Page) -> None:
	state = await page.evaluate(
		"""() => {
			const isVisible = (el) => {
				if (!el || !el.isConnected) return false;
				const style = window.getComputedStyle(el);
				if (style.display === 'none' || style.visibility === 'hidden' || parseFloat(style.opacity) === 0) return false;
				const rect = el.getBoundingClientRect();
				return rect.width > 0 && rect.height > 0;
			};
			const buttons = [...document.querySelectorAll('button')]
				.filter(isVisible)
				.map((b) => (b.innerText || '').trim().replace(/\\s+/g, ' ').slice(0, 60));
			return {
				title: document.title || '',
				readyState: document.readyState,
				bodySnippet: (document.body?.innerText || '').trim().replace(/\\s+/g, ' ').slice(0, 300),
				scriptCount: document.querySelectorAll('script').length,
				hasSemiCard: !!document.querySelector('.semi-card'),
				mailEntryCount: document.querySelectorAll('.semi-card button:has(.semi-icon-mail)').length,
				usernameVisible: isVisible(document.querySelector('#username')),
				modalVisible: [...document.querySelectorAll('div[role="dialog"][aria-modal="true"]')].some(isVisible),
				buttons: buttons.slice(0, 8),
			};
		}"""
	)
	debug_print(f'[INFO] Login page state: {state}')


async def _open_email_login_form(
	page: Page,
	timeout_ms: int,
	*,
	provider: str = '',
	account_name: str = '',
) -> None:
	deadline = time.monotonic() + timeout_ms / 1000

	await _dismiss_blocking_overlays(page)
	if await _is_email_form_visible(page):
		return

	ready_timeout = min(timeout_ms, WAF_READY_TIMEOUT_MS)
	try:
		await _wait_for_login_page_ready(page, ready_timeout)
	except Exception:  # nosec B110
		pass

	while time.monotonic() < deadline:
		remaining_ms = int((deadline - time.monotonic()) * 1000)
		if remaining_ms <= 0:
			break

		await _dismiss_blocking_overlays(page)
		if await _is_email_form_visible(page):
			return

		if await _click_email_login_entry(page):
			await asyncio.sleep(1)
			wait_ms = min(remaining_ms, FORM_ACTION_TIMEOUT_MS)
			if await _wait_for_username_input(page, wait_ms):
				return

		tabs = page.locator('.semi-card .semi-tabs-tab')
		tab_count = await tabs.count()
		for index in range(tab_count):
			tab = tabs.nth(index)
			if not await tab.is_visible():
				continue
			await tab.click(timeout=EMAIL_TAB_TIMEOUT_MS)
			wait_ms = min(int((deadline - time.monotonic()) * 1000), EMAIL_TAB_TIMEOUT_MS)
			if await _wait_for_username_input(page, wait_ms):
				return

		if await page.evaluate(_OPEN_EMAIL_FORM_JS):
			await asyncio.sleep(1)
			wait_ms = min(int((deadline - time.monotonic()) * 1000), FORM_ACTION_TIMEOUT_MS)
			if await _wait_for_username_input(page, wait_ms):
				return

		await asyncio.sleep(0.5)

	remaining_ms = int((deadline - time.monotonic()) * 1000)
	if remaining_ms > 0 and await _wait_for_username_input(page, remaining_ms):
		return

	debug_print(f'[INFO] Login page URL: {page.url}')
	await _log_login_page_state(page)
	if provider and account_name:
		await save_login_screenshot(page, provider, account_name, 'email-form-timeout')
	raise TimeoutError(f'Cannot open email login form, selectors: {USERNAME_SELECTORS}')


async def _set_input_value(locator: Locator, value: str, timeout_ms: int) -> None:
	click_timeout = min(timeout_ms, 5000)
	try:
		await locator.click(timeout=click_timeout)
	except Exception:
		try:
			await locator.click(force=True, timeout=click_timeout)
		except Exception:  # nosec B110
			pass

	try:
		await locator.fill(value, timeout=timeout_ms)
		if await locator.input_value(timeout=2000) == value:
			return
	except Exception:  # nosec B110
		pass

	await locator.evaluate(
		"""(el, v) => {
			const setter = Object.getOwnPropertyDescriptor(
				window.HTMLInputElement.prototype, 'value'
			)?.set;
			setter?.call(el, v);
			el.dispatchEvent(new Event('input', { bubbles: true }));
			el.dispatchEvent(new Event('change', { bubbles: true }));
		}""",
		value,
	)


async def fill_email_credentials(page: Page, email: str, password: str, timeout_ms: int) -> None:
	await _dismiss_blocking_overlays(page)
	action_timeout = min(timeout_ms, FORM_ACTION_TIMEOUT_MS)

	username_input = await _first_visible_locator(page, USERNAME_SELECTORS)
	if not username_input:
		for selector in USERNAME_SELECTORS:
			locator = page.locator(selector).first
			try:
				await locator.wait_for(state='visible', timeout=action_timeout)
				username_input = locator
				break
			except Exception:  # nosec B112
				continue
	if not username_input:
		raise TimeoutError(f'Cannot find username input: {USERNAME_SELECTORS}')

	password_input = await _first_visible_locator(page, PASSWORD_SELECTORS)
	if not password_input:
		for selector in PASSWORD_SELECTORS:
			locator = page.locator(selector).first
			try:
				await locator.wait_for(state='visible', timeout=action_timeout)
				password_input = locator
				break
			except Exception:  # nosec B112
				continue
	if not password_input:
		raise TimeoutError(f'Cannot find password input: {PASSWORD_SELECTORS}')

	await _set_input_value(username_input, email, action_timeout)
	await _set_input_value(password_input, password, action_timeout)


async def submit_login_form(page: Page, timeout_ms: int) -> None:
	action_timeout = min(timeout_ms, FORM_ACTION_TIMEOUT_MS)
	submit = await _first_visible_locator(page, SUBMIT_SELECTORS)
	if not submit:
		for selector in SUBMIT_SELECTORS:
			locator = page.locator(selector).first
			try:
				await locator.wait_for(state='visible', timeout=action_timeout)
				submit = locator
				break
			except Exception:  # nosec B112
				continue
	if not submit:
		raise TimeoutError(f'Cannot find submit button: {SUBMIT_SELECTORS}')
	try:
		await submit.click(timeout=action_timeout)
	except Exception:
		await submit.click(force=True, timeout=action_timeout)
	await _wait_for_optional_load_state(page, 'domcontentloaded', action_timeout)
	await _wait_for_optional_load_state(page, 'networkidle', min(timeout_ms, 30_000))
	await wait_for_logged_in(page, SESSION_WAIT_TIMEOUT_MS)


async def login_with_email_form(
	page: Page,
	email: str,
	password: str,
	timeout_ms: int,
	*,
	provider: str = '',
	account_name: str = '',
) -> None:
	await _open_email_login_form(
		page,
		timeout_ms,
		provider=provider,
		account_name=account_name,
	)
	await fill_email_credentials(page, email, password, timeout_ms)
	await submit_login_form(page, timeout_ms)


# ---------------------------------------------------------------------------
# GitHub OAuth login
# ---------------------------------------------------------------------------


async def _click_github_login_entry(page: Page) -> bool:
	"""Find and click the GitHub login button on the site login page."""
	for selector in GITHUB_LOGIN_BUTTON_SELECTORS:
		try:
			locator = page.locator(selector).first
			if await locator.is_visible():
				if await _click_locator(locator):
					return True
		except Exception:  # nosec B112
			continue

	# Fallback: search by role/text
	for scope in (page.locator('.semi-card'), page):
		try:
			button = scope.get_by_role('button', name=re.compile(r'GitHub', re.I)).first
			if await button.is_visible() and await _click_locator(button):
				return True
		except Exception:  # nosec B112
			continue

	return False


GITHUB_AUTHORIZE_SELECTORS = (
	'button[name="authorize"]',
	'button[type="submit"]:has-text("Authorize")',
	'button:has-text("Authorize")',
	'input[type="submit"][value*="Authorize"]',
	'#js-oauth-authorize-btn',
)


async def _handle_github_login_page(page: Page, timeout_ms: int) -> None:
	"""Detect GitHub login form / 2FA / authorize page while relying on cookie injection."""
	# Check for 2FA
	for selector in GITHUB_2FA_SELECTORS:
		try:
			if await page.locator(selector).first.is_visible():
				raise RuntimeError(
					'GitHub 2FA verification required. '
					'Please refresh your github_cookies or login manually once with CHECKIN_HEADLESS=false.'
				)
		except RuntimeError:
			raise
		except Exception:  # nosec B112
			continue

	# If we see a login form, the injected cookies are invalid/expired
	login_indicators = ('#login_field', 'input[name="login"]', '#password', 'input[name="password"]')
	for selector in login_indicators:
		try:
			if await page.locator(selector).first.is_visible():
				raise RuntimeError(
					'GitHub session cookies expired or invalid (login form appeared). '
					'Please update github_cookies with fresh values from your browser.'
				)
		except RuntimeError:
			raise
		except Exception:  # nosec B112
			continue

	# First-time OAuth may require clicking Authorize
	action_timeout = min(timeout_ms, FORM_ACTION_TIMEOUT_MS)
	for selector in GITHUB_AUTHORIZE_SELECTORS:
		try:
			locator = page.locator(selector).first
			if await locator.is_visible():
				print('[INFO] GitHub authorize page detected, clicking Authorize...')
				await _click_locator(locator)
				try:
					await page.wait_for_load_state('domcontentloaded', timeout=action_timeout)
				except Exception:  # nosec B110
					pass
				return
		except Exception:  # nosec B112
			continue


async def _wait_for_oauth_redirect(page: Page, expected_domain: str, timeout_ms: int) -> bool:
	"""Wait until the page URL redirects back to the expected domain."""
	deadline = time.monotonic() + timeout_ms / 1000
	while time.monotonic() < deadline:
		current_url = page.url.lower()
		if expected_domain in current_url and 'github.com' not in current_url:
			return True
		# Keep handling authorize/2FA/login while waiting
		if 'github.com' in current_url:
			try:
				await _handle_github_login_page(page, min(timeout_ms, FORM_ACTION_TIMEOUT_MS))
			except RuntimeError:
				raise
			except Exception:  # nosec B110
				pass
		await asyncio.sleep(0.5)
	return False


async def _wait_for_oauth_completion(
	page: Page,
	expected_domain: str,
	timeout_ms: int,
	*,
	oauth_popup: Page | None = None,
) -> Page:
	"""Wait for OAuth to finish, tracking either same-tab navigation or popup window.

	Returns the page that ends up on the site domain (popup may become the active one).
	Will not return early if the page is still on /login or /signin.
	"""
	redirect_timeout = min(timeout_ms, OAUTH_REDIRECT_TIMEOUT_MS)
	deadline = time.monotonic() + redirect_timeout / 1000
	pages = [p for p in (page, oauth_popup) if p is not None]
	login_paths = ('/login', '/signin', '/sign-in', 'about:blank')

	while time.monotonic() < deadline:
		for candidate in list(pages):
			try:
				if candidate.is_closed():
					continue
				url = candidate.url.lower().rstrip('/')
			except Exception:  # nosec B112
				continue

			# Skip blank/empty pages
			if url in ('about:blank', ''):
				continue

			if expected_domain and expected_domain in url and 'github.com' not in url:
				# Make sure we're not still on the login page
				if not any(p in url for p in login_paths):
					print(f'[INFO] OAuth redirect detected: {url}')
					return candidate
				# Still on login — keep waiting for redirect to /console or /

			if 'github.com' in url:
				print(f'[INFO] On GitHub OAuth page: {url[:80]}')
				try:
					await _handle_github_login_page(candidate, min(timeout_ms, FORM_ACTION_TIMEOUT_MS))
				except RuntimeError:
					raise
				except Exception:  # nosec B110
					pass

		# Newly opened pages (popup may appear slightly later)
		try:
			for extra in page.context.pages:
				if extra not in pages:
					pages.append(extra)
					print(f'[INFO] New page detected: {extra.url[:80]}')
		except Exception:  # nosec B110
			pass

		await asyncio.sleep(0.5)

	urls = []
	for candidate in pages:
		try:
			if not candidate.is_closed():
				urls.append(candidate.url)
		except Exception:  # nosec B110
			pass
	raise TimeoutError(
		f'OAuth redirect back to {expected_domain} timed out. Observed URLs: {urls or [page.url]}'
	)


async def inject_github_cookies(context: BrowserContext, github_cookies: dict[str, str]) -> None:
	"""Inject GitHub session cookies into the browser context.

	Use ``url`` (not domain) so Playwright accepts host-only cookies such as
	``__Host-user_session_same_site``. Session cookies get httpOnly when applicable.
	"""
	http_only_names = {'user_session', '_gh_sess', '__Host-user_session_same_site'}
	cookie_list: list[dict] = []
	for name, value in github_cookies.items():
		if not name or value is None or value == '':
			continue
		cookie_list.append(
			{
				'name': name,
				'value': str(value),
				'url': 'https://github.com/',
				'httpOnly': name in http_only_names,
				'secure': True,
				'sameSite': 'Lax',
			}
		)

	if not cookie_list:
		raise ValueError('github_cookies is empty after filtering')

	await context.add_cookies(cookie_list)
	print(f'[INFO] Injected {len(cookie_list)} GitHub session cookie(s)')

async def inject_domain_cookies(context: BrowserContext, cookies: dict[str, str], domain: str) -> int:
	"""把已有站点的 cookies 注入浏览器上下文，返回实际注入的数量。

	使用 ``url`` 而不是 ``domain``，这样 ``__Host-`` 前缀等 host-only cookie 才会被接受。
	注入后由浏览器携带这些 cookie 访问站点，服务端下发的刷新值可在签到后读回并落盘。
	"""
	origin = domain.rstrip('/')
	if not origin.startswith(('http://', 'https://')):
		origin = f'https://{origin}'
	origin = f'{origin}/'

	http_only_names = {'session'}
	cookie_list: list[dict] = []
	for name, value in (cookies or {}).items():
		if not name or value is None or value == '':
			continue
		cookie_name = str(name)
		cookie_list.append(
			{
				'name': cookie_name,
				'value': str(value),
				'url': origin,
				'httpOnly': cookie_name in http_only_names,
				'secure': origin.startswith('https://'),
				'sameSite': 'Lax',
			}
		)

	if not cookie_list:
		return 0

	try:
		await context.add_cookies(cookie_list)  # type: ignore[arg-type]  # dict 字面量等价于 SetCookieParam
	except Exception as e:
		print(f'[WARN] Failed to inject cookies for {origin}: {str(e)[:100]}')
		return 0

	print(f'[INFO] Injected {len(cookie_list)} site cookie(s) for {origin}')
	return len(cookie_list)


async def login_with_github_oauth(
	page: Page,
	github_cookies: dict[str, str],
	timeout_ms: int,
	*,
	provider: str = '',
	account_name: str = '',
	expected_domain: str = '',
) -> Page:
	"""Complete GitHub OAuth login flow using pre-injected GitHub session cookies.

	Steps:
	1. Inject GitHub cookies into browser context (done by caller).
	2. Click the GitHub login button on the site login page (may open popup).
	3. GitHub recognizes the session -> auto-authorize redirect.
	4. Wait for redirect back to the site.
	5. If GitHub login form appears -> cookies expired, raise error.

	Returns the page that landed on the provider domain after OAuth.
	"""
	_ = github_cookies  # injected by caller; kept for API compatibility
	print(f'[INFO] {account_name or "account"}: Starting GitHub OAuth login (cookie injection)...')

	oauth_popup: Page | None = None
	popup_future: asyncio.Future | None = None
	try:
		popup_future = page.context.wait_for_event('page', timeout=min(timeout_ms, 15_000))
	except Exception:  # nosec B110
		popup_future = None

	# Step 1: Click GitHub login button
	if not await _click_github_login_entry(page):
		if provider and account_name:
			await save_login_screenshot(page, provider, account_name, 'github-button-not-found')
		raise TimeoutError('Cannot find GitHub login button on login page')

	print(f'[INFO] {account_name or "account"}: Clicked GitHub login button, waiting for OAuth...')

	# Step 2: Capture popup window if OAuth opens a new tab
	if popup_future is not None:
			try:
				oauth_popup = await popup_future
				print(f'[INFO] {account_name or "account"}: OAuth opened in popup window')
				# Wait for the popup to actually navigate away from about:blank
				try:
					await oauth_popup.wait_for_load_state('domcontentloaded', timeout=min(timeout_ms, 30_000))
				except Exception:  # nosec B110
					pass
				# If popup is still at about:blank after a short wait, the navigation may have failed
				if oauth_popup.url == 'about:blank':
					print(f'[WARN] {account_name or "account"}: OAuth popup stuck at about:blank, waiting for navigation...')
					try:
						await oauth_popup.wait_for_url(
							lambda url: url != 'about:blank',
							timeout=min(timeout_ms, 20_000),
						)
					except Exception:  # nosec B110
						pass
			except Exception:  # nosec B110
				oauth_popup = None

	await asyncio.sleep(1.5)
	try:
		await page.wait_for_load_state('domcontentloaded', timeout=min(timeout_ms, 15_000))
	except Exception:  # nosec B110
		pass

	# Step 3: Wait for OAuth completion (same tab or popup)
	active_page = page
	if expected_domain:
		try:
			active_page = await _wait_for_oauth_completion(
				page,
				expected_domain,
				timeout_ms,
				oauth_popup=oauth_popup,
			)
		except TimeoutError:
			if provider and account_name:
				await save_login_screenshot(page, provider, account_name, 'oauth-redirect-timeout')
				if oauth_popup is not None and not oauth_popup.is_closed():
					await save_login_screenshot(
						oauth_popup, provider, account_name, 'oauth-popup-timeout'
					)
			raise
	else:
		# No domain hint: still try to handle GitHub pages we can see
		for candidate in (oauth_popup, page):
			if candidate is None:
				continue
			try:
				if not candidate.is_closed() and 'github.com' in candidate.url.lower():
					await _handle_github_login_page(candidate, timeout_ms)
					active_page = candidate
			except RuntimeError:
				raise
			except Exception:  # nosec B110
				pass

	# Wait for session cookie on the page that completed OAuth
	if not await wait_for_session_cookie(active_page, SESSION_WAIT_TIMEOUT_MS):
		if provider and account_name:
			await save_login_screenshot(active_page, provider, account_name, 'oauth-no-session')
		raise TimeoutError(f'OAuth finished but session cookie was not set. Current URL: {active_page.url}')

	print(f'[SUCCESS] {account_name or "account"}: GitHub OAuth login completed')
	return active_page


_BROWSER_FETCH_USER_INFO_JS = """async ({url, apiUserHeader, apiUserValue, withCredentials}) => {
	const headers = {'Accept': 'application/json, text/plain, */*'};
	if (apiUserHeader && apiUserValue) {
		headers[apiUserHeader] = String(apiUserValue);
	}
	const resp = await fetch(url, {method: 'GET', credentials: withCredentials ? 'include' : 'omit', headers});
	const ct = resp.headers.get('content-type') || '';
	const text = await resp.text();
	return {status: resp.status, contentType: ct, body: text.slice(0, 4000)};
}"""


_BROWSER_FETCH_SIGN_IN_JS = """async ({url, apiUserHeader, apiUserValue, withCredentials}) => {
	const headers = {
		'Accept': 'application/json, text/plain, */*',
		'Content-Type': 'application/json',
		'X-Requested-With': 'XMLHttpRequest',
	};
	if (apiUserHeader && apiUserValue) {
		headers[apiUserHeader] = String(apiUserValue);
	}
	const resp = await fetch(url, {method: 'POST', credentials: withCredentials ? 'include' : 'omit', headers, body: '{}'});
	const ct = resp.headers.get('content-type') || '';
	const text = await resp.text();
	return {status: resp.status, contentType: ct, body: text.slice(0, 4000)};
}"""


async def fetch_user_info_in_browser(
	page: Page,
	domain: str,
	user_info_path: str,
	api_user_header: str,
	api_user_value: str | int | None,
) -> dict | None:
	"""在已登录的浏览器页面内 fetch 用户信息接口，绕过 WAF 的客户端 TLS/HTTP 指纹校验。

	返回结构与 get_user_info 一致：{'success': True, 'quota': ..., 'used_quota': ..., 'display': ...}
	失败时返回 {'success': False, 'error': ...}。
	"""
	url = f'{domain.rstrip("/")}{user_info_path}'
	try:
		result = await page.evaluate(
			_BROWSER_FETCH_USER_INFO_JS,
			{
				'url': url,
				'apiUserHeader': api_user_header,
				'apiUserValue': api_user_value,
				'withCredentials': True,
			},
		)
	except Exception as exc:
		return {'success': False, 'error': f'Browser fetch /api/user/self failed: {str(exc)[:120]}'}

	if 'application/json' not in (result.get('contentType') or '').lower():
		return {
			'success': False,
			'error': f'Browser fetch returned non-JSON (status={result.get("status")}, ct={result.get("contentType")}, body[:80]={str(result.get("body",""))[:80]})',
		}

	try:
		data = json.loads(result['body'])
	except Exception as exc:
		return {'success': False, 'error': f'Browser fetch JSON parse failed: {str(exc)[:80]}'}

	if not data.get('success'):
		return {'success': False, 'error': f'API returned failure: {data.get("message", data.get("msg", "unknown"))}'}

	user_data = data.get('data') or {}
	quota = round(user_data.get('quota', 0) / 500000, 2)
	used_quota = round(user_data.get('used_quota', 0) / 500000, 2)
	return {
		'success': True,
		'quota': quota,
		'used_quota': used_quota,
		'display': f':money: Current balance: ${quota}, Used: ${used_quota}',
	}


async def check_in_in_browser(
	page: Page,
	domain: str,
	sign_in_path: str | None,
	api_user_header: str,
	api_user_value: str | int | None,
) -> bool:
	"""在已登录的浏览器页面内调用签到接口，绕过 WAF 客户端指纹校验。

	- sign_in_path 为空时视为自动签到（agentrouter），直接返回 True。
	- 返回是否成功（含已签到）。
	"""
	if not sign_in_path:
		return True

	url = f'{domain.rstrip("/")}{sign_in_path}'
	try:
		result = await page.evaluate(
			_BROWSER_FETCH_SIGN_IN_JS,
			{
				'url': url,
				'apiUserHeader': api_user_header,
				'apiUserValue': api_user_value,
				'withCredentials': True,
			},
		)
	except Exception as exc:
		print(f'[FAILED] Browser sign_in fetch error: {str(exc)[:120]}')
		return False

	body = result.get('body', '')
	# 已签到关键词
	already_keywords = ['已经签到', '已签到', '重复签到', 'already checked', 'already signed']
	if any(k in body.lower() for k in already_keywords):
		print('[SUCCESS] Already checked in today')
		return True

	if 'application/json' in (result.get('contentType') or '').lower():
		try:
			data = json.loads(body)
		except Exception:
			data = {}
		if data.get('ret') == 1 or data.get('code') == 0 or data.get('success'):
			return True
		error_msg = data.get('msg', data.get('message', body[:120]))
		print(f'[FAILED] Sign-in API returned: {error_msg}')
		return False

	if result.get('status') == 200 and 'success' in body.lower():
		return True
	print(f'[FAILED] Sign-in returned non-JSON: status={result.get("status")}, body[:120]={body[:120]}')
	return False
