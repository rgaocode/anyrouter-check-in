import asyncio
import sys
from pathlib import Path

project_root = Path(__file__).parent.parent
sys.path.insert(0, str(project_root))

from checkin import format_account_summary, format_site_report, group_accounts_by_provider
from utils import logger
from utils.config import AccountConfig


def _info(quota: float, used: float) -> dict:
	return {'success': True, 'quota': quota, 'used_quota': used, 'display': ''}


def test_group_accounts_by_provider_keeps_same_site_together():
	accounts = [
		AccountConfig(name='a', provider='pinche'),
		AccountConfig(name='b', provider='air-outer'),
		AccountConfig(name='c', provider='pinche'),
	]

	groups = group_accounts_by_provider(accounts)

	assert [site for site, _ in groups] == ['pinche', 'air-outer']
	assert [index for index, _ in groups[0][1]] == [0, 2]
	assert [index for index, _ in groups[1][1]] == [1]


def test_group_accounts_by_provider_handles_empty_and_default_provider():
	assert group_accounts_by_provider([]) == []

	groups = group_accounts_by_provider([AccountConfig(name='a', provider='')])
	assert [site for site, _ in groups] == ['anyrouter']


def test_format_account_summary_success_with_reward():
	line = format_account_summary('pinche', '哈哈哈', True, _info(1.0, 4.0), _info(1.5, 4.0))

	assert line == (
		'站点：pinche 账号：哈哈哈 签到前额度：$1.00 签到后额度：$1.50 '
		'累计消耗额度：$4.00 本次签到额度：+$0.50'
	)


def test_format_account_summary_already_checked_in():
	line = format_account_summary('pinche', '养花花', True, _info(1.5, 4.0), _info(1.5, 4.0))

	assert line.endswith('本次签到额度：+$0.00（今日已签到）')


def test_format_account_summary_reports_usage_inside_round():
	line = format_account_summary('pinche', '养花花', True, _info(1.0, 4.0), _info(1.5, 4.2))

	assert '累计消耗额度：$4.20（本轮 +$0.20）' in line
	# 期间消耗也算进签到收益：余额 +0.5、消耗 +0.2 → 本次签到 +0.7
	assert '本次签到额度：+$0.70' in line


def test_format_account_summary_failure_without_quota():
	line = format_account_summary('pinche', '大爆炸', False, None, {'success': False, 'error': 'HTTP 401'})

	assert line.startswith('站点：pinche 账号：大爆炸 结果：失败')
	assert 'HTTP 401' in line
	assert '签到后额度' not in line


def test_format_account_summary_failure_without_reason():
	line = format_account_summary('pinche', '大爆炸', False, None, None)

	assert line.endswith('结果：失败（未取到账号额度，请检查令牌/网络）')


def test_format_account_summary_failure_with_quota():
	line = format_account_summary('pinche', '大爆炸', False, _info(0.0, 0.0), _info(0.0, 0.0))

	assert '结果：失败' in line
	assert '本次签到额度：+$0.00' in line
	assert '今日已签到' not in line


def test_format_account_summary_mentions_auth_method_without_quota():
	line = format_account_summary('pinche', '哈哈哈', False, None, None, 'refresh')

	assert line.endswith('结果：失败（未取到账号额度，认证方式 refresh，请检查凭据/网络）')

def test_format_account_summary_can_omit_site():
	line = format_account_summary('pinche', '养花花', True, _info(1.0, 4.0), _info(1.5, 4.0), include_site=False)

	assert line.startswith('账号：养花花 签到前额度：$1.00')


def test_format_site_report_groups_account_lines():
	report = format_site_report('pinche', 1, 3, ['账号：养花花 本次签到额度：+$0.00', '账号：哈哈哈 结果：失败'])

	assert report == (
		'站点：pinche 本批 1/3 成功\n'
		'  账号：养花花 本次签到额度：+$0.00\n'
		'  账号：哈哈哈 结果：失败'
	)


def test_site_scope_prefixes_and_restores(capsys):
	logger.info('before')
	with logger.site_scope('pinche'):
		logger.info('inside')
		with logger.site_scope('air-outer'):
			logger.info('nested')
		logger.info('back')
	logger.info('after')

	out = capsys.readouterr().out
	assert '[INFO] before' in out
	assert '[INFO] [pinche] inside' in out
	assert '[INFO] [air-outer] nested' in out
	assert '[INFO] [pinche] back' in out
	assert '[INFO] after' in out
	assert logger.current_site() == ''

def test_site_scope_propagates_into_thread(capsys):
	async def run():
		with logger.site_scope('pinche'):
			await asyncio.to_thread(logger.info, 'in thread')

	asyncio.run(run())

	assert '[INFO] [pinche] in thread' in capsys.readouterr().out
