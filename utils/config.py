#!/usr/bin/env python3
"""
配置管理模块
"""

import json
import os
from dataclasses import dataclass
from typing import Dict, List, Literal


@dataclass
class ProviderConfig:
	"""Provider 配置"""

	name: str
	domain: str
	login_path: str = '/login'
	sign_in_path: str | None = '/api/user/sign_in'
	user_info_path: str = '/api/user/self'
	api_user_key: str = 'new-api-user'
	refresh_path: str = '/api/user/auth/refresh'
	refresh_cookie_name: str = 'new_api_refresh'
	bypass_method: Literal['waf_cookies'] | None = None
	waf_cookie_names: List[str] | None = None
	use_proxy: bool = False
	persist_profile: bool = False

	def __post_init__(self):
		required_waf_cookies = set()
		if self.waf_cookie_names and isinstance(self.waf_cookie_names, List):
			for item in self.waf_cookie_names:
				name = '' if not item or not isinstance(item, str) else item.strip()
				if not name:
					print(f'[WARNING] Found invalid WAF cookie name: {item}')
					continue

				required_waf_cookies.add(name)

		if not required_waf_cookies:
			self.bypass_method = None

		self.waf_cookie_names = list(required_waf_cookies)

	@classmethod
	def from_dict(cls, name: str, data: dict, *, defaults: 'ProviderConfig | None' = None) -> 'ProviderConfig':
		"""从字典创建 ProviderConfig

		配置格式:
		- 基础: {"domain": "https://example.com"}
		- 完整: {"domain": "https://example.com", "login_path": "/login", "use_proxy": true, ...}
		"""
		default_use_proxy = defaults.use_proxy if defaults else False
		default_persist_profile = defaults.persist_profile if defaults else False
		return cls(
			name=name,
			domain=data['domain'],
			login_path=data.get('login_path', defaults.login_path if defaults else '/login'),
			sign_in_path=data.get('sign_in_path', defaults.sign_in_path if defaults else '/api/user/sign_in'),
			user_info_path=data.get('user_info_path', defaults.user_info_path if defaults else '/api/user/self'),
			api_user_key=data.get('api_user_key', defaults.api_user_key if defaults else 'new-api-user'),
			refresh_path=data.get('refresh_path', defaults.refresh_path if defaults else '/api/user/auth/refresh'),
			refresh_cookie_name=data.get(
				'refresh_cookie_name', defaults.refresh_cookie_name if defaults else 'new_api_refresh'
			),
			bypass_method=data.get('bypass_method', defaults.bypass_method if defaults else None),
			waf_cookie_names=data.get('waf_cookie_names', defaults.waf_cookie_names if defaults else None),
			use_proxy=data.get('use_proxy', default_use_proxy),
			persist_profile=data.get('persist_profile', default_persist_profile),
		)

	def needs_waf_cookies(self) -> bool:
		"""判断是否需要获取 WAF cookies"""
		return self.bypass_method == 'waf_cookies'

	def needs_manual_check_in(self) -> bool:
		"""判断是否需要手动调用签到接口"""
		return self.sign_in_path is not None


@dataclass
class AppConfig:
	"""应用配置"""

	providers: Dict[str, ProviderConfig]

	@classmethod
	def load_from_env(cls) -> 'AppConfig':
		"""从环境变量加载配置"""
		providers = {
			'anyrouter': ProviderConfig(
				name='anyrouter',
				domain='https://anyrouter.top',
				login_path='/login',
				sign_in_path='/api/user/sign_in',
				user_info_path='/api/user/self',
				api_user_key='new-api-user',
				bypass_method='waf_cookies',
				waf_cookie_names=['acw_tc', 'cdn_sec_tc', 'acw_sc__v2'],
				use_proxy=False,
				persist_profile=False,
			),
			'agentrouter': ProviderConfig(
				name='agentrouter',
				domain='https://agentrouter.org',
				login_path='/login',
				sign_in_path=None,  # 无需签到接口，查询用户信息时自动完成签到
				user_info_path='/api/user/self',
				api_user_key='new-api-user',
				bypass_method='waf_cookies',
				waf_cookie_names=['acw_tc'],
				use_proxy=True,
				persist_profile=False,
			),
		}

		# 尝试从环境变量加载自定义 providers
		providers_str = os.getenv('PROVIDERS')
		if providers_str:
			try:
				providers_data = json.loads(providers_str)

				if not isinstance(providers_data, dict):
					print('[WARNING] PROVIDERS must be a JSON object, ignoring custom providers')
					return cls(providers=providers)

				# 解析自定义 providers,会覆盖默认配置
				for name, provider_data in providers_data.items():
					try:
						providers[name] = ProviderConfig.from_dict(
							name,
							provider_data,
							defaults=providers.get(name),
						)
					except Exception as e:
						print(f'[WARNING] Failed to parse provider "{name}": {e}, skipping')
						continue

				print(f'[INFO] Loaded {len(providers_data)} custom provider(s) from PROVIDERS environment variable')
			except json.JSONDecodeError as e:
				print(
					f'[WARNING] Failed to parse PROVIDERS environment variable: {e}, using default configuration only'
				)
			except Exception as e:
				print(f'[WARNING] Error loading PROVIDERS: {e}, using default configuration only')

		return cls(providers=providers)

	def get_provider(self, name: str) -> ProviderConfig | None:
		"""获取指定 provider 配置"""
		return self.providers.get(name)


AUTH_ALIASES: Dict[str, str] = {
	'password': 'password',  # nosec B105 - 认证方式名称，不是凭据
	'email': 'password',
	'credentials': 'password',
	'cookie': 'cookie',
	'cookies': 'cookie',
	'session': 'cookie',
	'token': 'token',
	'access_token': 'token',
	'access-token': 'token',
	'api_token': 'token',
	'refresh': 'refresh',
	'refresh_token': 'refresh',
	'github': 'github',
	'github_oauth': 'github',
}


@dataclass
class AccountConfig:
	"""账号配置"""

	cookies: dict | str | None = None
	api_user: str | None = None
	token: str | None = None
	refresh_token: str | None = None
	provider: str = 'anyrouter'
	name: str | None = None
	email: str | None = None
	password: str | None = None
	login_method: str | None = None  # 'email' | 'github' | None(auto)
	auth: str | None = None  # 'password' | 'cookie' | 'token' | 'refresh' | 'github'（也可用 type），留空则自动推断
	github_cookies: dict | str | None = None

	@classmethod
	def from_dict(cls, data: dict, index: int) -> 'AccountConfig':
		"""从字典创建 AccountConfig"""
		provider = data.get('provider', 'anyrouter')
		name = data.get('name', f'Account {index + 1}')

		return cls(
			cookies=data.get('cookies'),
			api_user=data.get('api_user'),
			token=data.get('token') or data.get('access_token'),
			refresh_token=data.get('refresh_token'),
			provider=provider,
			name=name if name else None,
			email=data.get('email'),
			password=data.get('password'),
			login_method=data.get('login_method'),
			github_cookies=data.get('github_cookies'),
			# auth 为主字段名，type 作为等价别名（二者都写时以 auth 为准）
			auth=data.get('auth') or data.get('type'),
		)

	def has_login_credentials(self) -> bool:
		"""是否配置了邮箱密码登录"""
		if self.login_method == 'github':
			return False
		return bool(self.email and self.password)

	def has_github_credentials(self) -> bool:
		"""是否配置了 GitHub OAuth 登录（通过 GitHub 会话 cookies）"""
		return bool(self.github_cookies)

	def has_token_credentials(self) -> bool:
		"""是否配置了 access token 认证（站点后台生成的访问令牌）"""
		return bool(self.token and self.api_user)

	def has_refresh_credentials(self) -> bool:
		"""是否配置了 refresh token 认证（站点登录态 cookie，用于换取短效 access token）"""
		return bool(self.refresh_token and self.api_user)

	def resolve_auth_method(self) -> str | None:
		"""解析账号使用的认证方式。

		显式 ``auth`` 优先，其次按现有字段推断：账密 > access token > refresh token > GitHub cookies > session cookies。
		显式配置了无法识别的值时返回 None，由配置校验层给出明确报错。
		"""
		if self.auth:
			return AUTH_ALIASES.get(self.auth.strip().lower())
		if self.login_method == 'github' and self.github_cookies:
			return 'github'
		if self.email and self.password:
			return 'password'
		if self.token:
			return 'token'
		if self.refresh_token:
			return 'refresh'
		if self.github_cookies:
			return 'github'
		if self.cookies:
			return 'cookie'
		return None

	def get_display_name(self, index: int) -> str:
		"""获取显示名称"""
		return self.name if self.name else f'Account {index + 1}'


def load_accounts_config() -> list[AccountConfig] | None:
	"""从环境变量加载账号配置"""
	accounts_str = os.getenv('ANYROUTER_ACCOUNTS')
	if not accounts_str:
		print('ERROR: ANYROUTER_ACCOUNTS environment variable not found')
		return None

	try:
		accounts_data = json.loads(accounts_str)
	except json.JSONDecodeError as e:
		print(f'ERROR: ANYROUTER_ACCOUNTS JSON 解析失败: {e}')
		print('HINT: 常见原因 - 末尾多余逗号、使用了单引号、包含注释、或换行格式问题')
		return None

	try:
		if not isinstance(accounts_data, list):
			print('ERROR: Account configuration must use array format [{}]')
			return None

		accounts = []
		for i, account_dict in enumerate(accounts_data):
			if not isinstance(account_dict, dict):
				print(f'ERROR: Account {i + 1} configuration format is incorrect')
				return None

			if 'api_user' not in account_dict:
				has_login = account_dict.get('email') and account_dict.get('password')
				has_github_auth = bool(account_dict.get('github_cookies'))
				if not has_login and not has_github_auth:
					print(
						f'ERROR: Account {i + 1} missing required field (api_user) - 仅 email/password 登录可省略，cookie / token / refresh 认证必须提供'
					)
					return None

			has_cookies = 'cookies' in account_dict and account_dict['cookies']
			has_login = account_dict.get('email') and account_dict.get('password')
			has_github = bool(account_dict.get('github_cookies'))
			has_token = bool(account_dict.get('token') or account_dict.get('access_token'))
			has_refresh = bool(account_dict.get('refresh_token'))
			login_method = account_dict.get('login_method')

			if login_method == 'github' and not has_github:
				print(
					f'ERROR: Account {i + 1} login_method is "github" but missing github_cookies'
				)
				return None

			if not has_cookies and not has_login and not has_github and not has_token and not has_refresh:
				print(
					f'ERROR: Account {i + 1} must have cookies, email+password, token, refresh_token, or github credentials'
				)
				return None

			if 'name' in account_dict and not account_dict['name']:
				print(f'ERROR: Account {i + 1} name field cannot be empty')
				return None

			account = AccountConfig.from_dict(account_dict, i)
			auth_method = account.resolve_auth_method()
			if auth_method is None:
				print(
					f'ERROR: Account {i + 1} 无法判定认证方式，请配置 auth / type（"password" / "cookie" / "token" / "refresh"），'
					'或提供 email+password / cookies / token / refresh_token'
				)
				return None
			if auth_method == 'github':
				print(
					f'ERROR: Account {i + 1} 使用了 github_cookies 认证，当前版本不再支持；请改用 auth="cookie"（cookies + api_user）或 email+password'
				)
				return None
			if auth_method == 'cookie':
				if not account.cookies:
					print(f'ERROR: Account {i + 1} auth="cookie" 时必须配置 cookies')
					return None
				if not account.api_user:
					print(f'ERROR: Account {i + 1} auth="cookie" 时必须配置 api_user（用于请求头 new-api-user）')
					return None
			if auth_method == 'token':
				if not account.token:
					print(f'ERROR: Account {i + 1} auth="token" 时必须配置 token（站点后台生成的访问令牌）')
					return None
				if not account.api_user:
					print(f'ERROR: Account {i + 1} auth="token" 时必须配置 api_user（用于请求头 new-api-user）')
					return None
			if auth_method == 'refresh':
				if not account.refresh_token:
					print(f'ERROR: Account {i + 1} auth="refresh" 时必须配置 refresh_token（站点登录态 cookie 值）')
					return None
				if not account.api_user:
					print(f'ERROR: Account {i + 1} auth="refresh" 时必须配置 api_user（用于请求头 new-api-user）')
					return None
			if auth_method == 'password' and not (account.email and account.password):
				print(f'ERROR: Account {i + 1} auth="password" 时必须同时配置 email 与 password')
				return None
			accounts.append(account)

		return accounts
	except Exception as e:
		print(f'ERROR: Account configuration format is incorrect: {e}')
		return None
