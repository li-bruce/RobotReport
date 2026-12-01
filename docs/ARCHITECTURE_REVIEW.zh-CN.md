# 架构与可维护性评估

评估日期：2026-12-02。基线：本轮改动前的 `a3c3632`；这是源码评估，不代表生产环境审计或全面安全认证。

## 结论

项目适合继续作为模块化单体维护。俱乐部、业务、机器人传输三层数据边界已经存在；报名、赛事、会员、素材也有可复用的领域入口。它尚不是充分解耦的框架：主要入口过大、多个模块互相调用、前端依赖全局函数及加载顺序，公共函数的参数和事务说明不足。直接按文件数量判断“已模块化”会高估维护性。

本轮优先完善运维能力、开发入口和关键基础函数说明。UI 重构使用独立分支，保持接口、权限和业务结果不变。没有为追求目录整齐而同时搬动成熟业务逻辑。

## 当前边界

```mermaid
flowchart TD
  Web[管理网页 / 会员网页] --> HTTP[FastAPI 路由]
  Bot[机器人回调] --> Parse[消息清洗与命令解析]
  Parse --> Domain[会员 / 报名 / 赛事 / 素材领域服务]
  HTTP --> Domain
  AI[AI 意图与待确认计划] --> Domain
  Clock[定时任务] --> Domain
  Hub[俱乐部目录与路由] --> HTTP
  Domain --> Business[(当前俱乐部 business.sqlite3)]
  Domain --> Notice[通知任务与发送队列]
  Notice --> Transport[(当前机器人的 transport.sqlite3)]
  Notice --> Sender[Webhook 适配器]
  Domain --> Files[当前俱乐部素材文件]
```

| 层次 | 当前实现 | 维护边界 |
|---|---|---|
| 运行装配 | `main.py`、`club_hub.py` | 创建应用、认证依赖、生命周期、俱乐部路由 |
| 平台目录 | `clubs.py`、`sport_rules.py` | 俱乐部与机器人/群唯一归属、共享球类规则 |
| 身份和权限 | `security.py`、`password_auth.py`、`bot_access.py`、`bot_policy.py` | 创建可信上下文、重新核验角色与使用条件 |
| 会员 | `members.py`、`people.py`、`membership_terms.py`、`member_imports.py` 等 | 资格、组别、等级、会籍、预登记和资料审批 |
| 报名与场地 | `service.py`、`scope.py`、`availability.py`、`registration_queue.py` | 场次、占用、历史快照、正式/替补队列 |
| 赛事 | `tournaments.py`、`competitions.py`、`daily_sequence.py`、`formats/` | 赛事生命周期、赛制执行、动态序列与比分 |
| 会员网页 | `enrollment_portal.py`、`member_workspace.py`、`member_events.py` | 本人会话与既有领域能力适配，不另建会员副本 |
| 素材 | `media.py`、`event_archive.py`、`daily_media.py` | 内容校验、来源授权、标签快照、个人收录 |
| 对话与 AI | `message_parser.py`、`input_formats.py`、`commands.py`、`ai*.py` | 解析、解释、计划和确认；最后仍调用领域权限校验 |
| 通知 | `feedback.py`、`notifications.py`、`identity_notifications.py`、`messages.py`、`scheduler.py` | 类型权限、目的群选择、持久去重、发送结果 |

这里的 `Platform` 是一个俱乐部内的旧类名；全平台俱乐部目录由 `ClubDirectory` 管理。`scope_id='club'` 在不同俱乐部库里相同，不是全平台唯一键。不能以字符串相同为由合并数据库或跨俱乐部查询。

直接阅读入口：[应用装配 `main.py:37`](../app/main.py#L37)、[可信上下文 `security.py:111`](../app/security.py#L111)、[俱乐部目录 `clubs.py:53`](../app/clubs.py#L53)、[俱乐部生命周期 `club_hub.py:20`](../app/club_hub.py#L20)、[消息规范化 `message_parser.py:87`](../app/message_parser.py#L87)、[事务连接 `db.py:32`](../app/db.py#L32)。行号对应本轮检查位置，后续以函数名定位。

## 证据与优先级

基线 AST 扫描：99 个 Python 模块、21,155 行；969 个未以下划线开头的函数定义中，88 个有 docstring，10 个有返回类型标注。计数包括嵌套路由，不能直接换算成质量分。行数包含注释及空行。静态扫描发现 26 对直接双向导入，包含函数内延迟导入；它们不是 26 个启动故障，但说明依赖方向不清晰。

运行 `python -m scripts.inspect_architecture --json` 可复查当前 `app/` 和 `scripts/` 的模块、依赖与注释覆盖。该工具只解析源码，不导入应用、不读取状态或输出源码常量。当前报告包含脚本和本轮新增模块，计数与上述仅 `app/` 的历史基线不同。

| 优先级 | 证据 | 影响 | 处理 |
|---|---|---|---|
| 高 | `main.py:create_app` 基线 1,010 行、引用 43 个本地模块 | HTTP 适配、装配和部分业务编排集中，改一处难界定回归范围 | 新能力使用独立服务/路由；逐块抽取，先固定接口测试，不一次重写所有路由 |
| 高 | `competitions.py` 1,380 行；`commands.py` 953 行 | 赛制状态、命令选择与回复混杂，扩展球类的成本偏高 | 继续使用 `formats/` 策略和 `sport_rules.py`；后续按生命周期拆分，保留比分/晋级状态测试 |
| 高 | `DEVELOPMENT_HANDOFF.md` 保留早期“每机器人业务库”等描述 | 新维护者可能复制过时隔离方式、旧代报名行为 | 本轮加入历史提示；以开发指南、当前源码和测试为入口 |
| 中 | `db.py` 同时初始化基础表与导入领域 schema；`service` 与 `availability` 等双向依赖 | 初始化顺序和事务所有权不直观 | 本轮写清连接/事务契约；以后将 schema 编排放到专门迁移入口，领域 hook 使用调用方连接 |
| 中 | `daily_media.py` 与 `event_archive.py` 相互引用 | 共用素材索引和来源判定尚未形成完全独立的接口 | 保留显式日常来源表及授权检查；未来提取无权限决策的记录/标签适配层，不能以空赛事 ID 推断可见性 |
| 中 | `index.html` 依赖多份 classic script；`app.js` 约 128 KB | 全局 `state/api/e/field`、加载顺序和 DOM 钩子是隐式接口 | UI 分支集中 tokens/classes；逐步将展示组件收敛，功能改造另立任务 |
| 中 | 多份 CSS 含全局按钮、表格、卡片覆盖；`interface.css` 再次覆盖 | 新页面容易出现圆角、间距、明暗色不一致 | UI 分支统一样式入口、语义 class、主题变量和组件规范 |
| 中 | 大量领域公开函数无参数/异常/副作用说明 | 人可以阅读实现，但不能快速安全修改 | 本轮补充 DB、范围、初始化脚本关键契约；新增与改动函数必须说明事务、身份、输入、返回及异常 |

**未完成的结构债务**：没有把全部旧函数补成完整类型系统，没有消除所有环状依赖，也没有把整个项目改成插件框架。后续结构改动应按业务边界逐项验收，不能把文档改善描述成彻底解耦。

## 已完成的低风险改善

- `db.connect` 明确自动提交与写事务差异、连接关闭、回滚、嵌套写入要求；`audit` 明确与业务共同提交，不能放密钥。
- `scope` 明确 `None` 与空列表的差别、当前范围重新读取、稳定场次键、历史快照不可覆盖。
- 初始化脚本写明输入目录、是否写状态、演示数据条件、凭据处理和重复执行行为。
- 增加当前开发地图与脚本入口说明，历史交接保留但显式标注过时范围。
- 迁移和存储管理作为独立模块建设，UI 改造隔离到评审分支；具体接口以对应功能文档为准。

注释和类型补全不改变函数分支、SQL、提交顺序或认证行为。验证应使用现有业务测试，而不是为每条注释添加镜像测试。

## UI 表面与不能误改的接口

| 页面 | HTML / 主要脚本 | 现有样式 |
|---|---|---|
| 管理登录与后台 `/admin` | `index.html`；`app.js`、`workspace.js`、各 `*-workspace.js` | `style.css`、`gatherspace.css`、`interface.css` 及机器人/日历组件样式 |
| 会员主页与报名 `/me`、`/enroll` | 都使用 `member.html`；`member.js`、`member-archive.js`、`member-daily.js` | `enroll.css`、`member.css` |
| 注册、资料补全 `/register` | `register.html`、`register.js` | `register.css` |
| 平台管理 `/platform` | `platform.html`、`platform.js` | `style.css`、`platform.css` |
| 普通用户说明 `/guide`、`/guide/member` | `guide.html`、`guide.js` | `guide.css` |
| 管理员说明 `/guide/admin` | `guide-admin.html`、`guide.js` | `guide.css` |

非默认俱乐部的业务页面带 `/c/{club_id}`。静态资源共用，业务请求由 `club-paths.js` 保持俱乐部路径。旧 `enroll.html/enroll.js` 仍在源码中，但当前 `/enroll` 返回会员主页，重构时不能只改旧文件就宣称报名页面完成。

视觉重构必须保留：`data-action`、`data-field`、`data-id`、表单 `name`、用作查询钩子的 DOM ID、对话框关闭/焦点恢复、`hidden`、禁用与加载状态、页面 hash、CSRF、请求幂等 ID、`identityVersion` 等异步身份检查。`calendar-visual.js` 已是日历展示入口；可以换成点阵表达人数/场次，不能把彩色密度当作新增业务事实。

## 下一步的拆分顺序

1. 从 `main.py` 抽出媒体、场次、机器人三组路由；依赖显式传入 `principal/context/clock`，保持 URL、错误码和权限测试。
2. 将数据库 schema 装配与普通查询工具拆开；迁移只由初始化入口执行，业务服务不导入应用工厂。
3. 对重复的赛事/日常素材查询抽出小型纯函数与结果类型；权限仍由来源服务负责。
4. 将前端共享 API/转义/状态契约形成单一入口，逐页替换全局脚本。避免为了换框架而同时改变业务流程。
5. 每次只迁一个边界，使用现有回归和新边界用例验证。先保留兼容导入，再删除旧路径。

阶段完成标准是调用方向更清楚、数据和行为一致、维护者能找到真实入口。文件更小或注释更多只是手段。
