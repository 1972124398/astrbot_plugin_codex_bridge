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

可以从另一个终端向同一发件箱写入一条测试汇报：

```bash
python cloud_reporter.py --data-dir data/cloud-reporter notify "这台 Codex 设备已接入云中继"
```

如用 MCP 汇报，安装 `requirements-mcp.txt` 后运行原来的 `codex_mcp.py`，在 MCP 服务环境变量中把 `ASTRBOT_CODEX_CLOUD_REPORT_DIR` 指向上述发件箱目录的绝对路径。`astrbot_notify` 会把消息写进本机发件箱，由常驻汇报程序补传。`astrbot_status` 在这个模式下报告发件箱的排队和拒收计数。收件会话由 AstrBot 配置端决定。

## 同机汇报和云端副本

Codex Bridge 的 `cloud_relay_url` 默认为空，当前设备只走本地。需要同时留一份到云端时，配置云中继 URL 和该设备独有的 `cloud_relay_key`。本地流程继续运行，云端副本进入独立的 SQLite 发件箱，恢复网络后自动补传。通过本地 `/status` 的 `cloud_relay` 字段可以查看队列和错误。

如果云端副本回到同一台 AstrBot，在「云中继」的 `ignore_sources` 填入本机发布凭据的身份名称，避免重复处理。其他设备的消息保留来源标识，默认走 `/codex_bind` 绑定的私聊。「云中继」里也可以为该主题指定显式 AstrBot 会话。

此版本的 Codex 云端适配器负责汇报。已有同机与宿主机控制方式照常使用。
