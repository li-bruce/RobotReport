# 开发与维护指南

本文描述当前多俱乐部实现。历史版本记录在 `CHANGELOG.md` 与旧交接文档；出现差异时先核对当前源码及测试，不沿用过时的生产路径、账号或功能规则。

## 先找到改动入口

| 要改什么 | 先读 | 接着验证 |
|---|---|---|
| 登录、身份、俱乐部隔离 | `security.py`、`password_auth.py`、`club_hub.py`、`clubs.py` | `test_password_auth.py`、`test_clubs.py`、`test_workspace_v2.py` |
| 机器人指令识别 | `message_parser.py`、`input_formats.py`、`commands.py` | `test_message_parser.py`、`test_score_parser.py` |
| 报名、替补、时段、占用 | `service.py`、`scope.py`、`registration_queue.py`、`availability.py` | 对应 queue/slot/availability 测试及会员报名流程 |
| 会员资料、审核、组别、会籍 | `members.py`、`profile_changes.py`、`membership_terms.py`、`member_imports.py` | 同名冲突、资料审批、过期会籍和导入关联测试 |
| 日常赛、大型赛、赛制 | `tournaments.py`、`competitions.py`、`daily_sequence.py`、`formats/`、`sport_rules.py` | 比分权限、状态推进、已完成赛程保持、动态补人 |
| 会员网页 | `enrollment_portal.py`、`member_workspace.py`、`member_events.py` | `test_member_hub.py`、`test_member_portal.py` 和实际浏览器 |
| 照片、视频、收录 | `media.py`、`event_archive.py`、`daily_media.py` | `test_event_archive.py`、`test_daily_media.py`，实际上传/播放 |
| 定时通知和被动反馈 | `scheduler.py`、`feedback.py`、`notifications.py`、`identity_notifications.py`、`messages.py` | 类型权限、同群去重、重启不重播、未知发送结果 |
| AI 能力 | `ai_catalog.py`、`ai_planner.py`、`ai_conversation.py`、`ai_operations.py` | 提案、本人确认、过期、执行时权限再次校验 |
| 运维迁移与容量 | [系统迁移](SYSTEM_MIGRATION.zh-CN.md)、[存储配额](STORAGE_QUOTA.zh-CN.md) | 离线恢复与限额/告警用例 |

## 数据存放与身份边界

```text
state-root/
  clubs.sqlite3                 平台俱乐部目录、所有权、平台认证与审计
  registry.sqlite3              默认俱乐部机器人、群、登录及接入配置
  workspace/business.sqlite3    默认俱乐部共同业务数据
  workspace/...                 素材、头像、生成图片等
  bots/<bot-id>/transport.sqlite3 机器人接收/发送/确认状态
  clubs/<club-id>/               其他俱乐部的独立状态树
    registry.sqlite3
    workspace/business.sqlite3
    bots/<bot-id>/transport.sqlite3
    .env.local
```

- 同一俱乐部的多个机器人共享会员、场次及赛事。机器人是受限入口，不复制一份报名库。
- 不同俱乐部拥有独立数据库、素材和配置；默认俱乐部保留旧路径。物理机器人和群不能被另一个俱乐部抢占。
- `BotContext.db_path` 是业务库，`transport_db_path` 是机器人传输库，`chat_id` 是真实来源群；旧业务表的 `chat_id` 列往往保存 `scope_id`，新增查询须先看领域代码，不能凭列名猜。
- HTTP 管理身份、群内管理员角色、会员身份、赛事职务是不同入口。不要把“会员已审批”当成“后台管理员”。
- 只能由服务器认证层创建可信上下文。正文中的 bot ID、姓名、角色、AI 推断结果不能授予权限。
- 会员、角色、机器人功能和场地条件可能变化。写入执行时必须重新校验，不能只靠页面按钮是否显示。

## 事务、文件和通知

`connect(path, write=True)` 使用 `BEGIN IMMEDIATE`，退出成功提交，异常回滚。`write=False` 是 SQLite 自动提交模式，不代表只读。需要一致性的一组写入必须使用同一个连接；辅助方法接收 `db` 时不能私自提交。

一个事务内不要使用 `executescript` 初始化附加表，它可能影响调用方事务。SQL 值用参数占位符；动态表/列名只能来自代码内白名单。

上传文件须经大小、扩展名与实际内容验证。新文件与索引失败时要清理，重复请求要复用请求 ID。日常素材的日期、组别和场次标签来自服务端快照；用户的自定义标签不能扩大素材可见范围。个人收录只增加索引，不复制权限。

业务通知先写持久任务，再进入机器人发送队列。去重键必须由业务事件构成；重试不能换成新键。同群公告选择一个合适机器人，注册结果保留本人来源，资料变更按反馈权限路由。发送结果为 `unknown` 时不得当成“没发送”自动重播。调试默认 `ROBORT_LIVE_SEND=0`。

## 函数与模块写法

业务代码和标识符用英文，用户文案用简洁中文。一个模块围绕一个职责；新接口先调用现有领域服务，再考虑抽取重复代码。

公开函数或复杂内部函数应写明：

1. 做什么；不明显时说明为何如此。
2. 输入单位、可空值、身份来源、日期时区。
3. 返回内容及可能抛出的业务异常。
4. 是否写数据库/文件、是否拥有事务、是否发送通知。
5. 重试、幂等和历史兼容约束。

```python
def update_record(ctx, record_id: int, data: dict, *, db=None) -> dict:
    """Update one record within the authenticated club.

    Args:
        ctx: Trusted server-created context, never request-provided authority.
        record_id: Record identifier in this club's business database.
        data: Validated editable fields; caller cannot set ownership.
        db: Optional caller-owned write connection; never committed here.

    Returns:
        The updated public record without private credentials.

    Raises:
        PermissionError: Current identity cannot modify this record.
        ValueError: Input or record state is invalid.
    """
```

示例是说明格式，不是可直接复制的领域实现。简单访问器不必机械重复代码；重点写清参数边界、权限、事务和副作用。新建模块不得在 import 时创建演示数据、访问网络或发送消息。

## 本地启动

Python 3.10+。使用独立状态目录，不直接拿生产状态启动本地发信服务。

```powershell
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements.lock
.venv\Scripts\python -m scripts.bootstrap --state state/review --demo
.venv\Scripts\python -m scripts.set_admin_password --state state/review
$env:ROBORT_ENV_FILE = '-'
$env:ROBORT_STATE_DIR = Join-Path $PWD 'state/review'
$env:ROBORT_LIVE_SEND = '0'
.venv\Scripts\python -m uvicorn app.main:app --host 127.0.0.1 --port 9888
```

密码脚本通过隐藏输入设置初始管理员密码；已有密码不覆盖。生产环境的 `.env.local`、状态库、备份、令牌都不进入 Git。测试或演示时显式使用 `ROBORT_ENV_FILE=-`，避免读取项目私有环境文件。

## 脚本入口

以下命令从项目根目录执行；先看 `--help`，不要从文件名推断可在生产在线运行。

| 脚本 | 作用与重要参数 | 副作用 |
|---|---|---|
| `python -m scripts.bootstrap --state <目录> [--demo]` | 初始化本地状态；演示模式仅空机器人目录播种样例 | 写状态与私有凭据，不发消息 |
| `python -m scripts.set_admin_password --state <目录>` | 隐藏输入设置首个管理员密码 | 写密码哈希；已初始化拒绝 |
| `python -m scripts.export_env --state <目录> --output <私有.env>` | 导出现有运行配置，`--live` 明确启用真实发送 | 输出含私密信息，仅本地保存 |
| `python -m scripts.export_guides` | 将网页使用说明导出成仓库 Markdown | 改写说明文件；先检查差异 |
| `python -m scripts.verify_workspace_migration --source <停写快照> --destination <新目录> --source-is-snapshot` | 在隔离副本校验早期单机器人到共享库迁移 | 只改新副本，不启动发信或登录 |
| `python -m scripts.migrate_legacy --help` | 早期 CSV/旧通知库迁移，非整机备份工具 | 写目标状态，保留来源 |
| `python -m scripts.reset_business_data --help` | 破坏性业务重置；需停服务、备份、明确确认 | 会删除业务数据；不是正常部署步骤 |
| `python -m scripts.ai_smoke` | 历史特定模型冒烟脚本，读取 `state/secrets.local.json` | 会访问真实模型；不是通用接入验收或离线回归 |
| `python -m scripts.inspect_architecture [--json]` | 当前源码尺寸、公开函数说明、模块依赖和双向导入提示 | 只读源码，不导入应用，不读状态 |
| `python -m scripts.mobile_browser.run --suite all --port 9888` | 临时隔离服务和移动端浏览器检查 | 只操作合成测试状态，结束清理自建进程 |

完整系统导出/恢复使用[迁移文档](SYSTEM_MIGRATION.zh-CN.md)，不要用 CSV 导出或旧 `migrate_legacy` 替代。

## 验证与提交

按变更边界选测试。权限/数据库改动检查成功、拒绝、并发、重复提交和跨俱乐部访问；页面改动用真实浏览器验证桌面、平板、手机，含等待、失败、空数据和真实提交后的状态。

```powershell
$env:ROBORT_ENV_FILE = '-'
$env:ROBORT_LIVE_SEND = '0'
$env:TEMP = Join-Path $PWD 'test-results/runtime-check'
$env:TMP = $env:TEMP
New-Item -ItemType Directory -Force $env:TEMP | Out-Null
.venv\Scripts\python -m pytest tests/test_clubs.py tests/test_workspace_v2.py -q
```

UI 分支只能改展示、布局、交互组织和样式。保持请求字段、数据结果、认证、命令和权限规则；视觉评审通过后再合并。不能为了截图绕过校验，也不能为了样式将真实数据替换成演示值。

提交前核对：没有状态/凭据/备份；新增接口文档能找到；测试覆盖本次风险；生成资产有清晰来源。上线前使用可验证备份与隔离副本测试；只替换本服务，不停止其他主机服务。任何实际部署状态与未测限制应单独记录，不能从“本地通过”推断“已经上线”。
