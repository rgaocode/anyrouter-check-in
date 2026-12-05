import re
import sys
from pathlib import Path

import pytest

project_root = Path(__file__).parent.parent
sys.path.insert(0, str(project_root))

from utils import logger

TIMESTAMP_RE = re.compile(r'^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2} \[')


@pytest.fixture(autouse=True)
def _reset_env(monkeypatch):
	monkeypatch.delenv('LOG_LEVEL', raising=False)
	monkeypatch.delenv('DEBUG_MODE', raising=False)


def test_default_level_keeps_info(capsys):
	logger.info('hello')

	out = capsys.readouterr().out
	assert TIMESTAMP_RE.match(out), out
	assert out.rstrip().endswith('[INFO] hello')


def test_out_of_order_timestamp_format(capsys):
	"""时间戳与 docker-entrypoint.sh 的 `date '+%Y-%m-%d %T'` 保持一致。"""
	logger.warn('disk almost full')
	line = capsys.readouterr().out.splitlines()[0]

	stamp = line[:19]
	assert re.fullmatch(r'\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}', stamp)
	assert '[WARN] disk almost full' in line


def test_level_filters_debug_by_default(capsys):
	logger.debug('内部细节')
	assert capsys.readouterr().out == ''


def test_log_level_debug_enables_debug_logs(capsys, monkeypatch):
	monkeypatch.setenv('LOG_LEVEL', 'debug')
	logger.debug('内部细节')

	out = capsys.readouterr().out
	assert '[DEBUG] 内部细节' in out


def test_log_level_warn_suppresses_info_but_keeps_errors(capsys, monkeypatch):
	monkeypatch.setenv('LOG_LEVEL', 'warn')
	logger.info('续期成功')
	logger.success('登录成功')
	logger.error('续期失败')

	out = capsys.readouterr().out
	assert '续期成功' not in out
	assert '登录成功' not in out
	assert '[FAILED] 续期失败' in out


def test_multiline_message_prefixes_first_line_only(capsys):
	logger.info('通知内容\n第二行\n第三行')

	lines = capsys.readouterr().out.splitlines()
	assert TIMESTAMP_RE.match(lines[0])
	assert lines[0].endswith('[INFO] 通知内容')
	assert lines[1:] == ['第二行', '第三行']


def test_custom_tag_is_preserved(capsys):
	logger.info('账号 A 已续期', tag='KEEPALIVE')

	assert '[KEEPALIVE] 账号 A 已续期' in capsys.readouterr().out


def test_debug_mode_enables_debug_level(monkeypatch):
	monkeypatch.setenv('DEBUG_MODE', 'true')
	assert logger.current_level() == 'debug'


def test_unknown_log_level_falls_back_to_info(monkeypatch):
	monkeypatch.setenv('LOG_LEVEL', 'verbose')
	assert logger.current_level() == 'info'


def test_blank_message_is_skipped(capsys):
	"""空消息不再产生只有 `[INFO]` 的日志行。"""
	logger.info('')
	logger.info('   ')

	assert capsys.readouterr().out == ''


def test_blank_second_line_keeps_timestamp_on_first(capsys):
	"""首行是空行时，时间戳仍落在首行而不是被挤到下一行。"""
	logger.info('\n[PROCESSING] Starting to process 拼车站')

	lines = capsys.readouterr().out.splitlines()
	assert lines[0].endswith('[INFO] [PROCESSING] Starting to process 拼车站')
