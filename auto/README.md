# TVBox 自动订阅

在 TVBox 或 OK影视的「设置 → 配置地址 / 点播」里，选择下面一条订阅。两种配置都内置同一份直播列表。以后刷新配置就能获取更新。

| 使用场景 | 订阅地址 |
| --- | --- |
| 免插件版，适合先试播 | https://raw.githubusercontent.com/HuoXiaolin/tvbox/tvbox-feed/lite.json |
| 完整版，允许加入试播通过的 JAR、JS 和 Python 站点 | https://raw.githubusercontent.com/HuoXiaolin/tvbox/tvbox-feed/config.json |
| 只订阅直播（TXT） | https://raw.githubusercontent.com/HuoXiaolin/tvbox/tvbox-feed/live.txt |
| 只订阅直播（M3U） | https://raw.githubusercontent.com/HuoXiaolin/tvbox/tvbox-feed/live.m3u |

[更新记录](https://github.com/HuoXiaolin/tvbox/actions/workflows/tvbox-auto.yml) · [发布统计](https://raw.githubusercontent.com/HuoXiaolin/tvbox/tvbox-feed/status.json) · [点播测速](https://raw.githubusercontent.com/HuoXiaolin/tvbox/tvbox-feed/vod-quality.json) · [直播测速](https://raw.githubusercontent.com/HuoXiaolin/tvbox/tvbox-feed/quality.json) · [成品历史](https://github.com/HuoXiaolin/tvbox/commits/tvbox-feed/)

## 更新逻辑

- 每天北京时间 02:23 计划执行一次。GitHub 排队时可能延迟。提交文件不会额外触发。需要立即更新时，在 Actions 的「TVBox 自动订阅」页选择 Run workflow，分支选 master。
- 默认跟踪 qist/tvbox 的 master 分支。直播和点播分别锁定检测所用的上游提交，读取 jsm.json、list.m3u、list.txt 和 tvboxtv.txt，检查相对路径和 spider.jar 的 MD5，把引用转换为同一提交的绝对地址。MD5 只检查文件一致性。请在信任上游及扩展时使用完整版。
- 手动运行时，勾选 vod_only 只重测点播并沿用上次验证的直播列表。勾选 preview 只检测，不发布。日常定时任务并行检查点播和直播，通过后自动更新原订阅。点播站点按检测结果写入 config.json 和 lite.json，同频道的直播线路按排名写入 live.txt 和 live.m3u。客户端下次拉取订阅时读到新顺序，仍显示旧内容时可刷新配置和直播列表。
- 手动勾选 `retry_unverified` 可单独复查上次未能验证的点播站。复查锁定上次发布的上游提交并核对插件摘要、站点清单和已通过站点的配置。原有通过、未通过的试播记录和直播文件均保留，新通过的站点参与统一排序。配置不一致时停止发布，可手动执行一次完整检测。下次定时任务仍会跟踪最新提交并重测全部站点。
- 直播、点播和发布分别使用独立的临时运行器。检测没有仓库写入权限。安卓试播依赖会校验 SHA-256 后缓存，Maven 下载限流时会尝试备用源。发布前核对检测批次、文件摘要和原订阅版本，只提交指定的订阅和统计文件到 tvbox-feed 分支。
- 某一侧检测中断、低于数量下限或较上次同类检测减少超过 40%（完整版站点数、直播频道数或线路数），该侧保留上次已验证的结果，另一侧通过后仍会更新。免插件版至少要有 1 个站点通过，减少 3 个及以上且跌幅超过 40% 才触发数量骤降保护。两侧都失败时不发布。首次发布需两侧均通过。
- 查看 [发布统计](https://raw.githubusercontent.com/HuoXiaolin/tvbox/tvbox-feed/status.json) 中的 `liveCheck.checkedAt` 和 `vodCheck.checkedAt` 可确认最近一次写入订阅的直播、点播检测时间（北京时间）。`update.checked` 列出本次更新项，`update.kept` 列出沿用项。若整个任务未发布，统计文件也保持原样，可在 Actions 查看失败原因。

## 点播全量检测

1. 每次遍历上游及自定义配置里的所有站点，包含上一轮未通过的站点。JSON、XML 接口依次检查分类、片单、影片详情和选集地址。JAR 插件在临时安卓模拟器内加载，JS、Python 插件在临时容器内运行。插件试播不传入个人账号或仓库密钥。需登录的网盘、本地文件、推送等条目单独记录，无法匿名验证的项目不进入本次订阅。
2. 首页未能提供足够样片时，扩展检测器尝试其他分类、子目录和搜索。逐部检查详情、选集和多个线路分组，支持多清晰度地址数组。每站取最多 3 部不同影片，每部最多试播两条候选线路。对支持的 HLS、DASH 视频分别取开头和中段的两个不同分片，每片最多读取 384 KiB。直连文件最多读取开头 768 KiB。使用 FFprobe 解码视频帧，只有片单或网页响应不能通过。需要额外解析、加密或格式不支持的内容可能无法验证。
3. 每部样片的候选线路都失败时，遇到超时、网络中断、服务器 5xx 或数据不完整，会选一条临时失败的线路复试一次。复试不增加样片总数。访问被拒绝或视频解码失败不会重复请求。有 2 至 3 部样片时至少 2 部要成功解码，只有 1 部时这 1 部必须通过。分片测速取两段中的较慢值。解码高度至少 720 像素算高清。首个媒体字节耗时不超过 4 秒且分片速度至少达到估算码率的 1.25 倍算流畅。站内超过半数实测影片同时满足两项，才归入流畅高清档。
4. 流畅高清优先，其次优先流畅，再考虑高清。同档按试播成功率、实测下载速度中位数、首包耗时和画面高度排序。完整版按此顺序输出通过的站点，免插件版只取其中的 JSON、XML 接口。试播失败和未能验证的条目均不发布。
5. 仅 `vodCheck.audioSites` 中明确列出的 DJ、听书站点单独验证音频，至少两条不同曲目要各解码出 16 帧以上且时间跨度至少 1 秒。通过后标记为 `media=audio`，排在视频之后，不计入高清统计。影视站和直播始终要求有效视频帧。

在 vod-quality.json 中，rank 对应完整版顺序，tested 和 decoded 分别为该站实测与成功解码的影片数，mbps 和 startupMs 是成功样片的下载速度和首包耗时中位数。rejected 表示试播未达标，unverified 表示未能取得可试播的样片，两种情况都可在 reason 中查看原因。报告不保存临时影片链接。status.json 中 vodCheck 的 evaluated 为遍历条目数，tested 为实际取得媒体地址并发起试播的站点数。全量覆盖站点，影片采用抽样。云端测速受地区和网络影响，无法保证家中全片播放效果。

单独复查后，`vodCheck.recheck` 记录复查的条目数、实际试播数、恢复数、试播未通过数和仍未验证数。总计包含沿用的记录。测速表中有 `previousReason` 的行属于本次复查，可与当前状态对照。

CMS 片单和详情请求单次等待最多 10 秒，批量详情未提供足够的不同影片时，尝试逐片获取详情。标有 `probeLocation=local` 的站点由本地网络补测通过，保留的 `cloudReason` 表示云端未通过的原因。下次完整检测会重新评估这些站点，不固定保留。

| 未验证原因 | 含义 |
| --- | --- |
| noCatalog、emptyCategory、folderOnly | 未取得片单、分类无结果或只有目录 |
| noDetails、noEpisodes | 详情不可用或未提供选集 |
| emptyPlayer、noDirectMedia、nonHttp | 播放接口未返回可用的 HTTP(S) 地址 |
| needsParser、localPlayer | 需要额外解析或设备端代理 |
| timeout、http4xx、catalogNetwork | 访问超时、接口拒绝请求或网络异常 |
| protected、accountRequired、sensitiveConfig | 受保护内容、需登录或配置含敏感信息 |
| clientTool | 配置、推送或本地文件工具 |

## 直播全量检测

1. 合并三份仓库列表、两份中文列表和自定义列表。先过滤非直播分组、设备参数、临时签名和内网地址等，再对每个独立的公开 HTTP(S) 候选地址进行检测。自定义线路同样检测。之前失败的线路在下次构建时重新参与。
2. 对 HLS 和支持的动态 DASH 清单读取两个不同的近期分片，每片最多取 384 KiB，使用 FFprobe 解码画面。HLS 多清晰度线路优先检查高分辨率版本，失败后尝试下一档，发布时保留原自适应地址。直接传输的 TS、FLV 等最多取 768 KiB。超时、无有效画面、重复分片、加密或格式不支持的线路均不进入新列表。
3. 分片流按较慢分片的下载速度及相对码率余量评估。两个分片的速度均达到估计码率的 1.25 倍、且首个媒体字节在 4 秒内返回，视作本次检测流畅。连续流按样本可播放时长与耗时之比判断，门槛为 0.95。高清要求实际解码高度至少为 720 像素。
4. 同一分组和台名下优先流畅，再优先高清，同档结合下载速度、首包耗时和分辨率排序，保留前五条。频道分组顺序不变。TXT 的井号分隔顺序、M3U 的同名线路顺序以及测速表的 rank 一致。

检测来自 GitHub 托管运行器。受地区、运营商、IPv6、临时限流和设备解码能力影响，家中可播的线路在云端也可能失败。检测通过仅表示短样本有效，无法保证整天流畅。

## 自定义

仅编辑 master 分支的 auto 目录。此仓库公开，请勿添加账号、密码、令牌、私有播放地址或其他敏感信息。仅使用有权使用的内容。

- [settings.json](settings.json) 中 upstream 和 branch 选择配置来源。若要只读本 Fork 的源文件，将 upstream 改为 HuoXiaolin/tvbox。
- excludeSites 按 key 排除站点。extraSites 可添加自有站点。vodCheck 中 titles 设置每站抽测影片数，minDecoded 设置通过所需的成功数，timeoutSeconds 设置单条媒体地址的试播超时。
- [extra.txt](extra.txt) 支持 TVBox 分组 TXT 或 M3U。playlists 可增加公开 HTTPS 列表。excludeGroups 控制不收录的分组。
- settings.json 的 liveCheck 控制并发数、同一源主机的并发数和单线路超时。maxLinesPerChannel 控制每个频道最多保留几条线路。
- status.json 中 sites 是完整版站点数，cms 是免插件版站点数，channels 按分组与台名统计，lines 是已发布线路数。liveCheck 下的 checked、passed、rejected、overLimit 分别为已检、通过、剔除和超过每频道上限的数量。hd、smoothHd 统计最终保留的高清、流畅高清线路。
- quality.json 中 mbps 为实际下载速度（Mbps），startupMs 为请求开始到首个媒体字节的毫秒数，headroom 为相对实时播放速度的倍数，id 对应原始播放地址 SHA-256 的前 16 位。检测时间见 Actions。

## 本地运行

离线测试需要 Python 3.11 或更高版本。安装带 ffprobe 的 FFmpeg 可运行视频帧解码测试。在仓库根目录运行以下命令。上游插件仅在 GitHub 托管的临时环境中试播，完整构建请从 Actions 启动。

~~~sh
python -m unittest discover -s auto -v
~~~

若复刻到其他公开仓库，工作流会使用运行仓库的实际名称生成直播地址。请相应替换上方链接的仓库名，并检查 [GitHub Actions 的启用状态](https://docs.github.com/zh/actions/how-tos/manage-workflow-runs/disable-and-enable-workflows)。公开仓库连续 60 天无活动时，GitHub 可能停用定时任务。
