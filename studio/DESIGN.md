# TDP Studio 设计与接口

## 数据从哪里来，结果归谁

```mermaid
flowchart LR
  Source[上传视频] --> Scan[PyAV 包级 demux 和首帧预览]
  Scan --> Asset[RawAsset 元数据和 SHA 原片]
  Scan --> Clock[独立时钟与 JPEG]
  Asset --> Clip[ClipView 原片闭区间]
  Clip --> Slot[SampleChannel 槽位和偏移]
  Slot --> S[Sample]
  D[Dataset] --> S
  D --> F[AnnotationDefinition]
  Clock --> W[多轨时间轴与通道对齐]
  S --> W
  F --> UI[Schema 表单]
  W --> UI
  UI --> R[AnnotationResult]
  F --> Runner[Mock 或 HTTP Runner]
  S --> Runner
  Runner --> R
  A[Human / AI Annotator] --> R
  S --> R
  R --> V[统计、对比与导出视图]
```

1. 核心不依赖场景名称、固定关键帧、固定枚举或特定模型。标注定义支持绑定单个数据集或设为全局跨数据集复用（`dataset_id = null`），由四部分契约组成：标注项与 JSON Schema（七类控件，含面向长视频多动作的 `event_group` 重复事件组）、题目契约（`input_contract`）、判决规则（`guidelines`）及答案契约（`answer_contract`）与可选跨字段合法性规则（`strictly_increasing`、`non_decreasing`、`distinct_frames`、`same_slot`）。
2. 素材为唯一原始实体，对素材的读取通过素材视图（`ClipView`）表达：`view_kind = "full"` 为整段默认视图（`POST /api/assets/{id}/default-view`，无需先剪再标），`view_kind = "clip"` 为原片闭区间剪辑视图。样本由有序输入视图组成，通道偏移默认为 0，不强制跨视图同步。
3. 数据集支持通过 `sample_ids` 与 `frozen = true` 固化为静态集合，并通过 `source_dataset_id` 记录逻辑演化谱系；同一样本可被多个数据集收录，标注结果仅绑定 `(sample_id, definition_id, annotator_id)`，跨数据集自动共享，不归属单一数据集或素材。
4. 标注员属于领域层，人工与算法以独立 ID 提交，管理账号属于另一层。`AnnotationResult` 支持 `completed`、`skipped`（含必填跳过原因，不抹除他人有效提交）与 `voided`（追加留痕 `POST /api/results/{id}/void`，指向 `target_result_id`，绝不物理篡改原记录）三种处置态。
5. 调用执行与标注底座职责分离：提供只读交接包 `GET /api/samples/{id}/handoff`，并支持在 `POST /api/run` 与 `POST /api/run/draft` 中携带 `reference_result_ids`（例如把人工阶段标注作为动作质量判断算法的输入）。`POST /api/run/draft` 返回预标注草稿填入人工表单而不落库，仅经人工核对提交后才成为正式 `AnnotationResult`。
6. `GET /api/export` 默认排除已作废与已跳过记录，支持显式选取策略（`all`、`latest_per_sample`、`latest_per_annotator`）、审计包含开关（`include_skipped`、`include_voided`）以及按源素材 `sha256` 连通分量防数据泄漏分组（`split_group_by = source_asset`）。`POST /api/deliveries` 固化记录可追溯交付清单（`DeliveryManifest`），后续可通过 `GET /api/deliveries/{id}/export` 精确还原当时消费的样本与结果集合，并自动提示交付后新发生的作废审计事件（`voided_since_delivery`）。

## 时间轴

素材仅接受一个非封面视频轨。索引按呈现时间排序处理 B 帧，跳过空包和编辑表标记的预滚，缩略图只解出首个可用画面。非空包缺 PTS 或遇到重复 PTS 时重新解码校验。无法取得严格递增的时间表则拒绝导入。平均 FPS 仅用于显示。

保留原始最早时间 `pts_origin_s`。若首个可呈现时间仍为负，正向平移 `pts_shift_s`，使首帧对应浏览器起点。末帧终点按包或帧时长、流时长、容器时长、相邻间隔中位数依次选取。索引基准由 `clock` 标记。浏览器能否播放还取决于本机编解码支持。

对每路素材，设 P 为时钟表，b、e 为原片切片端点，a 为同一事件的原片帧号，δ 为偏移。

```text
事件距入点 dᵢ = Pᵢ[aᵢ] − Pᵢ[bᵢ]
事件对齐 δᵢ = dᵢ − min(d)
媒体起点 oᵢ = Pᵢ[bᵢ] + δᵢ
切片终点 zᵢ = Pᵢ[eᵢ+1] 或 media_end_s
样本时域 = [0, min(zᵢ − oᵢ))
媒体定位 = oᵢ + 样本时间
显示帧号 = 满足 Pᵢ[k] ≤ 媒体定位的最后一帧
```

单事件拟合常量偏移。对于不同采样频率，下一个共同事件仍可能落在不同帧边界。长期漂移需另外测量。手动改偏移会清除旧锚点。样本已有标注时另存派生样本，保留 `source_sample_id`。未作答样本允许原位更新，客户端携带 `expected_revision` 防止并发覆盖。

浏览器采用 `requestVideoFrameCallback` 的实际呈现时间驱动标记，旧浏览器回退到动画帧。播放进度差小于 15 ms 时保持原速，15 至 65 ms 之间微调 ±3%，更大偏差或主动定位时重新寻帧。倒放用离散寻帧。音轨波形按需解码，可单独开关。时间轴由本地 React、SVG 与浏览器 API 实现。

## 本地持久化

```text
workspace.json            元数据、切片、样本、定义、记录、执行器配置
media/<sha256>            原始字节
clocks/<sha256>.json      frame_times_s、media_end_s、PTS 原点和平移量
thumbnails/<sha256>.jpg   首帧预览
```

文件锁串行化修改，临时文件写完再替换清单。兼容迁移保留旧索引和 ID。备份时停止服务后复制整个目录。按需调用 `GET /api/assets/{id}/clock` 与 `GET /api/assets/{sha}/thumbnail`，两者均有一年 immutable 缓存。原片支持 Range 和一小时浏览器私有缓存。

## 算法接口

内置 `mock` 生成确定性的合法示例。外接服务在 `GET /api/runners` 中列为 `http_webhook`。从页面配置服务地址，等价于向 `PUT /api/runners/http_webhook` 提交 `{"url":"http://127.0.0.1:8765/predict"}`。空字符串停用。运行时向 `POST /api/run` 提交 sample_id、definition_id、annotator_id 和 runner。

服务收到 JSON POST。以下为结构示意，内部字段见[领域模型](backend/domain.py)。

```text
sample       样本元数据，包括 channels、revision
definition   规范、版本和 schema
media_refs   每路 {slot, clip, asset}，含帧区间、SHA 和相对媒体 URL
reference_results   本次明确选取的参考答案
```

执行器按受信任的本机服务地址或摘要解析媒体引用。选择参考答案时，所选标注随请求发往配置的执行器。响应为 JSON，例如 `{"answer":{"event":{"slot":"front","frame":42}}}`。服务端对答案与当前样本版本再作校验。调用失败或样本变动时不写结果。

默认仅本机地址。远程 HTTPS 源需在启动前列入 `TDP_STUDIO_WEBHOOK_ORIGINS`，多项以逗号分隔。发送前确认数据授权和受信任的媒体访问方式。禁止 URL 凭据与查询参数，禁止跳转，不继承系统代理。请求 I/O 超时 20 秒，响应上限 1 MiB。

## 统计与导出

用 `GET /api/stats?dataset_id=…` 限定统计范围。按定义、样本分别取最新有效人工与算法答案。分类一致率以双方均作答的分类字段对数为分母，多选按集合比较。关键帧只比较同槽位，分别统计绝对帧差和绝对 PTS 差的均值。时间区间重叠率 tIoU 等于交集时长除以并集时长。闭区间延续至结束帧的下一帧 PTS，末帧延续至原片终点。无可比字段时返回空值。

交付清单保存所选对象的名称快照。未保存名称的旧清单使用当前名称。被交付引用的样本须另存新版本后才能调整通道。新增的作废记录会随三种格式的重放结果输出。

`GET /api/export` 支持 dataset_id、definition_id、annotator_id、annotator_type、format 和 include_clock。只选数据集时包含未作答样本，增加定义或标注员筛选后保留有匹配答案的样本。JSON 返回关系清单，JSONL 每行一个样本，CSV 适合表格核查。删除引用冲突和覆盖历史结果返回 409。API 入口见[路由](backend/main.py)。

## 设计参考与验证

多机位组织参考 [FiftyOne grouped datasets](https://docs.voxel51.com/user_guide/groups.html)，外部预测接口参考 [Label Studio](https://labelstud.io/guide/ml)，时间轴参考 [Rerun](https://rerun.io/docs/logging-and-ingestion/data-model/timelines)。[界面截图与快捷键](README.md) · [完整性能测试](VERIFICATION.md)
