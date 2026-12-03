# 物流协同多智能体项目

本项目模拟西安区域零担与仓配企业。企业、合同、承运商、仓储作业和询价均为固定种子生成的虚构示范数据。项目覆盖需求变化后的采购与产能推演、仓内作业和设备排班，以及带运力和出库核验的销售报价。先打开《交付说明.txt》和 data/eval/demo.txt 查看本版实际输出。

## 验证范围

离线交付验收通过 100 项检查和 82 个自动化测试。公开数据补充测试通过本机 HTTP 接口运行 12 个场景，其中 9 个符合全部预期。另 3 个场景暴露出离线文本解析器漏读“吨”的问题。同一票货写成 368.5 公斤可以核价，写成 0.3685 吨会转为待确认。商品包装尺寸和毛重来自厂商公开资料，运价、库存和运力采用示范快照。真实业务上线仍需完成审批边界、生产数据与部署恢复验证。

[公开数据测试记录](validation/public-data/results.json) · [重放脚本](validation/public-data/run.py)

源码仓库使用 requirements.txt 中指定的依赖版本。Windows 离线 wheel 随交付 ZIP 分发，在仓库工作副本中执行离线安装或重新打交付包前，可将相应 wheel 放入 .wheels 目录。

## 一键重放

在本目录打开 PowerShell，使用已安装离线依赖的 Python 3.10 或更高版本。依赖版本、只读工具的独立解释器和服务启动方法见 docs/04-部署与离线运行.md。

```powershell
$env:PYTHONPATH = 'src'
$env:PYTHONUTF8 = '1'
$env:PYTHONDONTWRITEBYTECODE = '1'
python replay.py
python 自查.py
python 验收门禁.py
```

replay.py 在本项目下的隔离目录逐项执行下列四个入口，另行采集时延，保留原评分器的输出、生成数据摘要和源码摘要，将最新结果同步到 data/eval。单独运行前两个命令会更新本目录的当前示范快照或原始报告；提交验收前请运行完整重放。

```powershell
python -m logistics_ma.eval.build_data
python -m logistics_ma.eval.run_eval
python examples/review_demo.py
python -m pytest -q -p no:cacheprovider tests
```

有本地 FastMCP 环境时将 MCP_PYTHON 设为其 Python 可执行文件路径，一键重放将增加客户端/服务端协议验证。部署服务需要预装服务依赖和本地镜像。已验证范围见交付说明与运行记录。原始生成器、判分器、提示词及历史报告在 archive 下按版本归档。
