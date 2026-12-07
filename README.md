# TDP Studio

本地运行的多机位视频对齐与标注工作台。把同一事件在不同镜头中的画面选为锚点，按原片逐帧时间戳同步回放。可以在统一时间轴上记录动作、比较人工与算法答案，并导出训练或复核所需的数据。

![模拟双机位对齐与标注工作台](studio/docs/dual-view.png)

## 快速启动

Windows 需要 Python 3.11+、Node.js 22+ 和 npm。在 PowerShell 中运行下面的命令。

```powershell
git clone https://github.com/leiyurun3-sudo/TDP-Studio.git
cd TDP-Studio
./start-studio.ps1 -Setup -Demo -Store ./local-data/demo
```

打开 <http://127.0.0.1:9355/>。演示视频和模拟任务在本机生成。下次启动运行 `./start-studio.ps1 -Store ./local-data/demo`。

## 从原片到标注

1. 导入 MP4、MOV 或 WebM，选择整段视图或创建逻辑切片。原始视频和逐帧时钟分开存储。
2. 将多个切片组装成样本，通过事件锚点、轨道拖动或偏移微调同步视角。
3. 在原片上标记球心、球员框、折线和场区，跨帧复用对象 ID，并记录分类、关键帧、区间或重复事件。支持跨字段验证、HTTP 算法预标注、跳过和追加作废记录。
4. 跨数据集共享样本，冻结成员名单。按数据集检查覆盖率、分类一致率、关键帧误差和时间区间重叠率。
5. 将同源素材分到同组，按策略选取结果。保存交付清单，重放 JSON、JSONL 或 CSV 并查看后续作废提示。

[真实网球案例](studio/docs/tennis-matches.zh-CN.md) · [空间标注流程](studio/docs/annotation-workflows.zh-CN.md) · [操作指南](studio/README.md) · [数据模型和算法接口](studio/DESIGN.md) · [测试记录与复验命令](studio/VERIFICATION.md) · [贡献指南](CONTRIBUTING.md)

项目原创代码采用 [MIT 许可](LICENSE)。外部依赖及素材按其各自许可使用，详见[第三方许可](THIRD_PARTY_LICENSES.md)。
