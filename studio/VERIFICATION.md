# Studio 验收记录 · 2026-12-06

Windows、Python 3.12、PyAV 19.0.2、系统 Chrome。本地独立工作区测试。自动化生成模拟数据，额外视频由操作者单独提供。截图仅含自生成素材。

## 本机回归

| 检查 | 结果 |
|---|---|
| Studio 后端 | 33 项通过 |
| 静态数据集、重复事件、算法草稿、交付重放 Chrome 实拍流程 | 通过，14 张截图，页面异常与控制台错误均为 0 |
| Ruff check、format 检查，TypeScript、Vite 生产构建 | 通过 |
| Chrome 五模块操作 | 通过，页面异常与控制台错误均为 0 |
| Chrome 大视频、VFR、预滚和布局切换复测 | 通过，11 个画面均与独立解码的目标帧最接近 |
| 1440 × 900 显示占比 | 双机位主副焦点 56.05%，四机位展开网格 55.31% |

面积按视频原始宽高比与显示区域计算，排除播放器额外留白，包含片源自带的黑边。画面核查把 Chrome 绘出的像素与 PyAV 解码的目标帧及前后各两帧比较。抽查 59.94 fps 原片第 119、247、531 帧，以及变帧率、负初始时间两份样例各自的第 5、17、31、46 帧。

快速切换布局曾偶发 Chromium 视频请求缓冲区不足。现在短视频在视图之间共享对象 URL，单个最多 32 MiB，活动池最多 96 MiB。超出时使用 Range，最后一个视图卸载后释放缓冲。浏览器验收保留错误检查。Windows 中止正在传输的请求时，服务端可能记录连接重置。后端测试有 Starlette 引用旧 AnyIO 别名的弃用警告。

### 对齐与结果检查

1. 在模拟案例选择两路首次亮灯帧 20、35，得到偏移 0 和 +400 ms。逐帧读取屏幕上烧录的序号和灯的像素。第二次亮灯未用于对齐，20 Hz 与 25 Hz 机位分别在样本 2.500 和 2.520 秒首次显示，差 20 ms。
2. 重载和导出后事件帧、通道偏移及来源样本一致。已有结果时验证旧样本保持不变，新样本独立作答。未作答样本可以原位更新。并发修订、过期的算法响应和受引用删除均有后端回归。
3. 从空工作区批量导入，拖选重叠切片，组装样本，复制定义，测试六类字段、快捷键和模拟算法。检查分类分歧与覆盖率，跳转待标样本，下载并解析三种导出。算法接口另有实际 HTTP 测试。
4. 早期切片校准实验（2026-12-05）采用 [Motoki0705 发布的片段](https://huggingface.co/datasets/Motoki098/tennis-lab-multiview-sample)与[公布的 SHA-256](https://huggingface.co/datasets/Motoki098/tennis-lab-multiview-sample/blob/main/SHA256SUMS)，素材按 CC BY-NC-ND 4.0 单独取得。发布者已同步原片。让 cam1 切片从第 24 帧开始，cam0 从第 0 帧开始，同取第 100 帧作为锚点。计算 cam0 偏移 +400.4 ms。读取 Chrome 的实际呈现时间，第 221、500、900 帧两机位分别同为 3.687017、8.341667、15.015000 秒。该测试测量切片恢复和播放器寻帧。实机时钟漂移及事件精度需另外用采集记录评估。

5. 变帧率区间测试包含 80 ms 与 40 ms 两帧。只标第一帧与两帧全标的时间重叠率为 2/3。交付测试覆盖名称快照、样本保护、引用校验及作废提示。

## 十份视频导入

耗时单位为 ms。对每个文件独立全解码一次，比对所有可呈现帧的 PTS。索引列为单独读取时间表的 5 次中位数。导入列为 5 个独立空工作区中的本机 HTTP 中位数，包含文件传输、摘要、索引、缩略图和持久化。不含浏览器下载与解码等待。

| 文件 | 可见帧数 | 像素全解码 | 时间索引 | HTTP 导入 |
|---|---:|---:|---:|---:|
| bbb_real.mp4 | 250 | 53.06 | 3.95 | 87.11 |
| cam0.mp4 | 1010 | 482.14 | 30.68 | 292.16 |
| cam1.mp4 | 1010 | 729.77 | 22.58 | 320.63 |
| edge_negative_pts.mp4 | 58 | 7.57 | 0.79 | 65.59 |
| edge_real_quicktime.mov | 90 | 24.80 | 3.47 | 88.29 |
| edge_vfr_phone.mp4 | 60 | 7.25 | 1.16 | 65.23 |
| flower_real.mp4 | 150 | 194.76 | 6.32 | 108.04 |
| flower_real.webm | 150 | 129.28 | 1.28 | 70.20 |
| people_real.mp4 | 596 | 277.64 | 7.88 | 132.36 |
| worker_real.mp4 | 4548 | 17102.40 | 81.28 | 266.49 |

十份时间表与独立全解码逐项相同。60 包的编辑表样例有 2 个预滚包和 58 个可见帧。75 秒样例本轮 HTTP 导入中位 266.49 ms，5 次均超过 150 ms。2026-12-05 的早期基线为 132.84 ms。两次运行间 CPU 与 I/O 负载未控制。

十份素材的工作区响应 6,371 字节，磁盘清单 6,388 字节。将相同时钟内联后响应为 124,107 字节。

## 复验命令

从仓库根目录执行。浏览器需要系统 Chrome 和 Playwright。指定新的输出目录防止覆盖历史证据。

```powershell
$p = "./studio/.venv/Scripts/python.exe"
& $p -m pip install playwright
& $p -m pytest studio/backend/tests -q
npm.cmd --prefix studio/frontend run build
& $p studio/tests/verify_browser.py --output local-data/check-01
```

如已取得对应文件，将 `$v` 改为本机素材目录。附加测试的输入要求见[像素比较脚本](tests/verify_playback.py)。

```powershell
$v = "local-data/real-videos"
& $p -m studio.tests.benchmark_media $v local-data/bench-01 --repeats 5
& $p studio/tests/verify_playback.py --scratch local-data --cam0 "$v/cam0.mp4" --cam1 "$v/cam1.mp4" --audio "$v/flower_real.mp4" --vfr "$v/edge_vfr_phone.mp4" --edits "$v/edge_negative_pts.mp4"
& $p studio/tests/verify_architecture_v3.py --output local-data/check-v3 --cam0 "$v/cam0.mp4" --cam1 "$v/cam1.mp4"
```
