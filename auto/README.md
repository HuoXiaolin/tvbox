# TVBox 自动订阅

在 TVBox 或 OK影视的「设置 → 配置地址 / 点播」里，选择下面一条订阅。完整版和免插件版内置同一份直播列表。完整版还包含登录入口和客户端工具，在原地址刷新即可使用。

| 使用场景 | 订阅地址 |
| --- | --- |
| 免插件版，适合先试播 | https://raw.githubusercontent.com/HuoXiaolin/tvbox/tvbox-feed/lite.json |
| 完整版，允许加入试播通过的 JAR、JS 和 Python 站点 | https://raw.githubusercontent.com/HuoXiaolin/tvbox/tvbox-feed/config.json |
| 登录入口单独订阅，当前有 8 个网盘 | https://raw.githubusercontent.com/HuoXiaolin/tvbox/tvbox-feed/cloud.json |
| 客户端工具单独订阅，包含配置中心、本地视频和手机推送 | https://raw.githubusercontent.com/HuoXiaolin/tvbox/tvbox-feed/tools.json |
| 只订阅直播（TXT） | https://raw.githubusercontent.com/HuoXiaolin/tvbox/tvbox-feed/live.txt |
| 只订阅直播（M3U） | https://raw.githubusercontent.com/HuoXiaolin/tvbox/tvbox-feed/live.m3u |

[更新记录](https://github.com/HuoXiaolin/tvbox/actions/workflows/tvbox-auto.yml) · [发布统计](https://raw.githubusercontent.com/HuoXiaolin/tvbox/tvbox-feed/status.json) · [点播测速](https://raw.githubusercontent.com/HuoXiaolin/tvbox/tvbox-feed/vod-quality.json) · [直播测速](https://raw.githubusercontent.com/HuoXiaolin/tvbox/tvbox-feed/quality.json) · [成品历史](https://github.com/HuoXiaolin/tvbox/commits/tvbox-feed/)

## 更新逻辑

- 每周一北京时间 02:23 计划执行一次。GitHub 排队时可能延迟。提交文件不会额外触发。需要立即更新时，在 Actions 的「TVBox 自动订阅」页选择 Run workflow，分支选 master。
- 每次扫描先读取已有的 [tvbox-backup 备份](https://github.com/HuoXiaolin/tvbox/tree/tvbox-backup)，尝试从 qist/tvbox 的 master 分支取得最新源文件，并合并自定义和外部列表。点播、直播试播任务都只从自己的仓库取配置和插件。订阅里的插件和脚本地址指向本仓库的固定提交，更新备份不会改变旧订阅所用的文件。
- 手动运行时，勾选 vod_only 只重测点播并沿用上次验证的直播列表。勾选 backup_only 会跳过上游和外部列表同步，使用自己的备份检测并发布。勾选 preview 会从已保存的备份试播，不写入任何分支。日常定时任务并行检查点播和直播，通过后自动更新原订阅。点播站点按检测结果写入 config.json 和 lite.json，同频道的直播线路按排名写入 live.txt 和 live.m3u。客户端下次拉取订阅时读到新顺序，仍显示旧内容时可刷新配置和直播列表。
- 手动勾选 `retry_unverified` 可单独复查上次未能验证的点播站。复查锁定上次发布时的备份提交并核对插件摘要、站点清单和已通过站点的配置。原有通过、未通过的试播记录和直播文件均保留，新通过的站点参与统一排序。配置不一致时停止发布，可手动执行一次完整检测。下次定时任务仍会跟踪最新提交并重测全部站点。
- 直播、点播和发布分别使用独立的临时运行器。检测没有仓库写入权限。安卓试播依赖会校验 SHA-256 后缓存，Maven 下载限流时会尝试备用源。发布前核对检测批次、文件摘要和原订阅版本，只提交指定的订阅和统计文件到 tvbox-feed 分支。
- 完整版站点数、直播频道数或线路数低于数量下限，或比上次同类检测减少超过 40%，会触发数量保护。免插件版至少要有 1 个站点通过，减少 3 个及以上且跌幅超过 40% 也会触发保护。
- 触发保护后，同一次 Actions 运行只对异常的一侧自动复测。首次等待 1 分钟，仍触发保护再等 3 分钟，最多复测两次。每轮都用本次锁定的备份重新试播和排序，与上次正式发布的数量比较。通过后立即停止复测，自动发布通过那一轮的结果。预览模式仍然只检测。
- 复测用尽、检测中断或文件校验失败时，该侧沿用已验证的旧版本，另一侧通过后仍会更新。两侧都失败时不发布。首次发布需两侧均通过。
- 查看 [发布统计](https://raw.githubusercontent.com/HuoXiaolin/tvbox/tvbox-feed/status.json) 中的 `liveCheck.checkedAt` 和 `vodCheck.checkedAt` 可确认最近一次写入订阅的直播、点播检测时间（北京时间）。各自的 `countRetries` 记录发布前触发保护的指标、本轮数量、上次发布数量和等待秒数，空列表表示首轮通过。`update.checked` 列出本次更新项，`update.kept` 列出沿用项。未发布的复测记录可在 Actions 日志中查看。

## 备份与历史线路

- 首次建立备份时读取 tvbox-feed 分支的历史发布记录，提取历史直播地址并尝试恢复对应版本的插件、站点配置和脚本。之后按播放地址合并直播。旧地址暂时失败也留在候选列表里，符合筛选条件的线路每周都重新试播。点播按站点标识、接口、扩展参数、请求头和脚本内容去重。同名站点使用不同接口或脚本时可保留备选，旧插件由对应资源包提供。
- `tvbox-backup/pool.json` 记录直播候选、来源版本和每份资源包的文件摘要。资源包保存去除敏感条目内容的 jsm.json、spider.jar、所引用的 JS、Python、JSON 和静态依赖。先比对配置声明的插件 MD5，再以 SHA-256 校验归档文件。摘要只能确认文件一致性，使用完整版和网盘版前请确认信任这些第三方扩展。
- 源仓库删除、暂不可达，或新插件和脚本未通过完整性检查时，保留已验证的备份并继续检测。账号信息、媒体分片和整段视频不在备份范围内。外部网站、登录服务和节目服务器仍需在线，备份无法恢复已关闭的服务。
- 在发布统计的 liveCheck、vodCheck 中查看 `backupRevision` 确认各自使用的备份提交。`backupMode` 为 synced 表示刷新成功，fallback 表示上游资源不可用时沿用备份，backup-only 表示主动跳过同步。`historyOnly` 记录历史补充的候选数。直播备份还会保留部分被分组规则排除的记录，这些记录不参加测速。

## 需要登录的入口

- 完整版把【网盘·需登录】入口集中排在测速通过的站点后面。cloud.json 只包含这一组和其他明确要求登录的入口，免插件版不收录它们。已识别的网盘包括阿里、夸克、UC、百度、迅雷、光鸭、天翼和 123 云盘。后续可识别配置中的登录标记、明确要求登录的站名以及符合规则的网盘插件。
- 每周从当前和历史配置中重新分类。登录入口不使用个人账号试播，不参加速度排序，单独计入 `vodCheck.loginEntries`。报告里的 accountRequired 代表需要用户登录，不能据此判断能否播放。请只在自己的客户端登录，勿将 Cookie、令牌或密码写入公开仓库。含敏感配置的条目仍然排除。

## 客户端工具

- 完整版的站点列表在登录入口之后依次列出【客户端工具】配置中心、本地视频、手机推送。工具版 `tools.json` 单独提供这三个入口。网盘版和免插件版不包含它们。
- 每次全检和单独复查都会从当前与历史资源包中按插件接口去重，保留手机推送所用的 `push_agent` 标识。工具不参与影片测速，报告中的 `clientTool` 表示客户端功能，发布数量单独记入 `vodCheck.toolEntries`。设备上的实际使用取决于客户端支持和本机权限。

## 点播全量检测

### 本机可播站点如何保留

每周任务继续试播全部候选站。云端也通过时，使用这次云端测速排序。云端未能通过、本机有成功解码记录时，使用上次本机样片数据参与排序，并在原订阅中保留该站。测速表中的 `localVerifiedAt` 是本机验证时间，`localFallback=true` 表示这次使用了本机记录，`cloudState` 和 `cloudReason` 记录云端结果。`status.json` 中的 `vodCheck.localVerified` 和 `vodCheck.localFallback` 分别统计本机验证总数和使用本机结果保留的数量。

[`vod-local.json`](./vod-local.json) 仅记录已校验的备份包标识、站点原始键、试播时间、抽测数和成功解码的测量值。相同站名换了接口、插件或脚本时，新版本须独立试播，原版本仍从本仓库的历史备份加载。备份缺失或记录异常会停止本轮点播发布。敏感配置、排除项、登录入口和客户端工具不适用这条保留规则。

GitHub 托管运行器无法测量家中网络。本机记录不会因云端连续失败自动到期，最近一次成功不保证今天仍然可播。以后本机重新实测后可替换对应记录，确认失效后从 `entries` 中删除该条即可恢复常规筛选。不要将账号、请求头、样片链接或临时令牌写入记录。

### 试播与排序

1. 每次遍历上游及自定义配置里的所有站点，包含上一轮未通过的站点。JSON、XML 接口依次检查分类、片单、影片详情和选集地址。JAR 插件在临时安卓模拟器内加载，JS、Python 插件在临时容器内运行。插件试播不传入个人账号或仓库密钥。登录入口和客户端工具分别保留。其余不能匿名验证的项目不进入订阅。
2. 首页未能提供足够样片时，扩展检测器尝试其他分类、子目录和搜索。逐部检查详情、选集和多个线路分组，支持多清晰度地址数组。每站取最多 3 部不同影片，每部最多试播两条候选线路。对支持的 HLS、DASH 视频分别取开头和中段的两个不同分片，每片最多读取 384 KiB。直连文件最多读取开头 768 KiB。使用 FFprobe 解码视频帧，只有片单或网页响应不能通过。需要额外解析、加密或格式不支持的内容可能无法验证。
3. 每部样片的候选线路都失败时，遇到超时、网络中断、服务器 5xx 或数据不完整，会选一条临时失败的线路复试一次。复试不增加样片总数。访问被拒绝或视频解码失败不会重复请求。有 2 至 3 部样片时至少 2 部要成功解码，只有 1 部时这 1 部必须通过。分片测速取两段中的较慢值。解码高度至少 720 像素算高清。首个媒体字节耗时不超过 4 秒且分片速度至少达到估算码率的 1.25 倍算流畅。站内超过半数实测影片同时满足两项，才归入流畅高清档。
4. 流畅高清优先，其次优先流畅，再考虑高清。同档按试播成功率、实测下载速度中位数、首包耗时和画面高度排序。完整版按此顺序输出通过的站点，免插件版只取其中的 JSON、XML 接口。试播失败和未能验证的条目不进入测速排名。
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

1. 合并三份仓库列表、两份中文列表、自定义列表和历史候选。先过滤非直播分组、设备参数、临时签名和内网地址等，再对每个独立的公开 HTTP(S) 候选地址进行检测。自定义线路同样检测。之前失败的线路在下次构建时重新参与。
2. 对 HLS 和支持的动态 DASH 清单读取两个不同的近期分片，每片最多取 384 KiB，使用 FFprobe 解码画面。HLS 多清晰度线路优先检查高分辨率版本，失败后尝试下一档，发布时保留原自适应地址。直接传输的 TS、FLV 等最多取 768 KiB。超时、无有效画面、重复分片、加密或格式不支持的线路均不进入新列表。
3. 分片流按较慢分片的下载速度及相对码率余量评估。两个分片的速度均达到估计码率的 1.25 倍、且首个媒体字节在 4 秒内返回，视作本次检测流畅。连续流按样本可播放时长与耗时之比判断，门槛为 0.95。高清要求实际解码高度至少为 720 像素。
4. 同一分组和台名下先按本机试播记录排序。每次都通过且流畅高清的在最前，接着是其他每次通过的线路、间歇可播的线路、本机没测过的新线路、仅云端通过的线路。同档根据本轮流畅度、清晰度、下载速度和首包耗时排序，每个频道保留前五条。频道分组顺序不变。TXT、M3U 和测速表的 rank 顺序一致。

每周扫描在 GitHub 托管运行器上执行，所有线路都要重新试播。本机记录只影响通过后的顺序。上周通过、本周未通过的线路仍在备份里等待下次检测。地区、运营商、IPv6 和解码设备都会影响实际播放，短样本通过无法保证全天流畅。

### 本机试播记录

- `quality.json` 的 `localPlayback` 表示本机通过、间歇可播、未测或失败，`localSmoothHd` 表示本机每次采样均达到流畅高清标准。本机测量时间见 `status.json` 的 `liveCheck.localCheckedAt`。周检只刷新云端结果，无法从 GitHub 测出家里的实时网速。
- 更换宽带或需要刷新本机结果时，可在有 Python 3.10+ 和 FFprobe 的电脑上运行 `python auto/local_live.py 路径/live.txt`。程序对给定的直播清单和 `extra.txt` 各地址去重后试播两轮，只在本地写入 `auto/live-local.json`。文件只记录测量时间、线路 ID 和分档。提交到 master 后，下次扫描会读取新记录。全网断开、没有一条通过时，程序保留旧记录。
- 本次新增候选来自 [liao-zc](https://github.com/liao-zc/iptv-live)、[ralph2009](https://github.com/ralph2009/live)、[bluefriendCN](https://github.com/bluefriendCN/set/blob/main/live.txt)、[Free-TV](https://github.com/Free-TV/IPTV/blob/master/playlists/playlist_china.m3u8)、[best-fan](https://github.com/best-fan/iptv-sources/blob/main/cn_all.m3u8)、[iptv-org](https://github.com/iptv-org/iptv/blob/master/streams/th.m3u) 等公开节目单。仅保存通过复核的具体地址，后续从本仓库独立复测。

## 自定义

仅编辑 master 分支的 auto 目录。此仓库公开，请勿添加账号、密码、令牌、私有播放地址或其他敏感信息。仅使用有权使用的内容。

- [settings.json](settings.json) 中 upstream 和 branch 选择配置来源。已有备份与来源绑定。只希望使用自己的备份时可选择 backup_only。
- excludeSites 按 key 排除站点。extraSites 可添加自有站点。vodCheck 中 titles 设置每站抽测影片数，minDecoded 设置通过所需的成功数，timeoutSeconds 设置单条媒体地址的试播超时。
- [extra.txt](extra.txt) 支持 TVBox 分组 TXT 或 M3U。playlists 可增加公开 HTTPS 列表。excludeGroups 控制不收录的分组。
- settings.json 的 liveCheck 控制并发数、同一源主机的并发数和单线路超时。maxLinesPerChannel 控制每个频道最多保留几条线路。
- status.json 中 sites 是通过试播的完整版站点数，不含登录入口和客户端工具，cms 是免插件版站点数，channels 按分组与台名统计，lines 是已发布线路数。liveCheck 下的 checked、passed、rejected、overLimit 分别为已检、通过、剔除和超过每频道上限的数量。hd、smoothHd 统计最终保留的高清、流畅高清线路。
- quality.json 中 mbps 为实际下载速度（Mbps），startupMs 为请求开始到首个媒体字节的毫秒数，headroom 为相对实时播放速度的倍数，id 对应原始播放地址 SHA-256 的前 16 位。检测时间见 Actions。

## 本地运行

离线测试需要 Python 3.11 或更高版本。安装带 ffprobe 的 FFmpeg 可运行视频帧解码测试。在仓库根目录运行以下命令。上游插件仅在 GitHub 托管的临时环境中试播，完整构建请从 Actions 启动。

~~~sh
python -m unittest discover -s auto -v
~~~

若复刻到其他公开仓库，工作流会使用运行仓库的实际名称生成直播地址。请相应替换上方链接的仓库名，并检查 [GitHub Actions 的启用状态](https://docs.github.com/zh/actions/how-tos/manage-workflow-runs/disable-and-enable-workflows)。公开仓库连续 60 天无活动时，GitHub 可能停用定时任务。
