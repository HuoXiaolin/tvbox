# TVBox 自动订阅

在 TVBox 或 OK影视的「设置 → 配置地址 / 点播」里，选择下面一条订阅。两种配置都内置同一份直播列表。以后刷新配置就能获取更新。

| 使用场景 | 订阅地址 |
| --- | --- |
| 免插件版，适合先试播 | https://raw.githubusercontent.com/HuoXiaolin/tvbox/tvbox-feed/lite.json |
| 完整版，含上游 JAR、JS 和 Python 站点 | https://raw.githubusercontent.com/HuoXiaolin/tvbox/tvbox-feed/config.json |
| 只订阅直播（TXT） | https://raw.githubusercontent.com/HuoXiaolin/tvbox/tvbox-feed/live.txt |
| 只订阅直播（M3U） | https://raw.githubusercontent.com/HuoXiaolin/tvbox/tvbox-feed/live.m3u |

[查看更新记录](https://github.com/HuoXiaolin/tvbox/actions/workflows/tvbox-auto.yml) · [查看已发布统计](https://raw.githubusercontent.com/HuoXiaolin/tvbox/tvbox-feed/status.json) · [成品历史](https://github.com/HuoXiaolin/tvbox/commits/tvbox-feed/)

## 更新逻辑

- 每天北京时间 02:23、08:23、14:23、20:23 计划执行。GitHub 排队时可能延迟。修改本目录或对应工作流也会触发更新。需要立即更新时，在 Actions 的「TVBox 自动订阅」页选择 Run workflow，分支选 master。
- 本仓库是 qist/tvbox 的 Fork。默认跟踪其 master 的 jsm.json、list.m3u、list.txt 和 tvboxtv.txt，免去手动同步 Fork。每次构建固定一个提交，检查相对路径和 spider.jar 的 MD5，把引用转换为同一提交的绝对地址。更新程序不执行这些插件。只在信任上游及扩展时使用完整版，MD5 用于检查文件一致性。
- 点播只对允许列表中的 HTTPS CMS 接口检查分类与影片列表。免插件版仅保留本次通过的 JSON、XML 站点。完整版还包含插件站点，部分需要客户端有 JS 或 Python 环境。检查结果不代表全片可播。
- 直播合并仓库三份列表和原配置中的两份中文列表。过滤部分非直播分组、设备参数、临时签名和内网链接，按频道分组去重，每个频道默认保留最多五条线路。自定义列表优先，其次是抽检通过的线路，同频道尽量使用不同主机。
- HLS 抽检仅请求指定域名的播放清单，每个域名最多两条，总计最多二十条。不下载视频分片。直播受地区、运营商、IPv6 与设备解码能力影响，单条无法播放时可切换线路。
- 成品独立写入 tvbox-feed 分支。未通过校验、点播或直播数低于下限、任一关键数量比上次发布减少超过 40% 时，任务失败并保留上一版本。不会强制推送。内容相同时不新增提交。

## 自定义

仅编辑 master 分支的 auto 目录。此仓库公开，请勿添加账号、密码、令牌、私有播放地址或其他敏感信息。仅使用有权使用的内容。

- [settings.json](settings.json) 中 upstream 和 branch 选择配置来源。若要只读本 Fork 的源文件，将 upstream 改为 HuoXiaolin/tvbox。
- preferredSite 设置首选点播站的 key。excludeSites 按 key 排除站点。extraSites 可添加自有站点，JSON 或 XML 接口还需把域名加入 cmsHosts。
- [extra.txt](extra.txt) 支持 TVBox 分组 TXT 或 M3U。playlists 可增加公开 HTTPS 列表。excludeGroups 控制不收录的分组。
- status.json 中 sites 是完整版站点数，cms 是免插件版站点数，channels 按分组与台名统计，lines 是去重后的地址数。playlists 列出各表合并前的条目数。hlsSampled 和 hlsPassed 表示抽检数和通过数。检查时间以 Actions 记录为准。

## 本地运行

需要 Git 和 Python 3.11 或更高版本，使用标准库。在仓库根目录运行以下命令。

~~~sh
python -m unittest discover -s auto -v
python auto/update.py --repository HuoXiaolin/tvbox --output ../tvbox-feed
~~~

若复刻到其他公开仓库，工作流会使用运行仓库的实际名称生成直播地址。请相应替换上方链接的仓库名，并检查 [GitHub Actions 的启用状态](https://docs.github.com/zh/actions/how-tos/manage-workflow-runs/disable-and-enable-workflows)。公开仓库连续 60 天无活动时，GitHub 可能停用定时任务。
