# Any Router 多账号自动签到

[![GitHub Actions](https://github.com/millylee/anyrouter-check-in/workflows/PR%20Quality%20Checks/badge.svg)](https://github.com/millylee/anyrouter-check-in/actions)
[![codecov](https://codecov.io/gh/millylee/anyrouter-check-in/branch/main/graph/badge.svg)](https://codecov.io/gh/millylee/anyrouter-check-in)
[![pre-commit.ci status](https://results.pre-commit.ci/badge/github/millylee/anyrouter-check-in/main.svg)](https://results.pre-commit.ci/latest/github/millylee/anyrouter-check-in/main)
[![Python Version](https://img.shields.io/badge/python-3.11%2B-blue)](https://www.python.org/downloads/)
[![Code style: ruff](https://img.shields.io/badge/code%20style-ruff-000000.svg)](https://github.com/astral-sh/ruff)
[![License](https://img.shields.io/github/license/millylee/anyrouter-check-in)](LICENSE)

多平台多账号自动签到，理论上支持所有 NewAPI、OneAPI 平台，目前内置支持 Any Router 与 Agent Router，其它可根据文档进行摸索配置。

推荐搭配使用[Auo](https://github.com/millylee/auo)，支持任意 Claude Code Token 切换的工具。

**维护开源不易，如果本项目帮助到了你，请帮忙点个 Star，谢谢!**

用于 Claude Code 中转站 Any Router 网站多账号每日签到，一次 $25，限时注册即送 100 美金，[点击这里注册](https://anyrouter.top/register?aff=gSsN)。业界良心，支持 Claude Sonnet 4.5、GPT-5-Codex、Claude Code 百万上下文（使用 `/model sonnet[1m]` 开启），`gemini-2.5-pro` 模型。

## 功能特性

- ✅ 多平台（兼容 NewAPI 与 OneAPI）
- ✅ 单个/多账号自动签到
- ✅ 多种机器人通知（可选）
- ✅ 绕过 WAF 限制

## 使用方法

### 1. Fork 本仓库

点击右上角的 "Fork" 按钮，将本仓库 fork 到你的账户。

### 2. 获取账号信息

对于每个需要签到的账号，你需要获取：(可借助 [在线 Secrets 配置生成器](https://millylee.github.io/anyrouter-check-in/))

1. **Cookies**: 用于身份验证
2. **API User**: 用于请求头的 new-api-user 参数（自己配置其它平台时该值需要注意匹配）

#### 获取 Cookies：

1. 打开浏览器，访问 https://anyrouter.top/
2. 登录你的账户
3. 打开开发者工具 (F12)
4. 切换到 "Application" 或 "存储" 选项卡
5. 找到 "Cookies" 选项
6. 复制所有 cookies

#### 获取 API User：

按照下方图片教程操作获得。

### 3. 设置 GitHub Environment Secret

1. 在你 fork 的仓库中，点击 "Settings" 选项卡
2. 在左侧菜单中找到 "Environments" -> "New environment"
3. 新建一个名为 `production` 的环境
4. 点击新建的 `production` 环境进入环境配置页
5. 点击 "Add environment secret" 创建 secret：
   - Name: `ANYROUTER_ACCOUNTS`
   - Value: 你的多账号配置数据

### 4. 多账号配置格式

支持单个与多个账号配置，可选 `name` 和 `provider` 字段：

```json
[
  {
    "name": "我的主账号",
    "email": "account1@example.com",
    "password": "account1_password"
  },
  {
    "name": "备用账号",
    "provider": "agentrouter",
    "email": "account2@example.com",
    "password": "account2_password"
  }
]
```

**字段说明**：

- `email` + `password`：推荐的浏览器登录方式，登录成功后会自动获取 cookies 与用户标识
- `cookies`：session cookies，cookie 认证方式（`auth: "cookie"`）下为必需
- `token`：站点后台生成的访问令牌（access token），token 认证方式（`type: "token"`）下为必需
- `refresh_token`：站点登录态 cookie（如 `new_api_refresh`），refresh 认证方式（`type: "refresh"`）下为必需
- `api_user`：cookie / token / refresh 认证时用于请求头的 new-api-user 参数；邮箱密码登录可省略
- `provider` (可选)：指定使用的服务商，默认为 `anyrouter`
- `name` (可选)：自定义账号显示名称，用于通知和日志中标识账号
- `auth` / `type` (可选)：显式指定认证方式，可选 `"password"`、`"cookie"`、`"token"` 或 `"refresh"`
  （两个字段等价，同时出现时以 `auth` 为准；不写则按字段自动推断：账密 → token → refresh_token → cookies）

**默认值说明**：

- 如果未提供 `provider` 字段，默认使用 `anyrouter`（向后兼容）
- 如果未提供 `name` 字段，会使用 `Account 1`、`Account 2` 等默认名称
- 如果未提供 `auth` 字段，会按字段自动推断：`email` + `password` → 账密登录，`token` → access token 认证，`github_cookies` → GitHub 登录，仅 `cookies` → cookie 认证
- `anyrouter` 与 `agentrouter` 配置已内置，无需填写

如果使用 session cookies 登录，接下来获取 cookies 与 api_user 的值。

通过 F12 工具，切到 Application 面板，拿到 session 的值，最好重新登录下，该值 1 个月有效期，但有可能提前失效，失效后报 401 错误，到时请再重新获取。

![获取 cookies](./assets/request-session.png)

通过 F12 工具，切到 Network 面板，可以过滤下，只要 Fetch/XHR，找到带 `New-Api-User`，这个值正常是 5 位数，如果是负数或者个位数，正常是未登录。

![获取 api_user](./assets/request-api-user.png)

### 5. 启用 GitHub Actions

1. 在你的仓库中，点击 "Actions" 选项卡
2. 如果提示启用 Actions，请点击启用
3. 找到 "AnyRouter 自动签到" workflow
4. 点击 "Enable workflow"

### 6. 测试运行

你可以手动触发一次签到来测试：

1. 在 "Actions" 选项卡中，点击 "AnyRouter 自动签到"
2. 点击 "Run workflow" 按钮
3. 确认运行

![运行结果](./assets/check-in.png)

## 执行时间

- 脚本每 10 小时执行一次（1. action 无法准确触发，基本延时 1~1.5h；2. 目前观测到 anyrouter 的签到是每 24h 而不是零点就可签到）
- 你也可以随时手动触发签到

## 注意事项

- 请确保每个账号的 cookies 和 API User 都是正确的
- 可以在 Actions 页面查看详细的运行日志
- 支持部分账号失败，只要有账号成功签到，整个任务就不会失败
- 报 401 错误，请重新获取 cookies，理论 1 个月失效，但有 Bug，详见 [#6](https://github.com/millylee/anyrouter-check-in/issues/6)
- 请求 200，但出现 Error 1040（08004）：Too many connections，官方数据库问题，目前已修复，但遇到几次了，详见 [#7](https://github.com/millylee/anyrouter-check-in/issues/7)

## 配置示例

### 基础配置（向后兼容）

假设你有两个账号需要签到，不指定 provider 时默认使用 anyrouter：

```json
[
  {
    "cookies": {
      "session": "abc123session"
    },
    "api_user": "user123"
  },
  {
    "cookies": {
      "session": "xyz789session"
    },
    "api_user": "user456"
  }
]
```

### 多服务商配置

如果你需要同时使用多个服务商（如 anyrouter 和 agentrouter）：

```json
[
  {
    "name": "AnyRouter 主账号",
    "provider": "anyrouter",
    "cookies": {
      "session": "abc123session"
    },
    "api_user": "user123"
  },
  {
    "name": "AgentRouter 备用",
    "provider": "agentrouter",
    "cookies": {
      "session": "xyz789session"
    },
    "api_user": "user456"
  }
]
```

### cookie 认证（无账密站点）

个别站点只提供会话 cookie、没有可用的账密登录。这类账号显式配置 `auth` 为 `"cookie"` 并提供 `cookies` + `api_user` 即可，
账密账号的行为完全不受影响：

```json
[
  {
    "name": "主站主账号",
    "provider": "anyrouter",
    "email": "account@example.com",
    "password": "your_password"
  },
  {
    "name": "新站点小号",
    "provider": "newsite",
    "auth": "cookie",
    "cookies": "session=xxxx; acw_tc=yyyy",
    "api_user": "12345"
  }
]
```

新站点的站点级参数通过 `PROVIDERS` 声明（NewAPI/OneAPI 系站点示例）：

```json
{
  "newsite": {
    "domain": "https://newsite.example.com",
    "sign_in_path": "/api/user/sign_in",
    "user_info_path": "/api/user/self",
    "api_user_key": "new-api-user"
  }
}
```

**cookie 模式的执行方式**：

- 把配置里的 cookies 注入无痕浏览器上下文，访问 `/console` 校验登录态，再在浏览器内调用签到接口，
  因此站点即使有 WAF（阿里云 `acw_tc` 等）也不需要额外配置 `bypass_method`
- 签到结束后把浏览器内的最新 cookie 回写到 `cookies_state.json`（已加入 `.gitignore`；
  Docker 部署时由 entrypoint 链接到 `checkin_data` 卷），下一轮优先复用，会话滑动过期时可自动续期
- 只有在 `ANYROUTER_ACCOUNTS` 里的 cookies 被手动更新后，才会忽略缓存改用新值
- cookie 失效时会明确报错并推送「cookies 已失效」通知，不会静默失败

> 安全提示：`cookies_state.json` 内含账号凭据，请勿提交到仓库；Docker 部署时它位于持久化卷内。

### access token 认证（无需浏览器）

部分站点（NewAPI/OneAPI 系）的控制台以「访问令牌（access token）」鉴权，这类账号可以直接用 token 签到：
全程只发 HTTP 请求，不启动浏览器，速度更快、也不依赖 Chromium。

```json
[
  {
    "name": "主站主账号",
    "provider": "anyrouter",
    "email": "account@example.com",
    "password": "your_password"
  },
  {
    "name": "新站点令牌号",
    "provider": "newsite",
    "auth": "token",
    "token": "xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx",
    "api_user": "12345"
  }
]
```

**获取 token**：

1. 登录站点 → 控制台 → 个人设置，找到「访问令牌 / Access Token」并复制；
2. 或者 F12 → Network 里任意接口请求的 `Authorization` 请求头值（形如 32 位字符串，带不带 `Bearer ` 前缀都可以）。

**token 模式的执行方式**：

- 请求头固定为 `Authorization: <token>` + `New-Api-User: <api_user>`，两者缺一不可
  （缺少 `New-Api-User` 时站点返回「未提供 New-Api-User」）；
- provider 的 `sign_in_path` 为空（如 `agentrouter`）时，签到由 `/api/user/self` 请求自动触发；
  配置了 `sign_in_path` 时先 POST 签到接口，再查询余额；
- token 失效时日志会打印 `[HINT]` 提示，重新生成 token 并更新 `ANYROUTER_ACCOUNTS` 即可；
- 三种认证方式可混用：同一份 `ANYROUTER_ACCOUNTS` 中账密、cookie、token 账号可以并存，逐账号按 `type`/`auth` 走各自分支

**同一次运行里两种方式共存**（每个账号走自己的认证方式，互不影响）：

```json
[
  {
    "name": "主站主账号",
    "provider": "anyrouter",
    "type": "password",
    "email": "account@example.com",
    "password": "your_password"
  },
  {
    "name": "令牌号",
    "provider": "newsite",
    "type": "token",
    "token": "xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx",
    "api_user": "12345"
  }
]
```

### refresh token 认证（登录态在 HttpOnly cookie 的站点）

有些站点（如「拼车站」`api.apichatgpt.org`）不提供长期访问令牌：控制台用 **15 分钟短效 JWT**
（`Authorization: Bearer eyJ...`），续期靠 HttpOnly cookie `new_api_refresh`，页面 JS 读不到它，生成长期令牌又会被
「安全验证」拦住。这类账号可以把 cookie 值交给脚本，每轮先换 token 再签到：

```json
[
  {
    "name": "拼车站",
    "provider": "pinche",
    "type": "refresh",
    "refresh_token": "0a07cc51-xxxx-xxxx-xxxx-xxxxxxxxxxxx.88b73743xxxx",
    "api_user": "10633"
  }
]
```

对应的 `PROVIDERS`（签到接口与刷新接口都可配置）：

```json
{
  "pinche": {
    "domain": "https://api.apichatgpt.org",
    "sign_in_path": "/api/user/checkin",
    "user_info_path": "/api/user/self",
    "refresh_path": "/api/user/auth/refresh",
    "refresh_cookie_name": "new_api_refresh"
  }
}
```

**取 cookie 值**：浏览器登录站点 → F12 → Application → Storage → Cookies → 选中站点
→ 复制 `new_api_refresh` 的值（HttpOnly cookie 也能复制）。

**执行方式**：

- 每轮先 `POST {domain}{refresh_path}`（带 `Cookie: <refresh_cookie_name>=<值>` 与 `Origin`/`Referer`）换取 access token，再走 token 流程签到；
- 站点若轮换 refresh cookie，新值会写入 `CHECKIN_REFRESH_STATE_FILE`（Docker 部署放在数据卷里），并记录**代次**与**最后成功时间**；
- **旧值有兜底**：实测同一旧值可连续复用，因此保留「上一代值」，当前值失效时自动回退；
- **故障分级**：网络超时/5xx 只标记「刷新未确认」，保留现值等下一轮；401/403 才回退下一个来源，全部无效才判失效；来源校验失败（`AUTH_ORIGIN_FORBIDDEN`）单独识别，不误报为令牌失效；
- 失效后同一个值只报一次 `[REFRESH]` 告警；
- **注意**：refresh token 依赖站点会话，站点重启/部署会清空会话导致全部失效。长期稳定请优先用 `type: "token"`（站点后台生成的访问令牌），它不依赖会话、不会闲置失效，也不需要定时保活；
- `refresh_path` / `refresh_cookie_name` 可按站点自定义，默认值就是上面示例。

## 自定义 Provider 配置（可选）

默认情况下，`anyrouter`、`agentrouter` 已内置配置，无需额外设置。如果你需要使用其他服务商，可以通过环境变量 `PROVIDERS` 配置：

### 基础配置（仅域名）

大多数情况下，只需提供 `domain` 即可，其他路径会自动使用默认值：

```json
{
  "customrouter": {
    "domain": "https://custom.example.com"
  }
}
```

### 完整配置（自定义路径）

如果服务商使用了不同的 API 路径、请求头或需要 WAF 绕过，可以额外指定：

```json
{
  "customrouter": {
    "domain": "https://custom.example.com",
    "login_path": "/auth/login",
    "sign_in_path": "/api/checkin",
    "user_info_path": "/api/profile",
    "api_user_key": "New-Api-User",
    "bypass_method": "waf_cookies",
    "waf_cookie_names": ["acw_tc", "cdn_sec_tc", "acw_sc__v2"]
  }
}
```

**关于 `bypass_method`**：

- 不设置或设置为 `null`：直接使用用户提供的 cookies 进行请求（适合无 WAF 保护的网站）
- 设置为 `"waf_cookies"`：使用 CloakBrowser 打开浏览器获取 WAF cookies 后再进行请求（适合有 WAF 保护的网站）

> 注：`anyrouter` 和 `agentrouter` 已内置默认配置，无需在 `PROVIDERS` 中配置

### 在 GitHub Actions 中配置

1. 进入你的仓库 Settings -> Environments -> production
2. 添加新的 secret：
   - Name: `PROVIDERS`
   - Value: 你的 provider 配置（JSON 格式）

**字段说明**：

- `domain` (必需)：服务商的域名
- `login_path` (可选)：登录页面路径，默认为 `/login`（仅在 `bypass_method` 为 `"waf_cookies"` 时使用）
- `sign_in_path` (可选)：签到 API 路径，默认为 `/api/user/sign_in`
- `user_info_path` (可选)：用户信息 API 路径，默认为 `/api/user/self`
- `api_user_key` (可选)：API 用户标识请求头名称，默认为 `new-api-user`
- `bypass_method` (可选)：WAF 绕过方法
  - `"waf_cookies"`：使用 CloakBrowser 打开浏览器获取 WAF cookies 后再执行签到
  - 不设置或 `null`：直接使用用户 cookies 执行签到（适合无 WAF 保护的网站）
- `waf_cookie_names` (可选)：绕过 WAF 所需 cookie 的名称列表，`bypass_method` 为 `waf_cookies` 时必须设置

**配置示例**（完整）：

```json
{
  "customrouter": {
    "domain": "https://custom.example.com",
    "login_path": "/auth/login",
    "sign_in_path": "/api/checkin",
    "user_info_path": "/api/profile",
    "api_user_key": "x-user-id",
    "bypass_method": "waf_cookies"
  }
}
```

**内置配置说明**：

- `anyrouter`：
  - `bypass_method: "waf_cookies"`（需要先获取 WAF cookies，然后执行签到）
  - `sign_in_path: "/api/user/sign_in"`
- `agentrouter`：
  - `bypass_method: "waf_cookies"`（需要获取 `acw_tc`）
  - `sign_in_path: null`（查询用户信息时自动签到）
  - `use_proxy: true`

**重要提示**：

- `PROVIDERS` 是可选的，不配置则使用内置的 `anyrouter` 和 `agentrouter`
- 自定义的 provider 配置会覆盖同名的默认配置

## 代理配置（可选）

内置的 `agentrouter` 默认 `use_proxy: true`。如果你的运行环境访问该平台不稳定，可以在 GitHub Actions 中配置 mihomo 订阅代理。

在仓库 Settings -> Environments -> production -> Environment secrets 中添加：

- `PROXY_SUBSCRIPTION_URL`：Clash/Mihomo 订阅链接。设置后，workflow 会运行 `scripts/setup_mihomo_proxy.sh`，启动本地代理并写入 `CHECKIN_PROXY_URL`。

本地运行时也可以直接使用已有代理：

```bash
CHECKIN_PROXY_URL=http://127.0.0.1:7890
PROVIDERS={"agentrouter":{"use_proxy":true}}
```

如果使用订阅脚本，默认会用 `https://www.google.com/generate_204` 测试代理连通性；也可以通过 `PROXY_TEST_URL` 覆盖。

## 开启通知

脚本支持多种通知方式，可以通过配置以下环境变量开启，如果 `webhook` 有要求安全设置，例如钉钉，可以在新建机器人时选择自定义关键词，填写 `AnyRouter`。

### 邮箱通知(STMP)

- `EMAIL_USER`: 发件人邮箱地址/STMP 登录地址
- `EMAIL_PASS`: 发件人邮箱密码/授权码
- `EMAIL_SENDER`: 邮件显示的发件人地址(可选，默认: EMAIL_USER)
- `CUSTOM_SMTP_SERVER`: 自定义发件人 SMTP 服务器(可选)
- `EMAIL_TO`: 收件人邮箱地址

### 钉钉机器人

- `DINGDING_WEBHOOK`: 钉钉机器人的 Webhook 地址

### 飞书机器人

- `FEISHU_WEBHOOK`: 飞书机器人的 Webhook 地址

### 企业微信机器人

- `WEIXIN_WEBHOOK`: 企业微信机器人的 Webhook 地址

### PushPlus 推送

- `PUSHPLUS_TOKEN`: PushPlus 的 Token

### Server 酱

- `SERVERPUSHKEY`: Server 酱的 SendKey

### Telegram Bot

- `TELEGRAM_BOT_TOKEN`: Telegram Bot 的 Token
- `TELEGRAM_CHAT_ID`: Telegram Chat ID

### Gotify 推送

- `GOTIFY_URL`: Gotify 服务的 URL 地址（例如: https://your-gotify-server/message）
- `GOTIFY_TOKEN`: Gotify 应用的访问令牌
- `GOTIFY_PRIORITY`: Gotify 消息优先级 (1-10, 默认为 9)

### Bark 推送

- `BARK_KEY`: Bark 应用的 Key（APP 打开时即可看到）
- `BARK_SERVER`: 自建 Bark 服务器地址 (可选，默认: https://api.day.app)

配置步骤：

1. 在仓库的 Settings -> Environments -> production -> Environment secrets 中添加上述环境变量
2. 每个通知方式都是独立的，可以只配置你需要的推送方式
3. 如果某个通知方式配置不正确或未配置，脚本会自动跳过该通知方式

## 故障排除

如果签到失败，请检查：

1. 账号配置格式是否正确
2. cookies 是否过期
3. API User 是否正确
4. 网站是否更改了签到接口
5. 查看 Actions 运行日志获取详细错误信息

## Docker 部署

项目支持 Docker 化部署，适合跑在自建服务器 / NAS / 云主机上（无需 GitHub Actions）。

### 项目文件

| 文件 | 说明 |
|------|------|
| `Dockerfile` | 镜像构建（Python 3.11 + CloakBrowser 无头浏览器） |
| `docker-compose.yml` | 一键编排，内置定时循环（默认每 10 小时） |
| `docker-entrypoint.sh` | 容器入口：初始化持久卷 + 定时签到循环 |
| `.env.docker.example` | Docker 环境变量模板 |
| `deploy.sh` | 一键部署到远程服务器（SSH + rsync/tar） |

### 快速开始（本机 Docker）

```bash
# 1. 准备环境变量
cp .env.docker.example .env
# 编辑 .env，填入 ANYROUTER_ACCOUNTS 等配置

# 2. 构建并启动
docker compose up -d --build

# 3. 查看日志
docker compose logs -f

# 4. 手动立即执行一轮（测试用）
docker compose run --rm checkin once

# 5. 停止
docker compose down
```

- 容器启动后自动每 10 小时执行一轮签到（可用环境变量 `CHECKIN_INTERVAL` 调整，单位小时）
- 余额 hash、浏览器配置、登录截图均通过命名卷持久化，容器重建不丢失
- 账号配置通过 `.env` 文件的 `ANYROUTER_ACCOUNTS` 传入，与 GitHub Actions 方式一致

### 部署到远程服务器

`deploy.sh` 内置了远程部署流程（已配置 SSH 免密登录）：

```bash
# 完整部署（同步代码 + 构建 + 启动）
./deploy.sh

# 仅同步代码（适合改代码后快速更新）
./deploy.sh --files

# 查看容器日志
./deploy.sh --logs

# 重启容器
./deploy.sh --restart
```

> 默认目标为 `192.168.16.31`，部署目录 `/home/rgao/docker/anyrouter-check-in`；SSH 登录用户由本机 `~/.ssh/config` 决定（已配置免密）。如需修改，编辑 `deploy.sh` 顶部的 `REMOTE_HOST` / `REMOTE_DIR`。

### Docker 注意事项

- 首次构建需联网下载 CloakBrowser 的 Chromium 二进制（约 100MB+），构建较慢属正常
- 容器内以非 root 用户运行；CloakBrowser 自带 `--no-sandbox`，无需额外配置
- 若需使用代理（gost/mihomo），在 `.env` 设置 `CHECKIN_PROXY_URL`，或取消 `docker-compose.yml` 中 `network_mode: host` 的注释
- 单轮执行模式：`docker compose run --rm checkin once` 适合手动测试

## 本地开发环境设置

如果你需要在本地测试或开发，请按照以下步骤设置：

```bash
# 安装所有依赖
uv sync --dev

# 安装 CloakBrowser 浏览器
uv run python -m cloakbrowser install
# 如需使用本地浏览器，可设置 CLOAKBROWSER_BINARY_PATH=/path/to/browser

# 创建 .env 文件并配置（注意：JSON 必须是单行格式）
# 示例：
# ANYROUTER_ACCOUNTS=[{"name":"账号1","email":"your@email.com","password":"your_password"}]
# PROVIDERS={"agentrouter":{"domain":"https://agentrouter.org"}}
# PROXY_SUBSCRIPTION_URL=https://example.com/sub?token=xxx
# CHECKIN_PROXY_URL=http://127.0.0.1:7890

# 运行签到脚本
uv run checkin.py
```

## 测试

```bash
uv sync --dev

# 浏览器相关测试或本地登录可安装 CloakBrowser，或设置 CLOAKBROWSER_BINARY_PATH 指向本地浏览器
uv run python -m cloakbrowser install

# 运行测试
uv run pytest tests/

# 查看测试覆盖率
uv run pytest tests/ --cov=. --cov-report=html
```

## 贡献指南

欢迎贡献代码！在提交 Pull Request 之前，请阅读[贡献指南](CONTRIBUTING.md)。

### 代码质量

本项目使用以下工具确保代码质量：

- **Ruff**: 代码风格检查和格式化
- **MyPy**: 静态类型检查
- **Bandit**: 安全漏洞扫描
- **Pytest**: 自动化测试
- **pre-commit**: Git 提交前自动检查

所有 Pull Request 会自动运行以下检查：

- ✅ 代码风格检查（Ruff Lint & Format）
- ✅ 类型检查（MyPy）
- ✅ 安全扫描（Bandit）
- ✅ 测试运行（Pytest）
- ✅ 测试覆盖率报告（Codecov）

### 本地开发

```bash
# 安装开发依赖
uv sync --dev

# 安装 pre-commit 钩子
uv run pre-commit install

# 运行代码检查
uv run ruff check .
uv run ruff format .
uv run mypy .
uv run bandit -r . -c pyproject.toml

# 运行测试
uv run pytest tests/ --cov=.
```

## 免责声明

本脚本仅用于学习和研究目的，使用前请确保遵守相关网站的使用条款.
