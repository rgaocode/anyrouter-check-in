"""refresh token 轮换链的健壮性测试：失败分级、代次记录、告警去重与降频探测。"""

import json
import os
import sys
from pathlib import Path

import httpx

project_root = Path(__file__).parent.parent
sys.path.insert(0, str(project_root))

import checkin
from utils.config import ProviderConfig

_ENV_KEYS = ('ANYROUTER_ACCOUNTS', 'PROVIDERS', 'CHECKIN_REFRESH_STATE_FILE', 'CHECKIN_INVALID_RETRY_HOURS')
_ENV_SNAPSHOT = {key: os.environ.get(key) for key in _ENV_KEYS}
for _key, _value in _ENV_SNAPSHOT.items():
	if _value is None:
		os.environ.pop(_key, None)
	else:
		os.environ[_key] = _value


def _provider():
	return ProviderConfig(name='newsite', domain='https://newsite.example.com')


class _FakeResponse:
	def __init__(self, status, payload=None, headers=None):
		self.status_code = status
		self._payload = payload or {}
		self.headers = httpx.Headers(headers or [])

	def json(self):
		return self._payload


def _client_factory(handler):
	class FakeClient:
		def __init__(self, **kwargs):
			pass

		def __enter__(self):
			return self

		def __exit__(self, *args):
			return False

		def post(self, url, headers=None, json=None):
			return handler(headers or {})

	return FakeClient


def _ok(rotated=None, expires_at=None):
	def handler(headers):
		payload = {'success': True, 'data': {'access_token': 'jwt'}}
		if expires_at:
			payload['data']['access_expires_at'] = expires_at
		resp_headers = []
		if rotated:
			resp_headers.append(('set-cookie', f'new_api_refresh={rotated}; Path=/; HttpOnly'))
		return _FakeResponse(200, payload, resp_headers)

	return handler


def _unauthorized(headers):
	return _FakeResponse(401, {'success': False, 'message': 'Unauthorized'})


def _timeout(headers):
	raise httpx.ConnectTimeout('timed out')


def _state_file(tmp_path, monkeypatch, content=None):
	path = tmp_path / 'refresh.json'
	if content is not None:
		path.write_text(json.dumps(content), encoding='utf-8')
	monkeypatch.setenv('CHECKIN_REFRESH_STATE_FILE', str(path))
	monkeypatch.delenv('CHECKIN_INVALID_RETRY_HOURS', raising=False)
	return path


def _read(path):
	return json.loads(path.read_text(encoding='utf-8'))


def test_success_records_generation_timestamp_and_clears_flags(tmp_path, monkeypatch):
	state_file = _state_file(tmp_path, monkeypatch)
	monkeypatch.setattr(checkin.httpx, 'Client', _client_factory(_ok(rotated='rotated-1', expires_at=1796201031)))

	assert checkin._refresh_access_token('newsite:拼车站', _provider(), 'old') == 'jwt'

	entry = _read(state_file)['newsite:拼车站']
	assert entry['refresh_token'] == 'rotated-1'
	assert entry['generation'] == 1
	assert isinstance(entry['last_success_at'], (int, float))
	assert entry['last_access_expires_at'] == 1796201031
	assert 'invalid_reported' not in entry
	assert 'unconfirmed_since' not in entry


def test_generation_increments_only_when_rotated(tmp_path, monkeypatch):
	state_file = _state_file(tmp_path, monkeypatch)
	monkeypatch.setattr(checkin.httpx, 'Client', _client_factory(_ok(rotated='rot-1')))
	checkin._refresh_access_token('newsite:a', _provider(), 'old')

	# 第二次刷新站点没有下发新 cookie，代次不应增加
	monkeypatch.setattr(checkin.httpx, 'Client', _client_factory(_ok(rotated=None)))
	checkin._refresh_access_token('newsite:a', _provider(), 'old')

	assert _read(state_file)['newsite:a']['generation'] == 1


def test_timeout_is_unconfirmed_and_keeps_current_token(tmp_path, monkeypatch):
	"""网络超时时服务端可能已轮换：不能丢弃现值，要标记为待确认。"""
	state_file = _state_file(tmp_path, monkeypatch, {'newsite:a': {'refresh_token': 'gen-1', 'generation': 1}})
	monkeypatch.setattr(checkin.httpx, 'Client', _client_factory(_timeout))

	assert checkin._refresh_access_token('newsite:a', _provider(), 'config-old') is None

	entry = _read(state_file)['newsite:a']
	assert entry['refresh_token'] == 'gen-1', '超时不应清空或替换现值'
	assert entry['generation'] == 1
	assert 'unconfirmed_since' in entry
	assert 'timed out' in entry['unconfirmed_reason']
	assert 'invalid_reported' not in entry


def test_unconfirmed_flag_is_not_rewritten_on_repeat_timeout(tmp_path, monkeypatch):
	"""同一代同一来源连续超时只记一次，避免每轮刷新 state 文件与刷屏。"""
	state_file = _state_file(tmp_path, monkeypatch)
	monkeypatch.setattr(checkin.httpx, 'Client', _client_factory(_timeout))
	checkin._refresh_access_token('newsite:a', _provider(), 'tok')

	first = _read(state_file)['newsite:a']['unconfirmed_since']
	checkin._refresh_access_token('newsite:a', _provider(), 'tok')

	assert _read(state_file)['newsite:a']['unconfirmed_since'] == first


def test_both_sources_unauthorized_marks_invalid(tmp_path, monkeypatch):
	state_file = _state_file(tmp_path, monkeypatch, {'newsite:a': {'refresh_token': 'gen-3', 'generation': 3}})
	monkeypatch.setattr(checkin.httpx, 'Client', _client_factory(_unauthorized))

	assert checkin._refresh_access_token('newsite:a', _provider(), 'config-old') is None

	entry = _read(state_file)['newsite:a']
	assert entry['invalid_reported'] is True
	assert entry['invalid_generation'] == 3
	assert isinstance(entry['invalid_at'], (int, float))
	# 失效不覆盖令牌本身，用户更新配置后仍可对比排查
	assert entry['refresh_token'] == 'gen-3'


def test_invalid_is_not_reported_twice_for_same_generation(tmp_path, monkeypatch):
	state_file = _state_file(tmp_path, monkeypatch)
	monkeypatch.setattr(checkin.httpx, 'Client', _client_factory(_unauthorized))

	checkin._refresh_access_token('newsite:a', _provider(), 'tok')
	first_at = _read(state_file)['newsite:a']['invalid_at']

	checkin._refresh_access_token('newsite:a', _provider(), 'tok')
	assert _read(state_file)['newsite:a']['invalid_at'] == first_at


def test_state_accepts_legacy_string_entry(tmp_path, monkeypatch):
	"""旧版 state 文件里条目可能是裸字符串，需要兼容读取。"""
	state_file = _state_file(tmp_path, monkeypatch, {'newsite:a': 'legacy-token'})
	seen = []

	def handler(headers):
		seen.append(headers.get('Cookie', ''))
		return _FakeResponse(200, {'success': True, 'data': {'access_token': 'jwt'}}, [('set-cookie', 'new_api_refresh=r2; Path=/')])

	monkeypatch.setattr(checkin.httpx, 'Client', _client_factory(handler))

	assert checkin._refresh_access_token('newsite:a', _provider(), 'config-token') == 'jwt'
	assert 'legacy-token' in seen[0]
	assert _read(state_file)['newsite:a']['refresh_token'] == 'r2'


def test_save_refresh_state_is_atomic(tmp_path, monkeypatch):
	state_file = _state_file(tmp_path, monkeypatch)

	assert checkin._save_refresh_state({'a': {'refresh_token': 'x'}}) is True
	assert _read(state_file) == {'a': {'refresh_token': 'x'}}
	assert not (tmp_path / 'refresh.json.tmp').exists()


def test_should_probe_invalid_throttles_known_dead_account(tmp_path, monkeypatch):
	now = 1_800_000_000.0
	state_file = _state_file(
		tmp_path,
		monkeypatch,
		{'newsite:a': {'refresh_token': 'g', 'generation': 5, 'invalid_reported': True, 'invalid_generation': 5, 'invalid_at': now}},
	)
	monkeypatch.setattr(checkin, '_now', lambda: now + 60)

	assert checkin._should_probe_invalid('newsite:a') is True
	# 降频期间不改写 state
	assert _read(state_file)['newsite:a']['invalid_reported'] is True


def test_should_probe_invalid_allows_retry_after_interval(tmp_path, monkeypatch):
	now = 1_800_000_000.0
	state_file = _state_file(
		tmp_path,
		monkeypatch,
		{'newsite:a': {'refresh_token': 'g', 'generation': 5, 'invalid_reported': True, 'invalid_generation': 5, 'invalid_at': now}},
	)
	monkeypatch.setattr(checkin, '_now', lambda: now + 3601)
	monkeypatch.setenv('CHECKIN_INVALID_RETRY_HOURS', '1')

	assert checkin._should_probe_invalid('newsite:a') is False
	# 到点后清掉标记，让本轮真正探测一次
	assert 'invalid_reported' not in _read(state_file)['newsite:a']


def test_should_probe_invalid_respects_zero_interval(tmp_path, monkeypatch):
	now = 1_800_000_000.0
	_state_file(
		tmp_path,
		monkeypatch,
		{'newsite:a': {'generation': 1, 'invalid_reported': True, 'invalid_generation': 1, 'invalid_at': now}},
	)
	monkeypatch.setattr(checkin, '_now', lambda: now)
	monkeypatch.setenv('CHECKIN_INVALID_RETRY_HOURS', '0')

	assert checkin._should_probe_invalid('newsite:a') is False


def test_should_probe_invalid_ignores_healthy_account(tmp_path, monkeypatch):
	_state_file(tmp_path, monkeypatch, {'newsite:a': {'refresh_token': 'g', 'generation': 1}})

	assert checkin._should_probe_invalid('newsite:a') is False


async def test_keepalive_skips_known_dead_account(tmp_path, monkeypatch):
	now = 1_800_000_000.0
	_state_file(
		tmp_path,
		monkeypatch,
		{'newsite:dead': {'generation': 2, 'invalid_reported': True, 'invalid_generation': 2, 'invalid_at': now}},
	)
	monkeypatch.setattr(checkin, '_now', lambda: now + 60)
	monkeypatch.setenv(
		'ANYROUTER_ACCOUNTS',
		json.dumps([{'name': 'dead', 'provider': 'newsite', 'type': 'refresh', 'refresh_token': 'y', 'api_user': '2'}]),
	)
	monkeypatch.setenv('PROVIDERS', json.dumps({'newsite': {'domain': 'https://newsite.example.com'}}))

	called = []
	monkeypatch.setattr(checkin, '_refresh_access_token', lambda *a, **k: called.append(a) or 'jwt')

	# 降频跳过：不发起请求，但返回非 0 表明仍需人工处理
	assert await checkin.keepalive_refresh() == 1
	assert called == []


def test_timeout_then_401_clears_unconfirmed_marker(tmp_path, monkeypatch):
	"""超时标记「未确认」后，下一轮确认 401 应清掉该标记，避免每轮重复提示。"""
	state_file = _state_file(tmp_path, monkeypatch)
	monkeypatch.setattr(checkin.httpx, 'Client', _client_factory(_timeout))
	checkin._refresh_access_token('newsite:a', _provider(), 'tok')
	assert 'unconfirmed_since' in _read(state_file)['newsite:a']

	monkeypatch.setattr(checkin.httpx, 'Client', _client_factory(_unauthorized))
	checkin._refresh_access_token('newsite:a', _provider(), 'tok')

	entry = _read(state_file)['newsite:a']
	assert 'unconfirmed_since' not in entry
	assert 'unconfirmed_reason' not in entry
	assert entry['invalid_reported'] is True


def test_known_invalid_without_generation_field_is_still_throttled(tmp_path, monkeypatch):
	"""旧 state 没有 generation 字段时，仍应识别为「同一代已失效」并降频。"""
	now = 1_800_000_000.0
	_state_file(
		tmp_path,
		monkeypatch,
		{'newsite:a': {'refresh_token': 'g', 'invalid_reported': True, 'invalid_generation': 0, 'invalid_at': now}},
	)
	monkeypatch.setattr(checkin, '_now', lambda: now + 60)

	assert checkin._should_probe_invalid('newsite:a') is True


def test_rotation_keeps_previous_generation_as_fallback(tmp_path, monkeypatch):
	"""轮换时保留上一代值：站点实测旧值不会立即作废，可作兜底来源。"""
	state_file = _state_file(tmp_path, monkeypatch, {'newsite:a': {'refresh_token': 'gen1', 'generation': 1}})
	monkeypatch.setattr(checkin.httpx, 'Client', _client_factory(_ok(rotated='gen2')))

	checkin._refresh_access_token('newsite:a', _provider(), 'config-old')

	entry = _read(state_file)['newsite:a']
	assert entry['refresh_token'] == 'gen2'
	assert entry['previous_refresh_token'] == 'gen1'
	assert entry['generation'] == 2


def test_falls_back_to_previous_generation_when_current_rejected(tmp_path, monkeypatch):
	"""当前值被判 401 时，应自动退到上一代值，而不是直接判定整条链失效。"""
	state_file = _state_file(
		tmp_path,
		monkeypatch,
		{'newsite:a': {'refresh_token': 'dead', 'previous_refresh_token': 'alive', 'generation': 3}},
	)

	def handler(headers):
		cookie = headers.get('Cookie', '')
		if 'dead' in cookie:
			return _unauthorized(headers)
		return _FakeResponse(
			200,
			{'success': True, 'data': {'access_token': 'jwt'}},
			[('set-cookie', 'new_api_refresh=gen4; Path=/')],
		)

	monkeypatch.setattr(checkin.httpx, 'Client', _client_factory(handler))

	assert checkin._refresh_access_token('newsite:a', _provider(), 'config-old') == 'jwt'

	entry = _read(state_file)['newsite:a']
	assert entry['refresh_token'] == 'gen4'
	assert entry['generation'] == 4
	assert 'invalid_reported' not in entry


def test_all_generations_rejected_marks_invalid(tmp_path, monkeypatch):
	"""当前值、上一代、配置全部 401 时，才判定失效。"""
	state_file = _state_file(
		tmp_path,
		monkeypatch,
		{'newsite:a': {'refresh_token': 'dead1', 'previous_refresh_token': 'dead2', 'generation': 2}},
	)
	monkeypatch.setattr(checkin.httpx, 'Client', _client_factory(_unauthorized))

	assert checkin._refresh_access_token('newsite:a', _provider(), 'dead3') is None

	entry = _read(state_file)['newsite:a']
	assert entry['invalid_reported'] is True


def test_ordered_candidates_dedupes_and_orders(tmp_path, monkeypatch):
	"""候选顺序：当前值 → 上一代 → 配置；重复值只保留一份。"""
	_state_file(tmp_path, monkeypatch)

	ordered = checkin._ordered_candidates(
		{'refresh_token': 'cur', 'previous_refresh_token': 'prev'},
		'cfg',
	)
	assert [value for value, _ in ordered] == ['cur', 'prev', 'cfg']

	# 配置值与当前值相同时不应重复
	ordered_same = checkin._ordered_candidates({'refresh_token': 'cur'}, 'cur')
	assert [value for value, _ in ordered_same] == ['cur']


def test_refresh_request_sends_origin_and_referer(tmp_path, monkeypatch):
	"""站点会校验请求来源：缺 Origin/Referer 会返回 403 AUTH_ORIGIN_FORBIDDEN。"""
	_state_file(tmp_path, monkeypatch)
	seen = {}

	def handler(headers):
		seen.update(headers)
		return _FakeResponse(
			200,
			{'success': True, 'data': {'access_token': 'jwt'}},
			[('set-cookie', 'new_api_refresh=r1; Path=/')],
		)

	monkeypatch.setattr(checkin.httpx, 'Client', _client_factory(handler))
	checkin._refresh_access_token('newsite:a', _provider(), 'tok')

	assert seen.get('Origin') == 'https://newsite.example.com'
	assert seen.get('Referer') == 'https://newsite.example.com/console'


def _origin_forbidden(headers):
	return _FakeResponse(
		403,
		{'message': '请求来源校验失败，请从本站页面重试', 'success': False, 'code': 'AUTH_ORIGIN_FORBIDDEN'},
	)


def test_classify_refresh_error():
	assert checkin._classify_refresh_error(403, 'AUTH_ORIGIN_FORBIDDEN') == 'origin'
	assert checkin._classify_refresh_error(403, '') == 'invalid'
	assert checkin._classify_refresh_error(401, 'AUTH_UNAUTHORIZED') == 'invalid'
	assert checkin._classify_refresh_error(0, '') == 'transient'
	assert checkin._classify_refresh_error(522, '') == 'transient'
	assert checkin._classify_refresh_error(500, '') == 'transient'


def test_extract_error_reads_code_and_message():
	resp = _FakeResponse(403, {'code': 'AUTH_ORIGIN_FORBIDDEN', 'message': '来源校验失败'})
	code, message = checkin._extract_error(resp)
	assert code == 'AUTH_ORIGIN_FORBIDDEN'
	assert '来源校验失败' in message


def test_extract_error_falls_back_when_not_json():
	class NotJson:
		status_code = 522

		def json(self):
			raise ValueError('not json')

	code, message = checkin._extract_error(NotJson())
	assert code == ''
	assert message == 'HTTP 522'


def test_origin_forbidden_is_reported_as_origin_not_invalid(tmp_path, monkeypatch):
	"""来源校验失败与令牌无关：不能标记令牌失效，否则会误导用户去换 token。"""
	state_file = _state_file(tmp_path, monkeypatch, {'newsite:a': {'refresh_token': 'g1', 'generation': 2}})
	monkeypatch.setattr(checkin.httpx, 'Client', _client_factory(_origin_forbidden))

	assert checkin._refresh_access_token('newsite:a', _provider(), 'cfg') is None

	entry = _read(state_file)['newsite:a']
	assert entry.get('origin_blocked_message'), '应记录来源被拒'
	assert 'invalid_reported' not in entry, '不应标记令牌失效'
	assert 'unconfirmed_since' not in entry, '也不是未确认（重试无用）'
	assert entry['refresh_token'] == 'g1', '令牌应保持原样'


def test_origin_blocked_is_not_repeated(tmp_path, monkeypatch):
	"""同一提示只记一次，避免每 15 分钟刷一遍。"""
	state_file = _state_file(tmp_path, monkeypatch)
	monkeypatch.setattr(checkin.httpx, 'Client', _client_factory(_origin_forbidden))

	checkin._refresh_access_token('newsite:a', _provider(), 'cfg')
	first = _read(state_file)['newsite:a']['origin_blocked_at']
	checkin._refresh_access_token('newsite:a', _provider(), 'cfg')

	assert _read(state_file)['newsite:a']['origin_blocked_at'] == first


def test_success_clears_origin_blocked_flag(tmp_path, monkeypatch):
	state_file = _state_file(
		tmp_path,
		monkeypatch,
		{'newsite:a': {'refresh_token': 'g1', 'generation': 1, 'origin_blocked_message': 'old', 'origin_blocked_at': 1.0}},
	)
	monkeypatch.setattr(checkin.httpx, 'Client', _client_factory(_ok(rotated='g2')))

	checkin._refresh_access_token('newsite:a', _provider(), 'cfg')

	entry = _read(state_file)['newsite:a']
	assert 'origin_blocked_message' not in entry
	assert entry['refresh_token'] == 'g2'


def test_plain_403_without_code_is_still_invalid(tmp_path, monkeypatch):
	"""没有业务错误码的 403 仍按令牌无效处理，避免漏判。"""
	state_file = _state_file(tmp_path, monkeypatch)

	def handler(headers):
		return _FakeResponse(403, {'success': False, 'message': 'Forbidden'})

	monkeypatch.setattr(checkin.httpx, 'Client', _client_factory(handler))
	assert checkin._refresh_access_token('newsite:a', _provider(), 'cfg') is None

	entry = _read(state_file)['newsite:a']
	assert entry.get('invalid_reported') is True
	assert 'origin_blocked_message' not in entry
