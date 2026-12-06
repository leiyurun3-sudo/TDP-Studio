# 参与 TDP Studio 开发

Studio 的启动入口是 [start-studio.ps1](start-studio.ps1)。开发前先阅读[使用说明](studio/README.md)和[设计约束](studio/DESIGN.md)。从 main 创建功能分支。

## 启动隔离工作区

准备 Python 3.11+、Node.js 22+ 和 npm。在仓库根目录用 PowerShell 运行以下命令。

```powershell
./start-studio.ps1 -Setup -Demo -Port 9356 -Store ./local-data/dev-studio
```

打开 [本地开发工作区](http://127.0.0.1:9356/)。`-Setup` 安装依赖并编译界面，`-Demo` 生成模拟数据。用 Ctrl+C 停止服务。测试迁移或删除操作时使用独立的工作区副本，同时保留元数据、时钟文件和原片。

## 提交前检查

```powershell
$python = './studio/.venv/Scripts/python.exe'
& $python -m pytest studio/backend/tests -q
npm.cmd --prefix ./studio/frontend run build
& $python -m pip install playwright
$run = Get-Date -Format 'yyyyMMdd-HHmmss'
& $python studio/tests/verify_browser.py --output "./local-data/check-$run"
git diff --check
git status --short
```

浏览器验收需要本机安装 Chrome。可用 `--chrome` 指定可执行文件路径。每次使用新的输出目录。脚本启动独立服务并生成测试数据，验证页面操作和持久化结果。

## 设计与测试要求

- 按原片帧号保存时序答案和切片端点。帧号从 0 开始，切片两端均包含。逐帧时间来自原片 PTS。测试变帧率、首帧偏移和片段边界。
- 对齐关系属于样本通道，不改写原片或其他样本。对齐测试保留至少一个未用于选锚的事件，量化残差，并注明数据来源。
- 通道数量、槽位和业务标签由数据定义。样本、版本化标注定义及人员或模型给出的答案独立存储。新增控件时同步更新验证、渲染、比较、导出和测试。
- 写入操作检查引用完整性与版本冲突。存储格式变更添加旧工作区迁移和失败恢复测试。模拟算法与模拟素材应清楚标明。
- 界面改动验证快捷键、键盘焦点与小屏布局。性能数据记录硬件、样本规模、计时范围及重复次数。

## 提交与许可

在 PR 中说明问题、方案、复现步骤、实际测试结果和仍待验证的场景。交互改动附上脱敏截图。检查差异，移除本机路径、个人信息、凭据、媒体文件、工作区、缓存、构建产物和测试输出。

请只提交有权按 [MIT](LICENSE) 授权的 Studio 原创代码。引入依赖时复核原始许可并更新[第三方声明](THIRD_PARTY_LICENSES.md)。浏览器端不引入 GPL 或 AGPL 库。第三方时间轴与波形组件限 MIT、Apache-2.0 或 BSD-3-Clause。原私有仓库代码和数据的发布需单独取得权利人授权。
