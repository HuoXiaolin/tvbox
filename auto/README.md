# TVBox 自动订阅

在 TVBox 或 OK影视的「设置 → 配置地址 / 点播」里，选择下面一条订阅。两种配置都内置同一份直播列表。以后刷新配置就能获取更新。

| 使用场景 | 订阅地址 |
| --- | --- |
| 免插件版，适合先试播 | https://raw.githubusercontent.com/HuoXiaolin/tvbox/tvbox-feed/lite.json |
| 完整版，含上游 JAR、JS 和 Python 站点 | https://raw.githubusercontent.com/HuoXiaolin/tvbox/tvbox-feed/config.json |
| 只订阅直播（TXT） | https://raw.githubusercontent.com/HuoXiaolin/tvbox/tvbox-feed/live.txt |
| 只订阅直播（M3U） | https://raw.githubusercontent.com/HuoXiaolin/tvbox/tvbox-feed/live.m3u |

[查看更新记录](https://github.com/HuoXiaolin/tvbox/actions/workflows/tvbox-auto.yml) · [查看已发布统计](https://raw.githubusercontent.com/HuoXiaolin/tvbox/tvbox-feed/status.json) · [逐条测速结果](https://raw.githubusercontent.com/HuoXiaolin/tvbox/tvbox-feed/quality.json) · [成品历史](https://github.com/HuoXiaolin/tvbox/commits/tvbox-feed/)

## 更新逻辑

- 每天北京时间 02:23 计划执行一次。GitHub 排队时可能延迟。提交文件不会额外触发。需要立即更新时，在 Actions 的「TVBox 自动订阅」页选择 Run workflow，分支选 master。
- 本仓库是 qist/tvbox 的 Fork。默认跟踪其 master 的 jsm.json、list.m3u、list.txt 和 tvboxtv.txt，免去手动同步 Fork。每次构建固定一个提交，检查相对路径和 spider.jar 的 MD5，把引用转换为同一提交的绝对地址。更新程序不执行这些插件。只在信任上游及扩展时使用完整版，MD5 用于检查文件一致性。
- 点播只对允许列表中的 HTTPS CMS 接口检查分类与影片列表。免插件版仅保留本次通过的 JSON、XML 站点。完整版还包含插件站点，部分需要客户端有 JS 或 Python 环境。检查结果不代表全片可播。
- 成品独立写入 tvbox-feed 分支。检测未跑完、点播或直播数低于下限、同一检测方式下关键数量比上次发布减少超过 40% 时，任务失败并保留上次成品。首次切换到全检时不与未验证的直播数量比较。不会强制推送。

## 直播全量检测

1. 合并三份仓库列表、两份中文列表和自定义列表。先过滤非直播分组、设备参数、临时签名和内网地址等，再对每个独立的公开 HTTP(S) 候选地址进行检测。自定义线路同样检测。之前失败的线路在下次构建时重新参与。
2. 对 HLS 和支持的动态 DASH 清单读取两个不同的近期分片，每片最多取 384 KiB，使用 FFprobe 解码画面。HLS 多清晰度线路优先检查高分辨率版本，失败后尝试下一档，发布时保留原自适应地址。直接传输的 TS、FLV 等最多取 768 KiB。超时、无有效画面、重复分片、加密或格式不支持的线路均不进入新列表。
3. 分片流按较慢分片的下载速度及相对码率余量评估。两个分片的速度均达到估计码率的 1.25 倍、且首个媒体字节在 4 秒内返回，视作本次检测流畅。连续流按样本可播放时长与耗时之比判断，门槛为 0.95。高清要求实际解码高度至少为 720 像素。
4. 同一分组和台名下优先流畅，再优先高清，同档结合下载速度、首包耗时和分辨率排序，保留前五条。频道分组顺序不变。TXT 的井号分隔顺序、M3U 的同名线路顺序以及测速表的 rank 一致。

检测来自 GitHub 托管运行器。受地区、运营商、IPv6、临时限流和设备解码能力影响，家中可播的线路在云端也可能失败。检测通过仅表示短样本有效，无法保证整天流畅。

## 自定义

仅编辑 master 分支的 auto 目录。此仓库公开，请勿添加账号、密码、令牌、私有播放地址或其他敏感信息。仅使用有权使用的内容。

- [settings.json](settings.json) 中 upstream 和 branch 选择配置来源。若要只读本 Fork 的源文件，将 upstream 改为 HuoXiaolin/tvbox。
- preferredSite 设置首选点播站的 key。excludeSites 按 key 排除站点。extraSites 可添加自有站点，JSON 或 XML 接口还需把域名加入 cmsHosts。
- [extra.txt](extra.txt) 支持 TVBox 分组 TXT 或 M3U。playlists 可增加公开 HTTPS 列表。excludeGroups 控制不收录的分组。
- settings.json 的 liveCheck 控制并发数、同一源主机的并发数和单线路超时。maxLinesPerChannel 控制每个频道最多保留几条线路。
- status.json 中 sites 是完整版站点数，cms 是免插件版站点数，channels 按分组与台名统计，lines 是已发布线路数。liveCheck 下的 checked、passed、rejected、overLimit 分别为已检、通过、剔除和超过每频道上限的数量。hd、smoothHd 统计最终保留的高清、流畅高清线路。
- quality.json 中 mbps 为实际下载速度（Mbps），startupMs 为请求开始到首个媒体字节的毫秒数，headroom 为相对实时播放速度的倍数，id 对应原始播放地址 SHA-256 的前 16 位。检测时间见 Actions。

## 本地运行

需要 Git、Python 3.11 或更高版本，以及带 ffprobe 的 FFmpeg。在仓库根目录运行以下命令。

~~~sh
python -m unittest discover -s auto -v
python auto/update.py --repository HuoXiaolin/tvbox --output ../tvbox-feed
~~~

若复刻到其他公开仓库，工作流会使用运行仓库的实际名称生成直播地址。请相应替换上方链接的仓库名，并检查 [GitHub Actions 的启用状态](https://docs.github.com/zh/actions/how-tos/manage-workflow-runs/disable-and-enable-workflows)。公开仓库连续 60 天无活动时，GitHub 可能停用定时任务。
