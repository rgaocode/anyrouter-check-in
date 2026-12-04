"""认证方式解析与账号路由测试。"""

import json
import os
from types import SimpleNamespace

import httpx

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


def test_resolve_auth_method_infers_token():
	assert AccountConfig(token='tok', api_user='42').resolve_auth_method() == 'token'


def test_resolve_auth_method_explicit_token_overrides_cookie():
	account = AccountConfig(cookies={'session': 'x'}, api_user='42', token='tok', auth='token')
	assert account.resolve_auth_method() == 'token'


def test_load_accounts_config_accepts_token_account(monkeypatch):
	accounts = _load_accounts(
		monkeypatch,
		[{'name': '令牌号', 'provider': 'newsite', 'auth': 'token', 'token': 'tok', 'api_user': '42'}],
	)
	assert accounts is not None
	assert accounts[0].resolve_auth_method() == 'token'
	assert accounts[0].token == 'tok'


def test_load_accounts_config_accepts_access_token_alias(monkeypatch):
	accounts = _load_accounts(monkeypatch, [{'access_token': 'tok', 'api_user': '42'}])
	assert accounts is not None
	assert accounts[0].token == 'tok'
	assert accounts[0].resolve_auth_method() == 'token'


def test_load_accounts_config_rejects_token_account_without_api_user(monkeypatch):
	assert _load_accounts(monkeypatch, [{'auth': 'token', 'token': 'tok'}]) is None


def test_load_accounts_config_rejects_token_auth_without_token(monkeypatch):
	assert _load_accounts(monkeypatch, [{'auth': 'token', 'cookies': 'session=abc', 'api_user': '42'}]) is None


async def test_check_in_account_routes_token_accounts(monkeypatch):
	calls = []

	async def fake_token(account, account_name, provider_config):
		calls.append(('token', account_name))
		return True, {'success': True}, {'success': True}

	monkeypatch.setattr(checkin, '_check_in_with_token', fake_token)

	account = AccountConfig(token='tok', api_user='42', provider='newsite', name='令牌号')
	success, _, _ = await checkin.check_in_account(account, 0, _app_config())

	assert success is True
	assert calls == [('token', '令牌号')]


async def test_token_branch_requires_token_and_api_user():
	assert await checkin._check_in_with_token(
		AccountConfig(token='tok', provider='newsite'), '令牌号', _provider_config()
	) == (False, None, None)
	assert await checkin._check_in_with_token(
		AccountConfig(api_user='42', provider='newsite'), '令牌号', _provider_config()
	) == (False, None, None)


async def test_token_branch_sends_authorization_and_api_user_headers(monkeypatch):
	captured: dict = {}

	def fake_requests(all_cookies, account, account_name, provider_config, **kwargs):
		captured['cookies'] = all_cookies
		captured['headers'] = kwargs.get('extra_headers')
		return (
			True,
			{'success': True, 'quota': 1.0, 'used_quota': 0.0},
			{'success': True, 'quota': 2.0, 'used_quota': 0.0},
		)

	monkeypatch.setattr(checkin, 'run_check_in_requests', fake_requests)

	account = AccountConfig(token='tok', api_user='42', provider='newsite', name='令牌号')
	success, before, after = await checkin._check_in_with_token(account, '令牌号', _provider_config())

	assert success is True
	assert before is not None and before['quota'] == 1.0
	assert after is not None and after['quota'] == 2.0
	assert captured['cookies'] == {}
	assert captured['headers'] == {'Authorization': 'tok', 'new-api-user': '42'}


def test_type_alias_selects_token_auth(monkeypatch):
	accounts = _load_accounts(monkeypatch, [{'type': 'token', 'token': 'tok', 'api_user': '42'}])
	assert accounts is not None
	assert accounts[0].resolve_auth_method() == 'token'


def test_type_alias_selects_password_auth(monkeypatch):
	accounts = _load_accounts(monkeypatch, [{'type': 'email', 'email': 'a@b.c', 'password': 'p', 'api_user': '42'}])
	assert accounts is not None
	assert accounts[0].resolve_auth_method() == 'password'


def test_auth_field_wins_over_type(monkeypatch):
	accounts = _load_accounts(
		monkeypatch,
		[{'auth': 'cookie', 'type': 'token', 'cookies': 'session=x', 'token': 'tok', 'api_user': '42'}],
	)
	assert accounts is not None
	assert accounts[0].resolve_auth_method() == 'cookie'


async def test_mixed_accounts_route_each_own_way(monkeypatch):
	"""同一份配置里账密账号与 token 账号共存，各自走自己的分支。"""
	calls = []

	async def fake_password(account, account_name, provider_config):
		calls.append(('password', account_name))
		return True, None, None

	async def fake_token(account, account_name, provider_config):
		calls.append(('token', account_name))
		return True, None, None

	monkeypatch.setattr(checkin, '_check_in_with_password', fake_password)
	monkeypatch.setattr(checkin, '_check_in_with_token', fake_token)

	accounts = _load_accounts(
		monkeypatch,
		[
			{'name': '账密号', 'provider': 'newsite', 'type': 'password', 'email': 'a@b.c', 'password': 'p'},
			{'name': '令牌号', 'provider': 'newsite', 'type': 'token', 'token': 'tok', 'api_user': '42'},
		],
	)
	assert accounts is not None
	assert len(accounts) == 2

	app_config = _app_config()
	for index, account in enumerate(accounts):
		success, _, _ = await checkin.check_in_account(account, index, app_config)
		assert success is True

	assert calls == [('password', '账密号'), ('token', '令牌号')]


def test_resolve_auth_method_infers_refresh_token():
	assert AccountConfig(refresh_token='r', api_user='42').resolve_auth_method() == 'refresh'


def test_load_accounts_config_accepts_refresh_account(monkeypatch):
	accounts = _load_accounts(monkeypatch, [{'type': 'refresh', 'refresh_token': 'r', 'api_user': '10633'}])
	assert accounts is not None
	assert accounts[0].resolve_auth_method() == 'refresh'


def test_load_accounts_config_rejects_refresh_without_required_fields(monkeypatch):
	assert _load_accounts(monkeypatch, [{'type': 'refresh', 'api_user': '10633'}]) is None
	assert _load_accounts(monkeypatch, [{'type': 'refresh', 'refresh_token': 'r'}]) is None


async def test_refresh_branch_exchanges_token_and_sends_bearer(monkeypatch):
	captured: dict = {}

	def fake_refresh(account_key, provider_config, refresh_token):
		captured['account_key'] = account_key
		captured['refresh_path'] = provider_config.refresh_path
		captured['refresh_token'] = refresh_token
		return 'jwt-value'

	def fake_requests(all_cookies, account, account_name, provider_config, **kwargs):
		captured['cookies'] = all_cookies
		captured['headers'] = kwargs.get('extra_headers')
		return True, {'success': True, 'quota': 1.0}, {'success': True, 'quota': 1.0}

	monkeypatch.setattr(checkin, '_refresh_access_token', fake_refresh)
	monkeypatch.setattr(checkin, 'run_check_in_requests', fake_requests)

	account = AccountConfig(refresh_token='cookie-value', api_user='10633', provider='newsite', name='拼车站')
	success, _, _ = await checkin._check_in_with_refresh(account, '拼车站', _provider_config())

	assert success is True
	assert captured['refresh_token'] == 'cookie-value'
	assert captured['refresh_path'] == '/api/user/auth/refresh'
	assert captured['cookies'] == {}
	assert captured['headers'] == {'Authorization': 'Bearer jwt-value', 'new-api-user': '10633'}


async def test_check_in_account_routes_refresh_accounts(monkeypatch):
	calls = []

	async def fake_refresh(account, account_name, provider_config):
		calls.append(('refresh', account_name))
		return True, None, None

	monkeypatch.setattr(checkin, '_check_in_with_refresh', fake_refresh)

	account = AccountConfig(refresh_token='r', api_user='10633', provider='newsite', name='拼车站')
	success, _, _ = await checkin.check_in_account(account, 0, _app_config())

	assert success is True
	assert calls == [('refresh', '拼车站')]


def test_refresh_access_token_persists_rotated_cookie(monkeypatch, tmp_path):
	state_file = tmp_path / 'refresh.json'
	monkeypatch.setenv('CHECKIN_REFRESH_STATE_FILE', str(state_file))

	class FakeClient:
		def __init__(self, **kwargs):
			pass

		def __enter__(self):
			return self

		def __exit__(self, *args):
			return False

		def post(self, url, headers=None, json=None):
			return httpx.Response(
				200,
				headers=[('set-cookie', 'new_api_refresh=rotated-value; Path=/; HttpOnly')],
				json={'success': True, 'data': {'access_token': 'jwt-value', 'access_expires_at': 1796201031}},
			)

	monkeypatch.setattr(checkin.httpx, 'Client', FakeClient)

	token = checkin._refresh_access_token('newsite:拼车站', _provider_config(), 'old-value')

	assert token == 'jwt-value'
	state = json.loads(state_file.read_text(encoding='utf-8'))
	assert state['newsite:拼车站']['refresh_token'] == 'rotated-value'

def test_refresh_falls_back_to_config_token_when_state_is_stale(monkeypatch, tmp_path):
	state_file = tmp_path / 'refresh.json'
	state_file.write_text(json.dumps({'newsite:续期号': {'refresh_token': 'stale-state'}}), encoding='utf-8')
	monkeypatch.setenv('CHECKIN_REFRESH_STATE_FILE', str(state_file))

	class FakeResponse:
		def __init__(self, status, payload=None, headers=None):
			self.status_code = status
			self._payload = payload or {}
			self.headers = httpx.Headers(headers or [])

		def json(self):
			return self._payload

	class FakeClient:
		def __init__(self, **kwargs):
			pass

		def __enter__(self):
			return self

		def __exit__(self, *args):
			return False

		def post(self, url, headers=None, json=None):
			cookie = (headers or {}).get('Cookie', '')
			if 'stale-state' in cookie:
				return FakeResponse(401, {'success': False, 'message': 'Unauthorized'})
			return FakeResponse(
				200,
				{'success': True, 'data': {'access_token': 'jwt-fresh'}},
				[('set-cookie', 'new_api_refresh=rotated-2; Path=/; HttpOnly')],
			)

	monkeypatch.setattr(checkin.httpx, 'Client', FakeClient)

	token = checkin._refresh_access_token('newsite:续期号', _provider_config(), 'config-token')

	assert token == 'jwt-fresh'
	state = json.loads(state_file.read_text(encoding='utf-8'))
	assert state['newsite:续期号']['refresh_token'] == 'rotated-2'

async def test_keepalive_refreshes_only_refresh_accounts(monkeypatch):
	refreshed = []

	def fake_refresh(account_key, provider_config, refresh_token):
		refreshed.append(account_key)
		return 'jwt-value'

	monkeypatch.setattr(checkin, '_refresh_access_token', fake_refresh)
	monkeypatch.setenv(
		'ANYROUTER_ACCOUNTS',
		json.dumps(
			[
				{'name': '令牌号', 'provider': 'newsite', 'type': 'token', 'token': 'x', 'api_user': '1'},
				{'name': '续期号', 'provider': 'newsite', 'type': 'refresh', 'refresh_token': 'y', 'api_user': '2'},
			]
		),
	)
	monkeypatch.setenv('PROVIDERS', json.dumps({'newsite': {'domain': 'https://newsite.example.com'}}))

	code = await checkin.keepalive_refresh()

	assert code == 0
	assert refreshed == ['newsite:续期号']


async def test_keepalive_returns_error_when_refresh_fails(monkeypatch):
	monkeypatch.setattr(checkin, '_refresh_access_token', lambda *args, **kwargs: None)
	monkeypatch.setenv(
		'ANYROUTER_ACCOUNTS',
		json.dumps(
			[{'name': '续期号', 'provider': 'newsite', 'type': 'refresh', 'refresh_token': 'y', 'api_user': '2'}]
		),
	)
	monkeypatch.setenv('PROVIDERS', json.dumps({'newsite': {'domain': 'https://newsite.example.com'}}))

	assert await checkin.keepalive_refresh() == 1


def test_acquire_run_lock_is_noop_without_lock_file(monkeypatch):
	monkeypatch.delenv('CHECKIN_LOCK_FILE', raising=False)
	assert checkin.acquire_run_lock() is None
