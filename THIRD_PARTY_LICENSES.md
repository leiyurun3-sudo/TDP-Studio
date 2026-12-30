# TDP Studio 第三方许可

[MIT 授权](LICENSE)覆盖 Studio 原创代码和相应文档。第三方软件、二进制组件、采集视频、数据集及标注保留各自的许可和权利归属。

## 多模态处理模块

[EmbodiedSense](https://github.com/leiyurun3-sudo/EmbodiedSense) 的本地文件适配、相机几何、点云和便携观测包代码位于 `embodiedsense/`，来自作者标为 0.5.0 的 MIT 工作树。[版权声明与完整许可](embodiedsense/LICENSE)随源码保留。Studio 调用其中的处理接口，提供复核视频、筛选记录、保留帧与标注样本的对应关系。

RGB-D 图像处理使用 OpenCV，LeRobot 分片读取使用 PyArrow，相机配置读取使用 PyYAML。上述库由 Python 包管理器安装；OpenCV 和 Apache Arrow 的主体代码使用 Apache-2.0，PyYAML 使用 MIT。所安装 wheel 附带的第三方声明仍分别适用。参考 [OpenCV 许可](https://github.com/opencv/opencv/blob/4.x/LICENSE)、[Arrow 许可](https://github.com/apache/arrow/blob/main/LICENSE.txt)及 [PyYAML 许可](https://github.com/yaml/pyyaml/blob/main/LICENSE)。

检验台场景、相机轨迹、时钟表、深度图和源于同一场景的参考扫描均由本项目的 `sensor_demo.py` 生成。README 中的预览截取自这个合成采集。TUM、ADVIO、LeRobot 与 KITTI 等名称用于说明可读格式或列举上游来源，用户自行提供的采集按各自条款使用。

## 浏览器端

根据 [npm 锁文件](studio/frontend/package-lock.json)和安装包内的许可文件核对。多轨时间轴、可视化切片和帧标记由 Studio 实现。

| 软件 | 用途 | 许可 |
| --- | --- | --- |
| [React、React DOM、Scheduler](https://github.com/facebook/react/blob/v18.3.1/LICENSE) | 界面运行时 | MIT |
| [Lucide React](https://lucide.dev/license) | 图标 | ISC，源自 Feather 的部分为 MIT |
| [js-tokens](https://www.npmjs.com/package/js-tokens)、[loose-envify](https://www.npmjs.com/package/loose-envify) | React 的间接依赖 | MIT |
| [Vite](https://github.com/vitejs/vite)、[React 插件](https://github.com/vitejs/vite-plugin-react)、[React 类型定义](https://github.com/DefinitelyTyped/DefinitelyTyped) | 构建、开发及类型检查 | MIT |
| [TypeScript](https://github.com/microsoft/TypeScript) | 编译器 | Apache-2.0 |
| [Tailwind CSS](https://github.com/tailwindlabs/tailwindcss)、[PostCSS](https://github.com/postcss/postcss)、[Autoprefixer](https://github.com/postcss/autoprefixer) | 样式构建工具 | MIT |
| [caniuse-lite](https://github.com/browserslist/caniuse-lite) | 构建工具使用的浏览器兼容性数据 | CC-BY-4.0 |

本次锁文件中，除项目自身外的 186 个条目均声明了许可，未发现 GPL 或 AGPL 条目。表格列出主要组件。更新锁文件后，重新检查间接依赖和安装包附带的声明。

## Python 服务与测试

[依赖约束](studio/backend/requirements.txt)允许安装不同的小版本。以下许可依据本次 Windows 环境安装的软件包元数据整理。

| 软件 | 用途 | 许可 |
| --- | --- | --- |
| [FastAPI](https://github.com/fastapi/fastapi)、[Pydantic](https://github.com/pydantic/pydantic) | 路由与模型验证 | MIT |
| [Starlette](https://www.starlette.io/)、[Uvicorn](https://www.uvicorn.org/) | HTTP 与 ASGI | BSD-3-Clause |
| [python-multipart](https://github.com/Kludex/python-multipart) | 表单上传 | Apache-2.0 |
| [PyAV](https://github.com/PyAV-Org/PyAV) | 帧、时间戳和媒体容器 | BSD-3-Clause，原生库另列 |
| [filelock](https://github.com/tox-dev/filelock)、[jsonschema](https://github.com/python-jsonschema/jsonschema) | 文件锁与答案验证 | MIT |
| [NumPy](https://github.com/numpy/numpy) | 数组计算 | BSD-3-Clause，2.5.5 同时列出 0BSD、MIT、Zlib 和 CC0-1.0 |
| [pytest](https://github.com/pytest-dev/pytest)、[HTTPX](https://www.python-httpx.org/) | 后端测试 | MIT、BSD-3-Clause |
| [Playwright Python](https://github.com/microsoft/playwright-python) | 可选浏览器验收工具 | Apache-2.0，测试调用本机另装的 Chrome |

### 媒体库与分发

本次 Windows 环境的 PyAV 19.0.2 随包提供 FFmpeg 动态库。`avcodec_license()` 返回 `LGPL version 3 or later`。编译配置启用了 `libx264`、`libx265`，包中也含对应 DLL。演示素材生成器调用 `libx264`。这项检查只描述该构建，不能据此确定所有编码器的分发条件。

发布安装包、容器或离线环境时，逐项复核实际构建选项、附带的动态库和许可，保留要求的版权声明，按适用条款提供相应源码或获取方式。尤其检查 [FFmpeg 的 LGPL/GPL 说明](https://ffmpeg.org/legal.html)、[x264](https://www.videolan.org/developers/x264.html)、[x265](https://www.videolan.org/developers/x265.html) 以及 NumPy wheel 附带的数学库。源码仓库不附带这些二进制文件。

## 浏览器运行时版权声明

分发编译后的前端时，请一并保留以下声明及实际构建中其他组件的许可文件。

### React、React DOM、Scheduler、js-tokens、loose-envify、Feather

```text
MIT License

Copyright (c) Facebook, Inc. and its affiliates.
Copyright (c) 2014, 2015, 2016, 2017, 2018 Simon Lydell
Copyright (c) 2015 Andres Suarez <zertosh@gmail.com>
Copyright (c) 2013-2022 Cole Bemis

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

### Lucide React

```text
ISC License

Copyright (c) for portions of Lucide are held by Cole Bemis 2013-2022 as part of Feather (MIT). All other copyright (c) for Lucide are held by Lucide Contributors 2022.

Permission to use, copy, modify, and/or distribute this software for any
purpose with or without fee is hereby granted, provided that the above
copyright notice and this permission notice appear in all copies.

THE SOFTWARE IS PROVIDED "AS IS" AND THE AUTHOR DISCLAIMS ALL WARRANTIES
WITH REGARD TO THIS SOFTWARE INCLUDING ALL IMPLIED WARRANTIES OF
MERCHANTABILITY AND FITNESS. IN NO EVENT SHALL THE AUTHOR BE LIABLE FOR
ANY SPECIAL, DIRECT, INDIRECT, OR CONSEQUENTIAL DAMAGES OR ANY DAMAGES
WHATSOEVER RESULTING FROM LOSS OF USE, DATA OR PROFITS, WHETHER IN AN
ACTION OF CONTRACT, NEGLIGENCE OR OTHER TORTIOUS ACTION, ARISING OUT OF
OR IN CONNECTION WITH THE USE OR PERFORMANCE OF THIS SOFTWARE.
```
