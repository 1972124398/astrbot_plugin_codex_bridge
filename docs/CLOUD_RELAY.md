# 云中继

在同一台设备运行 Codex 和 AstrBot 时，原有本机工作流可以直接使用。额外设备用独立汇报程序把自己的 Codex App 进度和结果发布到云中继。目标 AstrBot 安装「云中继」和 Codex Bridge 2.8.0+，按 `codex.report` 路由交给 Codex Bridge，并沿用已有的后台事件处理。

[AstrBot 云中继插件](https://github.com/1972124398/astrbot_plugin_cloud_relay) · [云端中继程序](https://github.com/1972124398/astrbot-cloud-relay)

## 额外设备

在与 Codex App 相同的系统账户下解压此包，保持 Codex App 打开。Python 需要 3.11 或以上版本。请在服务器上为这台设备发放 `--topic codex.report` 的发布凭据，将凭据存进只有当前账户可读的 `data/relay.token`。

```bash
python -m pip install -r requirements.txt
python cloud_reporter.py --data-dir data/cloud-reporter run --url https://relay.example.com/cloud-relay --token-file data/relay.token
```

把示例 URL 换成实际的云中继入口。Windows PowerShell、Linux 和 macOS 可运行以上命令。原生 Codex App 通道的可用性取决于此设备的桌面版本与权限。首次启动先建立基线，随后报告本设备新发生的有效进度与结果。程序需要在每台额外设备上常驻，与 AstrBot 均通过出站 HTTPS 连接云端。

要开启定向派发，请按[云中继插件的配置说明](https://github.com/1972124398/astrbot_plugin_cloud_relay#定向派发到指定设备)发放独立凭据。`relay.token` 是设备发布凭据，默认收件箱指向 AstrBot，发布主题包括 `codex.report` 和 `codex.task.update`。`task-consumer.token` 是设备任务收件凭据，收件箱只供这一台设备消费。`--task-source` 填 AstrBot 任务发布凭据的身份名称。

```text
python cloud_reporter.py --data-dir data/cloud-reporter run --url https://relay.example.com/cloud-relay --token-file data/relay.token --consumer-key-file data/task-consumer.token --task-source astrbot-task-sender
```

在 AstrBot 管理员私聊可以说「列出 Codex 设备」，再说「让笔记本上的 Codex 做一个离线计时器」。Agent 使用配置中的设备 ID 进行派发，可用该设备返回的聊天 ID 继续开发。省略设备时走本机。远程任务领取前的有效期为 24 小时，一台设备运行一个工作进程并保留同一个 `--data-dir`。

任务完成后，AstrBot 在原会话接收内部结果事件。用户可以问「刚才那个小东西做得怎么样，把文件发我」。Bridge 记录本轮在 `outputs/` 下产生的实际文件，管理员可通过原会话的 Agent 获取，具体文件发送能力取决于消息平台。远程单任务随回执传输至多 48 KiB 的文件，其余成果留在执行设备工作目录。已有 `desktop_url` 宿主机连接可回传文字结果。直接取文件支持同机通道和设备上的云端执行器。

可以从另一个终端向同一发件箱写入一条测试汇报：

```bash
python cloud_reporter.py --data-dir data/cloud-reporter notify "这台 Codex 设备已接入云中继"
```

如用 MCP 汇报，安装 `requirements-mcp.txt` 后运行原来的 `codex_mcp.py`，在 MCP 服务环境变量中把 `ASTRBOT_CODEX_CLOUD_REPORT_DIR` 指向上述发件箱目录的绝对路径。`astrbot_notify` 会把消息写进本机发件箱，由常驻汇报程序补传。`astrbot_status` 在这个模式下报告发件箱的排队和拒收计数。收件会话由 AstrBot 配置端决定。

## 同机汇报和云端副本

Codex Bridge 的 `cloud_relay_url` 默认为空，当前设备只走本地。需要同时留一份到云端时，配置云中继 URL 和该设备独有的 `cloud_relay_key`。本地流程继续运行，云端副本进入独立的 SQLite 发件箱，恢复网络后自动补传。通过本地 `/status` 的 `cloud_relay` 字段可以查看队列和错误。

如果云端副本回到同一台 AstrBot，在「云中继」的 `ignore_sources` 填入本机发布凭据的身份名称，避免重复处理。其他设备的消息保留来源标识，默认走 `/codex_bind` 绑定的私聊。「云中继」里也可以为该主题指定显式 AstrBot 会话。
