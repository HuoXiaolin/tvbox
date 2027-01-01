# TVBox 本机 Agent 周检交接

使用源码包 TVBox-Weekly-Source.zip 即可迁移。依赖在首次安装时由本机 Codex Agent 按需下载，使用 Google Android Emulator 32.1.15、Android 13 x86_64 以及 QEMU 和 Alpine Linux。保持原订阅和云端备用工作流，不注册 Windows 计划任务、登录启动项或服务。

## 从源码接管

1. 在 Windows x64 电脑上，将源码包解压到可写的短路径，例如 D:\TVBoxWeekly。建议预留 20 GB 空间。新机首次安装通常需要下载约 1.8 GB，实际大小取决于已有工具。解压目录应有 AGENTS.md、HANDOFF.txt、auto 和 workflow。使用已授权的 Codex 本机终端，优先用 PowerShell 7。在 GitHub 仓库阅读本文件时，请先在独立目录解压源码包，或使用下方打包命令从 auto 生成新包。不要在 Git 工作树内直接安装大型工具。
2. 在解压根目录执行 Install 和 Check，等待完成并确认退出码为 0。安装器优先使用 Codex 自带或已有的 Python 和 Git。缺少时会下载便携版到项目内。无需全局安装、不修改系统 PATH。没有 Codex 工具调用环境时停止，不要伪造 Agent 标识。

```powershell
.\auto\agent.ps1 -Mode Install
.\auto\agent.ps1 -Mode Check
Get-Content .\weekly.log -Encoding UTF8 -Tail 8
```

3. Install 会验证运行工具和下载摘要。中断后重跑同一命令，会复用已验证的文件并尝试续传未完成的下载。如果遇到发布方移除文件或校验不符，保留现有订阅，报告具体失败的文件，勿关闭校验。安装器不能复制或生成个人 GitHub 授权。请用当前电脑的 Git 凭据管理器确认用户对 HuoXiaolin/tvbox 有写权限，必要时请用户在本机交互授权，不索取密码或令牌，不复制旧电脑凭据。读取公开仓库成功不能证明有写权限。
4. 仅用户需要时才做完整预览。执行 `.\auto\agent.ps1 -Mode Preview` 会从已有备份完整试播，结果仅写本机 preview。JAR 在专用安卓模拟器中运行，JS 和 Python 在独立 Linux 虚拟机中运行。勿将第三方插件直接载入宿主进程，确保本机 5127、5596 和 5597 端口空闲。
5. 用户确认接管周检后，先确认旧机同名 Agent 自动化已停用。检查新机有无同名自动化，用 Codex 本地自动化工具设置或更新「TVBox 本机主检测」，每周一北京时间 02:23 执行一次，故障时提醒，已有周报保持不变。启动命令见下方。若设备处于不同时区，请换算时间。若当前 Agent 无法配置本机自动化，请说明原因，勿改用 Windows 定时器。只要求安装、验收时不要提前发布。

## 给本机 Agent 的周检任务

在 <实际解压目录> 读取 AGENTS.md 并执行 `.\auto\agent.ps1 -Mode Weekly`。如有依赖缺失，先执行 `.\auto\agent.ps1 -Mode Install` 并重新检查。等待程序完成，核验 weekly.log、last-success.json 及 GitHub 的 tvbox-feed/status.json。若本周已成功则跳过。网络故障时排查并重试，无法完成时保留已发布订阅，交给 GitHub 备用流程。只由 Agent 启动，不创建 Windows 定时器，不打印凭据或临时媒体地址，不强推。

## 验收和故障排查

- 目标仓库 [HuoXiaolin/tvbox](https://github.com/HuoXiaolin/tvbox)，[订阅地址](https://raw.githubusercontent.com/HuoXiaolin/tvbox/tvbox-feed/config.json) 不变。新机不需要重新创建仓库或 GitHub 工作流。
- 本机读取当前和历史备份，全量试播直播和点播，按当前网络的实测结果筛选和排序，保留单列的登录入口及客户端工具。主程序会先检查远端有没有本周的本机成功标记。周次从北京时间周一 02:23 起算。订阅在两部分都完整通过数量保护后才发布。
- GitHub Actions 每周一北京时间 06:23 检查 tvbox-feed/status.json 的 localWeek。缺少本周本机成功标记才执行备用扫描，保留旧源和站内顺序，只追加通过的新源。手动云端发布也执行只追加。未联网或 Agent 未运行时，不能保证本机任务准时启动。之后 Agent 可在本周补跑，本机实测具有优先权。
- [发布状态](https://raw.githubusercontent.com/HuoXiaolin/tvbox/tvbox-feed/status.json) 里的 update.mode 为 local-primary 表示本机主发布，cloud-append 表示云端只追加。核对 localWeek、lastLocalAt 和提交记录。云端追加不能写本机成功标记。Git 失败时检查授权和网络，远端版本变化时重新读取后重试，不要强推。
- auto/windows_weekly.py 负责主流程，auto/windows_guests.py 负责试播，auto/weekly.py 处理周次和云端追加，auto/update.py 负责校验和输出。workflow/tvbox-auto.yml 是 GitHub 端 .github/workflows/tvbox-auto.yml 的副本。迁移无需修改工作流。
- 调整后在源码包根目录执行以下命令可重新生成源码迁移包。选择当前可用的 Python 3.11 以上版本。仓库内也可从仓库根目录执行相同打包命令。

```powershell
python -B -X utf8 auto/windows_package.py --output ../TVBox-Weekly-Source.zip
```

仅需离线迁移且已有完整依赖时，可另加 --portable。完整离线包供本人备用，不要上传模拟器、虚拟机、认证文件或运行日志。源码包中的 auto/windows_deps.json 和 auto/windows_trees.json 记录归档与安装后内容校验值，auto/guest/android-deps.sha256 记录 Java 依赖摘要。