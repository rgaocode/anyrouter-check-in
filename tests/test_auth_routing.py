"""认证方式解析与账号路由测试。"""

import json
import os
from types import SimpleNamespace

_ENV_KEYS = ('ANYROUTER_ACCOUNTS', 'PROVIDERS')
_ENV_SNAPSHOT = {key: os.environ.get(key) for key in _ENV_KEYS}

import checkin

# checkin 在模块级执行 load_dotenv()，会把 .env 里的配置写进环境变量。
# 这里还原导入前的快照，避免污染其它测试文件（例如 test_provider_config）。
for _key, _value in _ENV_SNAPSHOT.items():
	if _value is None:
		os.environ.pop(_key, None)
	else:
		os.environ[_key] = _value

from utils.config import AccountConfig, AppConfig, ProviderConfig, load_accounts_config


def _load_accounts(monkeypatch, accounts):
	monkeypatch.setenv('ANYROUTER_ACCOUNTS', json.dumps(accounts))
	return load_accounts_config()


def _provider_config(provider='newsite', domain='https://newsite.example.com'):
	return ProviderConfig(name=provider, domain=domain)


def _app_config(provider='newsite', domain='https://newsite.example.com'):
	return AppConfig(providers={provider: _provider_config(provider, domain)})


def test_resolve_auth_method_infers_password_for_legacy_account():
	account = AccountConfig(cookies={'session': 'x'}, api_user='1', email='a@b.c', password='p')
	assert account.resolve_auth_method() == 'password'


def test_resolve_auth_method_infers_cookie_for_cookie_only_account():
	assert AccountConfig(cookies={'session': 'x'}, api_user='1').resolve_auth_method() == 'cookie'


def test_resolve_auth_method_explicit_cookie_overrides_password():
	account = AccountConfig(cookies={'session': 'x'}, api_user='1', email='a@b.c', password='p', auth='cookie')
	assert account.resolve_auth_method() == 'cookie'


def test_resolve_auth_method_unknown_explicit_value_returns_none():
	assert AccountConfig(cookies={'session': 'x'}, api_user='1', auth='sms').resolve_auth_method() is None


def test_load_accounts_config_accepts_cookie_account(monkeypatch):
	accounts = _load_accounts(
		monkeypatch,
		[{'name': '小号', 'provider': 'newsite', 'auth': 'cookie', 'cookies': 'session=abc', 'api_user': '42'}],
	)
	assert accounts is not None
	assert len(accounts) == 1
	assert accounts[0].resolve_auth_method() == 'cookie'


def test_load_accounts_config_rejects_cookie_account_without_api_user(monkeypatch):
	assert _load_accounts(monkeypatch, [{'cookies': 'session=abc'}]) is None


def test_load_accounts_config_rejects_github_account(monkeypatch):
	assert _load_accounts(monkeypatch, [{'github_cookies': {'user_session': 'x'}}]) is None


async def test_check_in_account_routes_cookie_accounts(monkeypatch):
	calls = []

	async def fake_cookie(account, account_name, provider_config):
		calls.append(('cookie', account_name))
		return True, {'success': True}, {'success': True}

	async def fake_password(account, account_name, provider_config):
		calls.append(('password', account_name))
		return True, None, None

	monkeypatch.setattr(checkin, '_check_in_with_cookie', fake_cookie)
	monkeypatch.setattr(checkin, '_check_in_with_password', fake_password)

	account = AccountConfig(cookies={'session': 'x'}, api_user='42', provider='newsite', name='小号')
	success, _, _ = await checkin.check_in_account(account, 0, _app_config())

	assert success is True
	assert calls == [('cookie', '小号')]


async def test_check_in_account_keeps_password_route(monkeypatch):
	calls = []

	async def fake_cookie(account, account_name, provider_config):
		calls.append('cookie')
		return True, None, None

	async def fake_password(account, account_name, provider_config):
		calls.append('password')
		return True, None, None

	monkeypatch.setattr(checkin, '_check_in_with_cookie', fake_cookie)
	monkeypatch.setattr(checkin, '_check_in_with_password', fake_password)

	account = AccountConfig(email='a@b.c', password='p', provider='newsite', name='主号')
	success, _, _ = await checkin.check_in_account(account, 0, _app_config())

	assert success is True
	assert calls == ['password']


async def test_check_in_account_reports_unsupported_auth(monkeypatch):
	account = AccountConfig(cookies={'session': 'x'}, api_user='42', provider='newsite', name='小号', auth='sms')
	assert await checkin.check_in_account(account, 0, _app_config()) == (False, None, None)


class _FakeContext:
	def __init__(self, cookies):
		self._cookies = cookies
		self.closed = False

	async def new_page(self):
		return object()

	async def cookies(self):
		return [{'name': name, 'value': value} for name, value in self._cookies.items()]

	async def close(self):
		self.closed = True


def _patch_cookie_browser(monkeypatch, *, context, verify_profile, captured):
	async def fake_launch(settings, use_proxy=False, proxy_bypass=None):
		return context

	async def fake_prepare(page):
		return None

	async def fake_inject(ctx, cookies, domain):
		captured['injected'] = dict(cookies)
		return len(cookies)

	async def fake_verify(page, console_url, timeout_ms):
		return verify_profile

	async def fake_check_in(account_name, provider_config, api_user, page):
		captured['api_user'] = api_user
		return True, {'success': True, 'quota': 1.0}, {'success': True, 'quota': 2.0}

	monkeypatch.setattr(checkin, 'launch_login_context', fake_launch)
	monkeypatch.setattr(checkin, 'prepare_browser_page', fake_prepare)
	monkeypatch.setattr(checkin, 'inject_domain_cookies', fake_inject)
	monkeypatch.setattr(checkin, 'verify_browser_login', fake_verify)
	monkeypatch.setattr(checkin, 'check_in_via_browser', fake_check_in)
	monkeypatch.setattr(
		checkin, 'load_browser_login_settings', lambda *args, **kwargs: SimpleNamespace(wait_timeout_ms=1000)
	)


async def test_cookie_branch_injects_and_writes_back_cookies(monkeypatch, tmp_path):
	state_file = tmp_path / 'cookies_state.json'
	monkeypatch.setenv('CHECKIN_COOKIE_STATE_FILE', str(state_file))
	refreshed = {'session': 'refreshed', 'acw_tc': 'waf-cookie'}
	captured: dict = {}
	context = _FakeContext(refreshed)
	_patch_cookie_browser(monkeypatch, context=context, verify_profile={'id': 42}, captured=captured)

	account = AccountConfig(cookies='session=seed', api_user='42', provider='newsite', name='小号')
	success, before, after = await checkin._check_in_with_cookie(account, '小号', _provider_config())

	assert success is True
	assert before is not None
	assert after is not None
	assert before['quota'] == 1.0
	assert after['quota'] == 2.0
	# 首次运行使用配置里的 cookie
	assert captured['injected'] == {'session': 'seed'}
	assert captured['api_user'] == '42'
	assert context.closed is True

	# 浏览器内刷新后的 cookie 已回写
	state = json.loads(state_file.read_text(encoding='utf-8'))
	assert state['newsite:小号']['cookies'] == refreshed


async def test_cookie_branch_reports_invalid_cookie(monkeypatch, tmp_path):
	monkeypatch.setenv('CHECKIN_COOKIE_STATE_FILE', str(tmp_path / 'cookies_state.json'))
	captured: dict = {}
	context = _FakeContext({'session': 'seed'})
	_patch_cookie_browser(monkeypatch, context=context, verify_profile=None, captured=captured)

	account = AccountConfig(cookies={'session': 'seed'}, api_user='42', provider='newsite', name='小号')
	success, before, after = await checkin._check_in_with_cookie(account, '小号', _provider_config())

	assert success is False
	assert before is None
	assert after is not None
	assert 'cookies 已失效' in after['error']
	assert context.closed is True
