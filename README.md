# <img src="docs/assets/repository-cover.png" alt="机房采购核验助手" width="100%">

一套给高校设备科用的采购工作台。仓管按调拨单验收设备，采购岗跟进拒收，项目负责人根据同一版库存、报价和施工排期，核对每间机房还能装多少个工位、要花多少钱。

**[浏览器实测](evidence/browser-results.json)**　·　[三源采购单](evidence/T3/LAB-001-采购核验.md)　·　[运行与复现](docs/运行与复现.md)　·　[服务架构](docs/assets/architecture.svg)

[![到货清单和所选调拨单。四笔待签收，三笔到期未登记，一笔今日应到。点击查看完整界面。](docs/assets/receiving-register.png)](evidence/followup/01-到货跟单.png)

## 两台显示器拒收之后

东楼考场、西楼制图室和实训工坊要分三批启用 **32 个工位**，批复预算是 **14,200 元**。调拨单 `TX-E` 送来四台显示器，开箱通电后只有两台合格。仓管在同一张回单上登记实收 4 台、合格 2 台、拒收 2 台。采购岗接手续办，调出库签认退回后办结。[看收货回单](evidence/followup/收货回单.pdf) · [看异常处理单](evidence/followup/异常处理单.png)

项目负责人随后按原施工班次重新测算。保住全部工位，需要多采购两台单价 545 元的显示器。如果预算必须守住，东楼就要少安排一个工位。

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

2026 年 12 月 26 日的 T3 直接调用了 **MySQL、RAGFlow 和 Tavily**。DeepSeek Flash 只返回意图和首查型号，金额由本机整数规划求解。网页从点击到终态用时 5.481 秒，完成 3 次专家委派、6 次业务工具调用。LAB-001 有 22 个工位可按期安装，含税 12,082 元，结余 218 元。[时序图](docs/assets/sequence.svg) · [同次截图](evidence/T3/browser.png) · [逐条事件](evidence/T3/events.jsonl) · [财务分单](evidence/T3/finance.csv)

对照实验 T8 保留文件名、版次和五个条款号，只将 R04 改为免收运费和安装费。再次检索仍有冲突，系统交付待核验说明，财务接口返回 HTTP 409。[两次检索原文](evidence/ragflow.json) · [T8 核验结果](evidence/T8/result.json) · [校验依据](lab/policy.py)

### 在本机复核课程实验

便携模式支持离线演练。要从页面发起三源联网核验，请在本机 `.env` 填写下列选项并重启工作台。具体建库及服务启动步骤见[运行与复现](docs/运行与复现.md)。进入「核验中心」，选择「教学机房分期改造」，点击「复算当前分单」和「开始核验」。完成后可以分别下载核验单和财务 CSV。

| 设置 | 需要准备的内容 |
|---|---|
| `DB_PROVIDER=mysql` | 课程种子台账与只读账号，填写 `MYSQL_*`。 |
| `RULE_PROVIDER=ragflow` | 地址、令牌、绑定的助手 ID 和数据集 ID，填写 `RAGFLOW_*`。 |
| `WEB_PROVIDER=tavily` | 可填 `TAVILY_API_KEY`。本次 T1、T3 用官方免密钥服务直接联网，其他含网页资料的对照组复用 T3 摘录。 |
| `ROUTER_PROVIDER=deepseek` | 在 `DEEPSEEK_API_KEY` 填入自己的凭据，只请求 Flash。 |

在源码根目录运行 `python3.12 tests/verify_archive.py` 可离线核对原始事件、下载摘要、制度引用和逐行金额。该命令只读随包档案。增加 `--check-source` 可将源码与解压复跑时的版本逐文件比对。按复现文档安装 Playwright 后，运行 `REQUIRE_COURSE_SERVICES=1 REQUIRE_FRESH_TAVILY=1 node tests/browser.cjs T3` 可强制检查本次联网结果。本地密钥、模型权重、数据库和虚拟机均不随源码分发。
