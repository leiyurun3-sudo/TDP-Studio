# 采集数据、时间与交付

## 生成示例

Windows 下 `start-studio.ps1 -Setup -Demo` 会生成原有模拟视频以及多模态检验台示例。后者来自 [sensor_demo.py](../backend/sensor_demo.py)，运行时绘制相机图像、计算光轴深度并按横移轨迹的二阶导数生成加速度。它使用自定义的合成时钟、合成标定和声明的重力方向。它还从第一帧的深度生成了可独立读取的 XYZ 参考扫描。示例批次在交付清单中标记为 `synthetic: true`。

在 Linux 或 macOS 上，从仓库根目录运行以下命令。首次安装依赖需要联网，运行示例只使用本地文件。

~~~sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r studio/backend/requirements.txt
(cd studio/frontend && npm ci && npm run build)
python -m studio.backend.sensor_demo
python -m uvicorn studio.serve:app --host 127.0.0.1 --port 9355
~~~

打开 [多模态数据台](http://127.0.0.1:9355/?page=sensors)。如需原有多机位教学样本，在启动服务前执行 `python -m studio.backend.seed_mock_data`。再次生成相同示例会复用已有采集与批次。

## 采集目录

默认将原始采集置于 `local-data/sensor-inputs/` 的子目录，工作区写入 `studio/data_store/`。可用环境变量 `TDP_SENSOR_INPUTS` 和 `TDP_STUDIO_STORE` 分别指定；Windows 启动脚本也可传 `-Inputs` 与 `-Store`。在页面填写相对于输入根目录的路径。处理过程只读源文件。

| 类型 | 输入 | 时间或单位依据 |
| --- | --- | --- |
| 已配准 RGB-D | `rgb.txt`、`depth.txt`、对应图像、相机 YAML。可附 `accelerometer.txt` | 图像索引保留原始秒数字符串，内部以整数纳秒匹配。相机配置声明内参、分辨率、每米深度计数和坐标系 |
| ADVIO 视觉惯性 | `frames.mov`、`frames.csv`、`accelerometer.csv`、`gyro.csv` | 相机采集时钟与各惯性流分别匹配。文件内视频 PTS 用于呈现。相机表的帧号从 1 起，工作台源帧号从 0 起 |
| LeRobot v3 示教 | `meta/info.json`、episode 索引、Parquet 和相机视频分片 | 状态与动作保留源值。episode 相对秒和分片视频内偏移分别保存；当前适配器按数据集声明的 FPS 与分片元数据定位 |
| 独立点云 | BIN、XYZ、PLY、PCD 或 NPY | 已知单位时可做米制裁剪和体素采样，并保留源点索引；未知单位可按原生坐标保存 |

RGB-D 使用已配准的深度对齐到 RGB，点投影在相机坐标系。惯性记录采用容差内最近邻，等距时选较早记录。正偏差表示校正后的惯性时刻晚于参考时刻。手动加常量偏移时需填写依据。时间残差体现采样时刻的距离；校验跨设备物理事件还需要独立的同步证据。

## 从筛选到标注

每批读取指定起始位置后的候选观测。可以按时间、有效深度比例、数值完整性、抽样步长和人工排除规则筛选。单批最多读取 240 条序列观测。三维交互预览最多显示 2,200 个采样点，交付数组保留筛选所得的全部几何量。

点击保留帧后打开视频标注，复核视频从第一条保留帧的采集时刻计时，逐帧呈现时间精确到微秒。被排除帧的源编号仍保存在选择记录中。标注台的「查看同步证据」能返回当前视频帧的源观测。

## 下载与读取

| 文件 | 内容 |
| --- | --- |
| `selection.jsonl` | 每条候选观测的源帧、时钟、测量引用、保留状态和原因。有多个原因时分别记录 |
| `aligned-imu.csv` | 含惯性流的采集，每条保留帧对应其最近源行、测量 XYZ、单位、有符号偏差；缺测字段保持空白 |
| `bundle/observations.jsonl`、`bundle/payloads/*.npz` | 每条保留观测的实际数组及角色映射，包括可用的 RGB、原始深度、点云、状态和动作 |
| `source-tables/`、`source-sha256.json` | 原始时钟表及参与处理的源文件校验值 |
| `review.mp4`、`tdp-annotations.json` | 复核视频与下载当时的工作区标注。没有保留帧时不会生成视频 |
| `cloud/` | 独立点云的坐标元数据与数组。米制处理输出 NPZ 和 PLY |
| `delivery-sha256.json` | 包内其余所有文件的 SHA-256 校验值 |

将下载的文件保存为 `capture.zip` 后，在仓库根目录运行 `python -m scripts.read_delivery capture.zip --verify --review-frame 3` 可离线读取第 3 号复核帧。读取数值程序可直接调用 [read_observation](../../scripts/read_delivery.py)，纳秒字符串应按整数解析。

## 复现与校验

`python -m pytest -q studio/backend/tests` 会在临时目录生成输入，检查整数时间、预设延迟、深度载荷、点索引、重复生成、交付内容及原工作台回归。README 内的截图来自同一生成器。启动仅含检验台示例的服务后，可用配有 Playwright 与 Chrome 的测试环境执行以下命令。

~~~sh
python studio/tests/preview_sensor_demo.py --output studio/docs/multimodal-workbench.png
~~~

格式参考见 [TUM RGB-D](https://cvg.cit.tum.de/data/datasets/rgbd-dataset/file_formats)、[ADVIO](https://github.com/AaltoVision/ADVIO) 和 [LeRobot v3](https://huggingface.co/docs/lerobot/en/lerobot-dataset-v3)。仓库所附示例来自本项目生成器。
