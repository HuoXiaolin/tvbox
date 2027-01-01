# TVBox 本机 Agent 周检交接

本程序由本机 Codex Agent 调用。请勿创建 Windows 计划任务、登录启动项、常驻服务或其他系统级定时器。

## 迁移到新电脑

1. 完整包名为 TVBox-Weekly-Portable.zip。解压到 Windows x64 的短路径，例如 D:\TVBoxWeekly。建议预留 20 GB 空间。根目录下应有 auto、android、linux、ffprobe.exe、ffmpeg.exe、alpine.tar.gz。仅源码包可以覆盖到完整包中升级，不能单独执行插件试播。
2. 检查 Git for Windows、Git Credential Manager、Python 3.11 以上版本。可以使用 Codex 随附的 Git 和 Python。让用户通过本机正常的 GitHub 登录流程授权对 HuoXiaolin/tvbox 的写入。不要复制旧机凭据、索取令牌或将授权信息写入文件。确认备份、成品分支可读。读取成功不能证明写入权限。
3. 在完整包根目录，通过 Codex 的本机终端执行以下检查。程序校验 Agent 工具调用上下文，普通直接启动会退出。这是防误启动措施，本机文件和仓库权限仍由 Windows 和 GitHub 管理。没有 Agent 运行环境时不要伪造标识。

```powershell
$python = (Get-Command python.exe -ErrorAction SilentlyContinue | Where-Object Source -NotMatch '\\WindowsApps\\' | Select-Object -First 1).Source
if (!$python) { $python = Join-Path $env:USERPROFILE '.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe' }
& $python -B -X utf8 .\auto\windows_weekly.py --check
Get-Content .\weekly.log -Encoding UTF8 -Tail 8
git ls-remote --heads https://github.com/HuoXiaolin/tvbox.git refs/heads/tvbox-feed refs/heads/tvbox-backup
```

4. 如需完整试播且不发布，可将 --check 换成 --preview。预览使用已有备份，只写本地 preview 目录。不要在宿主机直接运行上游插件。安卓模拟器和 Linux 虚拟机均由程序按需启动，耗时可能超过半小时。专用 ADB 使用端口 5127 和模拟器 5596，不要让其他程序占用这两个端口。
5. 先在原电脑停用名为“TVBox 本机主检测”的 Agent 自动化，再在新电脑检查同名任务，避免重复。若用户只让安装或检查，勿提前发布。用户确认迁移主机后，用 Codex 本地自动化功能安排每周一北京时间 02:23 执行一次。把下方任务中的目录改成新机实际路径。通知设为仅失败时提示，保留已有周报。周报与检测是分开的。没有本机 Agent 定时能力时告知用户，不要改用 Windows 定时。旧机不可用时核对 tvbox-feed 的 localWeek，避免本周重复发布。

## 本机 Agent 的任务内容

在本机执行 HuoXiaolin/tvbox 的每周主检测。工作目录 <新机解压目录>，先读 AGENTS.md。只通过本机 Codex Agent 直接运行 auto/windows_weekly.py --agent-run，使用 Python 3.11 以上版本并带 -B -X utf8，必要时使用 Codex 自带 Python。等待检测和正常推送完成，检查 weekly.log、last-success.json 和 GitHub 的 tvbox-feed/status.json。若本周已经成功则跳过。确认点播和直播都通过后由本机程序排序、筛选并更新原订阅。遇网络或环境问题先排查并在本轮重试，无法完成则保留已有订阅，交由 GitHub 的只新增备用更新。禁止创建 Windows 计划任务、登录启动项或常驻服务，不打印任何凭据或样片链接，不强推。

## 验收和故障排查

- 目标仓库 [HuoXiaolin/tvbox](https://github.com/HuoXiaolin/tvbox)，[订阅地址](https://raw.githubusercontent.com/HuoXiaolin/tvbox/tvbox-feed/config.json) 不变。新机不需要重新创建仓库或 GitHub 工作流。
- 本机读取当前和历史备份，全量试播直播和点播，按当前网络的实测结果筛选和排序，保留单列的登录入口及客户端工具。主程序会先检查远端有没有本周的本机成功标记。周次从北京时间周一 02:23 起算。订阅在两部分都完整通过数量保护后才发布。
- GitHub Actions 每周一北京时间 06:23 检查 tvbox-feed/status.json 的 localWeek。缺少本周本机成功标记才执行备用扫描，保留旧源和站内顺序，只追加通过的新源。手动云端发布也执行只追加。未联网或 Agent 未运行时，不能保证本机任务准时启动。之后 Agent 可在本周补跑，本机实测具有优先权。
- [发布状态](https://raw.githubusercontent.com/HuoXiaolin/tvbox/tvbox-feed/status.json) 里的 update.mode 为 local-primary 表示本机主发布，cloud-append 表示云端只追加。核对 localWeek、lastLocalAt 和提交记录。云端追加不能写本机成功标记。Git 失败时检查授权和网络，远端版本变化时重新读取后重试，不要强推。
- auto/windows_weekly.py 负责主流程，auto/windows_guests.py 负责试播，auto/weekly.py 处理周次和云端追加，auto/update.py 负责校验和输出。workflow/tvbox-auto.yml 是 GitHub 端 .github/workflows/tvbox-auto.yml 的副本。迁移无需修改工作流。
- 调整后可用以下命令运行离线回归并重新打包。打包器排除 Git 仓库、模拟器用户数据、签名密钥、历史执行记录和认证信息。完整包供本人换机使用，不要将依赖包上传公开仓库。

```powershell
$env:PATH = "$PWD;$env:PATH"
& $python -B -X utf8 -m unittest discover -s auto
& $python -B -X utf8 .\auto\windows_package.py --portable --output ..\TVBox-Weekly-Portable.zip
```
