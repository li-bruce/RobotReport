# 整体导出与迁移恢复

系统迁移包包含运行源码、锁定依赖、所有俱乐部的数据库、素材与私有配置。报名 CSV 只是业务报表，不能代替迁移包。

## 包含哪些内容

| 内容 | 处理方式 |
|---|---|
| 平台、俱乐部、会员、报名、赛事、统计、权限、通知记录 | 完整 SQLite 快照，包含已经提交的 WAL 数据 |
| 机器人、群、回调认证、密码哈希、会话、AI 与开放时段配置 | 原记录保留；不重新分配 ID，不轮换凭据 |
| 日常相册、赛事照片视频、附件、头像、表格图片 | 完整文件；标签、归属、可见范围与数据库一起恢复 |
| 其他 state 内的数据与配置，包括容量限制 | 一并打包；只排除运行锁和已合并进快照的 SQLite 日志 |
| 运行源码、静态页面、脚本、说明、requirements.lock | 同包保存，避免新机器使用不兼容的代码版本 |
| 启动用私有 env | 通过 `--env-file` 指定实际文件；保存原件，并生成新机器运行配置 |

不打包虚拟环境、Git 历史、测试目录或 state 外的旧备份。系统服务单元、TLS 证书、反向代理和云防火墙属于机器配置，按新机器环境重建。不要把 state 指向项目根目录；它应是包含 `registry.sqlite3`、`clubs.sqlite3`、`workspace/` 和 `clubs/` 的**平台顶层数据目录**。

迁移包含手机号、用户素材和认证密钥，应存入受限目录，通过 SSH/SFTP 等可信通道传输，不能放到网站静态目录或公开仓库。清单中的 SHA-256 用于发现损坏；不代替来源认证，只恢复自己导出的可信文件。

## 旧机器：导出

先确认服务实际使用的 state 与 env 路径。若密钥只存在 systemd/容器的进程环境中，先将这些 `ROBORT_` 配置保存为项目支持的私有 env 文件，再传给 `--env-file`；工具不会猜测或读取其他进程的环境。仅写在数据库和 state 下的配置不需要重复导出。

迁移要求数据库与文件处于同一时间点。因此导出前短暂停止**本系统**的所有进程、定时脚本及工作进程；其他应用无需停止。运行租约会阻止正在运行的本系统被导出，数据库写锁和文件变更检查提供额外校验。旧版本尚未使用运行租约时，`--service-name` 还能核验 systemd 服务确实已停止。

**导出、恢复和启动都使用应用的同一个服务账户。** Linux 可用 `systemctl show gatherspace.service --property=User --value` 确认账户。下面用 `gatherspace` 用户和组举例，请替换为实际账户。只有停止/启动系统服务、创建目录等运维操作使用 sudo；不要直接用 root 执行 Python 导出或首次启动，否则 state 中的 `.runtime.lock`、SQLite 日志等可能归 root 所有，导致原服务重启失败。备份目录与恢复目录的父目录须允许该账户写入，私有 env 和源码须允许该账户读取。

Linux 示例，请替换服务名、账户和路径；备份目录在首次使用时准备：

```bash
sudo install -d -m 700 -o gatherspace -g gatherspace /srv/gatherspace-backups
sudo systemctl stop gatherspace.service
sudo -u gatherspace -- python3 scripts/export_system.py \
  --state /srv/gatherspace/state/production \
  --env-file /srv/gatherspace/private/.env.local \
  --output /srv/gatherspace-backups/gatherspace-20261202.zip \
  --service-stopped --service-name gatherspace.service
sudo systemctl start gatherspace.service
```

Windows：先关闭运行本系统的进程，使用原服务账户或具有同等目录读写权限的账户执行：

```powershell
python scripts/export_system.py `
  --state C:\GatherSpace\state\production `
  --env-file C:\GatherSpace\.env.local `
  --output D:\Backups\gatherspace-20261202.zip `
  --service-stopped
```

如果确实没有启动 env 文件，省略 `--env-file`。输出只显示包路径、SHA-256、文件数、数据库数和总大小，不输出凭据。输出文件必须是新文件，且位于 state 之外；不会覆盖已有备份。

`--service-stopped` 是操作者对所有写入进程已停止的声明，不能替代实际停服。Linux 上同时提供 `--service-name`。如提示数据库正在写入或文件已变化，应检查遗留进程后重新导出，不要忽略错误。

## 新机器：一条命令恢复

准备 Python 3.10 或更新版本（推荐使用与原机相同的小版本）。Linux 还需对应的 `python3-venv` 包。安装依赖需要可用的软件源；离线机器应提前准备 `requirements.lock` 对应的 wheel 包。将迁移包和可信项目源码目录复制到新机器，进入源码目录；恢复工具只用标准库，在依赖尚未安装时也能工作。

**Linux：**

先在新机器创建与应用服务账户对应的私有恢复父目录，并确保该账户可读取迁移包。不要预先创建最终的 `restored` 目录：

```bash
sudo install -d -m 700 -o gatherspace -g gatherspace /srv/gatherspace-recovery
sudo -u gatherspace -- bash scripts/restore_system.sh \
  /srv/gatherspace-backups/gatherspace-20261202.zip \
  /srv/gatherspace-recovery/restored --start
```

**Windows PowerShell：**

```powershell
.\scripts\restore_system.ps1 -Bundle D:\Backups\gatherspace-20261202.zip -Destination C:\GatherSpace-Restored -Start
```

这条命令依次校验、解包、检查数据库、创建虚拟环境、安装锁定依赖，并在 `http://127.0.0.1:9874` 启动评审服务。恢复目录必须不存在；不会覆盖旧系统，也不会合并两套会员数据。

默认评审模式关闭后台定时任务与真实消息发送，保留原通知状态，不把待发送消息标记为已发送或模拟发送。它只监听本机，方便先核对资料。没有 `--start` / `-Start` 时仅完成恢复和依赖安装。依赖安装中断时，已恢复数据保留，可直接对恢复目录的 `requirements.lock` 重新执行 pip 安装，无需重新恢复或删除原数据。

恢复后的目录：

```text
gatherspace-restored/
  application/          原版本源码、静态文件和脚本
    .env.local          新的 state 路径，真实发送默认关闭
    .venv/              新机器创建的虚拟环境
  state/                全部俱乐部数据及素材
  private/deployment.env  原始启动配置（如导出时提供）
  manifest.json         每个文件的大小、种类和 SHA-256
  restore-report.json   本次恢复时间、包 SHA-256 和结果
```

只校验文件、不解包：

```bash
sudo -u gatherspace -- python3 scripts/restore_system.py gatherspace-20261202.zip --verify-only
```

只解包、不安装依赖或启动：

```bash
sudo -u gatherspace -- python3 scripts/restore_system.py \
  gatherspace-20261202.zip /srv/gatherspace-recovery/restored
```

默认导出/解包上限 100 GiB、100,000 个文件。更大的可信安装可在导出和恢复命令同时传入 `--max-gib 200`（上限 1 PiB）；Linux 一键脚本同样接受 `--max-gib`，PowerShell 使用 `-MaxGiB 200`。这个防解包膨胀上限与后台的业务存储配额分别配置。超过 100,000 个文件的安装需先调整并测试工具的文件数与清单大小预算，不会静默遗漏文件。

所有路径必须可移植，拒绝 `..`、绝对路径、盘符路径、符号链接/Windows 目录联接、重复文件和清单外文件。逐文件校验通过且所有 SQLite 完整性检查成功后，临时目录才改名为目标目录。失败时不发布半套系统；发布时出现同名目录也不会覆盖。

## 核对与正式切换

1. 使用原俱乐部/平台密码登录，核对俱乐部数、会员、近期报名、未来排期、赛事、标签与权限。
2. 打开日常和赛事素材的原图/视频，检查个人收录；核对机器人绑定、定时规则和容量配置。
3. 在后台更新各俱乐部的公开访问地址。域名不变时通常无需修改群回调；主机/IP/端口改变时，在各群更新回调链接。迁移包保留原回调令牌和发送密钥。
4. 检查旧通知队列中的 `pending` / `sending` / `unknown` 记录，决定是否发送或取消。恢复保留这些状态；开启正式模式会继续运行调度，不会自动判断历史消息是否仍需补发。
5. 最终切换前再次停止旧系统，导出最终增量期间的**完整包**，恢复到另一个新目录；避免评审期间旧系统新增的报名丢失。两个系统不可同时接收同一机器人回调或同时播报。
6. 配置 HTTPS/反向代理、开放应用端口并建立服务；只在确认切换后显式开启正式模式。

Linux 正式启动（保持原系统已停止）：

```bash
sudo -u gatherspace -- /srv/gatherspace-recovery/restored/application/.venv/bin/python \
  /srv/gatherspace-recovery/restored/application/scripts/run_restored.py \
  --host 0.0.0.0 --port 9874 --enable-live
```

Windows：

```powershell
C:\GatherSpace-Restored\application\.venv\Scripts\python.exe `
  C:\GatherSpace-Restored\application\scripts\run_restored.py `
  --host 0.0.0.0 --port 9874 --enable-live
```

正式进程应使用单工作进程；`run_restored.py` 固定 `workers=1`。启动器清除继承的 `ROBORT_` 进程变量，使用恢复目录中的配置，避免误指向旧数据目录。Linux 的 systemd 服务设置 `User=gatherspace`、`Group=gatherspace`、`WorkingDirectory=.../application`、`Restart=on-failure`；`ExecStart` 使用上面的 Python 绝对路径及参数，**不包含 `sudo -u gatherspace --` 前缀**。恢复与服务账户保持一致，避免以 root 生成应用数据。新服务没有通过核对前，保留旧机器与原迁移包作为回滚依据。

## 开发接口

`app.portability` 无 FastAPI、数据库 ORM 或外部依赖。

| 接口 | 职责 |
|---|---|
| `runtime_lease(state_root)` | 根应用整个 lifespan 持有；与离线导出互斥，子俱乐部无需重复持有 |
| `export_bundle(source, state, output, env_file=..., service_stopped=True)` | 离线复制所有数据库和文件；返回包身份及汇总 |
| `verify_bundle(bundle, max_bytes=..., max_files=...)` | 不解包、不执行，验证清单与全部内容 |
| `restore_bundle(bundle, destination, max_bytes=..., max_files=...)` | 新目录恢复、完整性校验和安全启动配置 |

维护新模块时，业务持久数据应放在 state 中并使用相对素材路径；不要把用户文件藏在源码或虚拟环境。新增外部数据库或对象存储时须先扩展迁移适配器及恢复测试，本工具当前完整支持 SQLite 与本地文件存储。
