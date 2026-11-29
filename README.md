# <img src="https://github.com/yuantt812/lab-procurement/releases/download/v1.0.0/repository-cover.png" alt="机房采购核验助手" width="100%">

一套给高校设备科用的采购工作台。仓管按调拨单验收设备，采购岗跟进拒收，项目负责人根据同一版库存、报价和施工排期，核对每间机房还能装多少个工位、要花多少钱。

**[课程报告 PDF](https://github.com/yuantt812/lab-procurement/releases/download/v1.0.0/course-report.pdf)**　·　[完整提交包](https://github.com/yuantt812/lab-procurement/releases/download/v1.0.0/course-submission.zip)　·　[运行与复现](docs/运行与复现.md)

[![到货清单和所选调拨单。四笔待签收，三笔到期未登记，一笔今日应到。点击查看完整界面。](https://github.com/yuantt812/lab-procurement/releases/download/v1.0.0/receiving-register.png)](evidence/followup/01-到货跟单.png)

## 两台显示器拒收之后

东楼考场、西楼制图室和实训工坊要分三批启用 **32 个工位**，批复预算是 **14,200 元**。调拨单 `TX-E` 送来四台显示器，开箱通电后只有两台合格。仓管在同一张回单上登记实收 4 台、合格 2 台、拒收 2 台。采购岗接手续办，调出库签认退回后办结。[看收货回单](evidence/followup/收货回单.pdf) · [看异常处理单](evidence/followup/异常处理单.png)

项目负责人随后按原施工班次重新测算。保住全部工位，需要多采购两台单价 545 元的显示器；如果预算必须守住，东楼就要少安排一个工位。

| 采购方案 | 东楼 / 西楼 / 工坊 | 可装工位 | 含税支出 | 预算差额 |
|:--|:--|--:|--:|--:|
| [原分单](evidence/receiving/R0-分单.csv) | 14 / 10 / 8 | 32 | 13,975 元 | 余 225 元 |
| [拒收后保住全部工位](evidence/receiving/R1-分单.csv) | 14 / 10 / 8 | 32 | 15,065 元 | 超 865 元 |
| [拒收后守住预算](evidence/receiving/R1-预算内备选.csv) | 13 / 10 / 8 | 31 | 14,102 元 | 余 98 元 |

这是教学台账的计划测算。逐行分单包含物料、运费和安装费，验收与退回留有独立记录。[查看两份方案的界面对照](evidence/receiving/核验对照.png)

## 在本机运行

在仓库根目录执行以下命令。便携版需要 Python 3.12（带 SQLite FTS5），安装依赖后即可离线运行，无需 API 密钥。

```bash
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.lock
test -f .env || cp .env.example .env
python -m uvicorn lab.server:app --host 127.0.0.1 --port 18765
```

打开 [本机工作台](http://127.0.0.1:18765/)，在默认项目「跨楼联考机房保障」里选中 `TX-E` 即可走一遍上面的案例。便携版通过 `.env` 选择 SQLite 台账、厂家规格快照和本地制度索引。[配置示例](.env.example) · [手机界面](evidence/workflow/手机到货跟单.png)

## 核验怎样得出结论

DeepAgents 分别查采购台账、厂家接口规格和校内制度。求解器据此把兼容型号、交期、班次和供应商配额写入整数规划，再输出各房间的采购明细。每次运行保留所用台账版本、工具事件和生成文件。[专家调度](lab/agents.py) · [分单求解器](lab/solver.py)

课程实测使用 MySQL 只读台账、Exa 厂家检索、本地 SQLite FTS5 制度库和 Qwen3 路由。Tavily 与 RAGFlow 的验证范围是适配器契约测试。想核对一次完整调用，可以从原始记录一路查到成品。[工具事件](evidence/T3/events.jsonl) · [该次核验报告](evidence/T3/LAB-001-采购核验.md) · [适配器测试记录](evidence/adapter-contracts.txt)
