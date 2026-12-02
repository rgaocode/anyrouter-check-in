"""cookie 状态持久化测试。"""

from utils.cookie_store import (
	build_account_key,
	compute_seed_hash,
	get_state_path,
	load_state,
	resolve_cookies,
	save_state,
	update_cookies,
)


def test_build_account_key_includes_provider():
	assert build_account_key('newsite', '小号') == 'newsite:小号'


def test_state_path_env_override(tmp_path, monkeypatch):
	monkeypatch.setenv('CHECKIN_COOKIE_STATE_FILE', str(tmp_path / 'custom.json'))
	assert get_state_path() == tmp_path / 'custom.json'


def test_load_state_missing_file_returns_empty(tmp_path):
	assert load_state(tmp_path / 'missing.json') == {}


def test_load_state_invalid_json_returns_empty(tmp_path):
	path = tmp_path / 'broken.json'
	path.write_text('{not json', encoding='utf-8')
	assert load_state(path) == {}


def test_save_and_load_roundtrip(tmp_path):
	path = tmp_path / 'state.json'
	state = {'newsite:小号': {'seed': 'abc', 'cookies': {'session': '1'}}}
	assert save_state(state, path) is True
	assert load_state(path) == state


def test_resolve_cookies_returns_seed_on_first_run():
	seed = {'session': 'seed'}
	cookies, source = resolve_cookies('k', seed, {})
	assert cookies == seed
	assert source == 'seed'


def test_resolve_cookies_uses_cache_when_seed_unchanged():
	seed = {'session': 'seed'}
	state = {'k': {'seed': compute_seed_hash(seed), 'cookies': {'session': 'refreshed'}}}
	cookies, source = resolve_cookies('k', seed, state)
	assert cookies == {'session': 'refreshed'}
	assert source == 'cache'


def test_resolve_cookies_ignores_cache_when_secret_updated():
	seed = {'session': 'new-secret'}
	state = {'k': {'seed': 'outdated', 'cookies': {'session': 'old'}}}
	cookies, source = resolve_cookies('k', seed, state)
	assert cookies == seed
	assert source == 'seed-changed'


def test_update_cookies_records_seed_and_reports_change():
	state: dict = {}
	seed = {'session': 'seed'}
	changed = update_cookies('k', seed, {'session': 'seed', 'acw_tc': 'waf'}, state)
	assert changed is True
	assert state['k']['seed'] == compute_seed_hash(seed)
	assert state['k']['cookies'] == {'session': 'seed', 'acw_tc': 'waf'}
	assert 'updated_at' in state['k']


def test_update_cookies_skips_unchanged_state():
	state: dict = {}
	seed = {'session': 'seed'}
	latest = {'session': 'seed'}
	assert update_cookies('k', seed, latest, state) is True
	assert update_cookies('k', seed, latest, state) is False


def test_update_cookies_returns_false_for_empty_latest():
	state: dict = {}
	assert update_cookies('k', {'session': 'seed'}, {}, state) is False
	assert state == {}
