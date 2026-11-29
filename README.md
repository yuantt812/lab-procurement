# 教学机房分期改造采购核验助手

本项目供课程演示使用。设备管理员据调拨单登记实物，采购岗跟进拒收，项目负责人在交期或预算变化时复算分单。办结记录、库存变更和方案测算各有单据可查。发货单位、调拨通知、报价和制度均为教学数据，设备接口规格来自厂家资料。

## 当天的收货工作

打开首页的「到货跟单」，默认项目是 **LAB-005 跨楼联考机房保障**。演示业务日固定为 2026 年 11 月 29 日，东楼考场、西楼制图和实训工坊分三批启用 32 个工位。初始有四笔调拨待收。三笔已到约定日期且尚无签收，本日应到的是四台 E2425H 显示器。

1. 点 **TX-E**，核对通知 **DH-1121-052**。发货方是校园信息中心机房备件库，收货点是教学设备中心一楼集中收货台。
2. 点「登记收货」。例如现场到货四台，两台通电不亮，则填实收 **4**、其中拒收 **2**，选择实际签收日，写入收货经办人和故障现象。保存后可打开或打印本次收货回单，合格库存增加两台。
3. 点「查看拒收异常」。采购经办人接手后可以追加处理进展。拿到退回凭证后，在办结结果中写明退回数量和凭证编号。关闭页面再打开，同一浏览器可接着办理。后续补货需单独验收，异常办结本身不会增加库存。
4. 如要评估考场受影响的程度，进入「核验中心」选择「复算当前分单」。新工作区基准为 32 位、13,975 元。上述拒收登记后，同样的安装班次要保住 32 位需 15,065 元，超过批复 865 元。预算内备选可保 31 位、花费 14,102 元。两个方案均可导出逐笔 CSV。

右上角可切换已保存的工作区或新建一套独立台账。适合用独立工作区比较其他决策，例如把 QH-CAP 配额从 11 调到 15，基准方案可节省 234 元；若仅将 QH-P 交期从 D+2 延至 D+4，则原班次能及时安装的工位降为 25 位。工作区入口保存在当前浏览器，单据正文和处理记录保存在服务端。现场记录的签收日与系统登记时间分别保留。

## 查找提交包中的证据

- `evidence/followup/` 保存从收货、打印、异常接手到办结的实测记录，含一张可直接打开的收货回单 PDF。
- `evidence/workflow/` 保存同一会话 R0–R3 的浏览器操作、逐版财务分单、桌面与手机界面。连续变更经历报价延期、提前签收且拒收一台、预算压至 7,000 元。
- `evidence/accessibility/` 保存四种屏幕尺寸的界面检查记录，包括整页实际宽度、文字对比度采样、键盘登记、浏览器返回和错误提示。
- `evidence/receiving/` 保存 TX-E 拒收两台后两种方案的逐笔金额和可复核的运行号。
- `evidence/T3/` 是课程基准 LAB-001 的三源实测，22 个工位支出 12,082 元。`events.jsonl` 是浏览器收到的事件，`work/` 保存台账、规格、原条款和核算。`browser.png` 与下载的 Markdown 成品来自同次核验。T1、T2 分别覆盖纯公开资料查询和纯库存查询。

## 启动可复现的便携版

需要 Python 3.12（含 SQLite FTS5）、pip 和现代浏览器。Linux 或 macOS 进入本目录执行以下命令。Windows 可用 WSL，或在原生 Python 环境安装下方锁文件，`uvloop` 仅用于非 Windows 系统。

```bash
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.lock
cp .env.example .env
python -m uvicorn lab.server:app --host 127.0.0.1 --port 18765
```

在已配置的 Mac 上也可双击 `启动演示.command`。它会在已备好课程模型和专用数据库时启动本机服务，并打开浏览器。

访问 <http://127.0.0.1:18765/>，从顶部导航进入「核验中心」。页面提供「查厂家规格」「查在库数量」「复算当前分单」三种任务，可展开自定义提问，点击「开始核验」即可。随包 `.env.example` 默认建 SQLite 台账和规则索引，使用规则路由与有日期的厂家规格快照。依赖安装后，五个案例均可离线演示。设 `WEB_PROVIDER=exa` 并重启即可切为实测采用的在线检索，页面的数据连接和运行证据会标明实际来源。Exa 在线搜索仍需可用网络，代理系统可给启动进程设置实际可用的 `HTTPS_PROXY`，本机服务加入 `NO_PROXY=127.0.0.1,localhost`。更换 `.env` 后重启。

## 配置项与正式实测环境

| 配置 | 可选值与用途 |
|---|---|
| `DATA_DIR` | 默认 `./var`。存放独立运行目录、事件库和便携数据。每个进程使用独立目录。本实现按单个 Uvicorn worker 部署。 |
| `DB_PROVIDER` | `portable` 自动建 SQLite，`mysql` 使用真实 MySQL。`MYSQL_HOST`、`MYSQL_PORT`、`MYSQL_DATABASE`、`MYSQL_USER`、`MYSQL_PASSWORD` 配置业务只读账号。 |
| `WEB_PROVIDER` | `exa` 调用公开 MCP 搜索，`tavily` 调用 Search API 并读取 `TAVILY_API_KEY`，`snapshot` 使用随包提供的有日期接口摘录。在线查询失败会留存失败事件并有限补查。 |
| `RULE_PROVIDER` | `local` 使用 SQLite FTS5 的私有条款索引，`ragflow` 使用 `RAGFLOW_BASE_URL`（不含 `/api/v1`）、`RAGFLOW_API_KEY`、`RAGFLOW_CHAT_ID` 与 `RAGFLOW_DATASET_ID`。 |
| `ROUTER_PROVIDER` | `rules` 使用明确意图规则，`model` 激活真实推理。`MODEL_BASE_URL` 以 `/v1` 结尾，`MODEL_NAME` 为服务别名，`MODEL_API_KEY` 可留空以使用本机服务。接口须支持 JSON Schema 受限输出。 |

### 复现本地模型和真实 MySQL

实测平台为 Apple Silicon、8 GB 内存、Python 3.12.16、MySQL 8.4.13。`evidence/versions.json` 给出模型 SHA-256、包版本和服务账号授权。使用 `llama.cpp` 的 `llama-server` 加载 Qwen 官方发布的 GGUF。示例命令如下，模型文件约 610 MiB。

```bash
mkdir -p var/models
curl -fL --retry 2 'https://huggingface.co/Qwen/Qwen3-0.6B-GGUF/resolve/main/Qwen3-0.6B-Q8_0.gguf?download=true' -o var/models/Qwen3-0.6B-Q8_0.gguf
llama-server -m var/models/Qwen3-0.6B-Q8_0.gguf --alias local-qwen --host 127.0.0.1 --port 18881 -c 4096 -np 1 --reasoning off
```

MySQL 可使用已有 8.4 实例。请在课程专用空数据库中按下面的顺序初始化。管理员在 MySQL 客户端建立 `procurement_lab`，把示例密码替换为自行生成的本地密码。`lab.seed_mysql` 从 `data/ledger.csv` 与 `data/joint-exam.csv` 导入五个申请，已有库可用相同命令幂等补入新案例。

```sql
CREATE DATABASE procurement_lab CHARACTER SET utf8mb4;
CREATE USER 'lab_reader'@'127.0.0.1' IDENTIFIED BY 'REPLACE_WITH_LOCAL_PASSWORD';
GRANT SELECT ON procurement_lab.* TO 'lab_reader'@'127.0.0.1';
```

将 `.env` 的 `DB_PROVIDER` 设为 `mysql`，补全只读账号配置。仅在**导入进程**中提供有建表、插入权限的账号，示例用 shell 隐藏输入（Bash）。随后将 `ROUTER_PROVIDER=model`，令 `WEB_PROVIDER=exa`、`RULE_PROVIDER=local`，启动 Web 服务即可重现正式测试使用的四个来源配置。

```bash
read -srp 'MySQL seed password: ' MYSQL_ADMIN_PASSWORD
export MYSQL_ADMIN_PASSWORD
MYSQL_ADMIN_USER=root python -m lab.seed_mysql
unset MYSQL_ADMIN_PASSWORD
```

### 接入课程指定的网络与知识库服务

Tavily 模式需要自主申请的 Search API 密钥。项目将查询限制在 Dell 域，按厂家货号和页面端口段落验收。RAGFlow 模式需在目标实例建一个数据集，上传 `data/LAB-RULE-V1.md` 并完成解析，建议按空行或整章切分，保留 R01–R05 和文件名。创建一个绑定该数据集的聊天助手，配置助手 ID、数据集 ID 和 API 密钥。客户端先调用 `GET /api/v1/chats?id=...` 核对绑定，再向 `POST /api/v1/retrieval` 按数据集取回原始段落。文件名和条款编号决定制度版次，引用保留文档与块 ID。修改相应 provider 后重跑浏览器测试可生成该部署的真实轨迹。为避免混淆，测试默认按下方命令输出到独立子目录。

## 复跑测试

合约测试用受控样本验证两种需要凭据的适配器，回放测试加载课程指定提交的原版监控器，用独立标记与本项目的实际 WebSocket 路由对照。

```bash
python -m unittest discover -s tests -p contracts.py -v
python -m unittest discover -s tests -p portfolio.py -v
python -m unittest discover -s tests -p operations.py -v
python -m unittest discover -s tests -p 'test_*.py' -v
EVIDENCE_DIR=var/retest/replay python tests/replay.py
```

回放测试默认通过 HTTPS 下载上游两个文件并校验固定 SHA-256。也可将 `UPSTREAM_DIR` 指向配套仓库提交 `8263e95444fd7113557d299d8aa826f7011b1b12` 的检出目录。本机如需复核历史权限，可用业务账号在 MySQL 中执行 `SHOW GRANTS`。

浏览器验收需要 Node.js 20+ 和 Playwright，运行时保持 FastAPI 开启。可使用 Playwright Chromium，或通过 `CHROME_BIN` 指定已安装 Chrome 的绝对路径。

```bash
npm install --no-save --package-lock=false playwright@1.62.1
npx playwright install chromium
EVIDENCE_DIR=var/retest/browser APP_URL=http://127.0.0.1:18765 node tests/browser.cjs
EVIDENCE_DIR=var/retest/workflow node tests/workflow.cjs
EVIDENCE_DIR=var/retest/receiving node tests/workflow.cjs --receipt
EVIDENCE_DIR=var/retest/followup node tests/followup.cjs
EVIDENCE_DIR=var/retest/accessibility node tests/accessibility.cjs
```

可在脚本末尾添加 `T1 T2 T3` 或 `T7b` 只跑指定场景。测试实际点击提交和下载，校验两个计数、序号连续性、产物内容与 SHA-256。T4 使用 `LAB-002`（乙供 P 改到 D+6），T5 使用 `LAB-003`（预算 12,000 元），T6 使用 `LAB-004`（申请要求制度 V2，测试数据集只有 V1）。T7b 同时上传两份同名备注。`evidence/observed-retry` 保留了一次实际外部错误与有限补查。正式截图和轨迹用独立会话生成，号码与耗时会随运行改变。现场测试覆盖桌面与手机、登记变更、版本对照与 CSV 导出。独立算法测试用枚举与最小费用流计算期望值，再与项目整数规划对拍。

界面检查脚本自行启动临时便携服务，操作 1440、768、390、320 像素四种宽度，检查导航焦点、表单消息、控件尺寸和文字对比度。覆盖的检查项及结果保存为 `audit.json`。设计和检查依据见 [Carbon 数据表指南](https://carbondesignsystem.com/components/data-table/usage/) 和 [WCAG 2.2](https://www.w3.org/TR/WCAG22/)。

## 代码导航与来源

`lab/agents.py` 组织 DeepAgents 专家、原生 `task` 委派与受限动作。`sources.py` 处理三类证据，`solver.py` 做三阶段整数规划，`runtime.py` 管理上下文、持久事件与会话文件，`server.py` 提供 API、WebSocket 和下载。`delivery.py` 从工作文件核算并生成中文采购明细。`operations.py` 保存会话内的变更与签收轨迹，`finance.py` 校验财务明细、导出 CSV，并按房间和供应商比较历史结果。`data/arrival-notices.csv` 提供调拨通知，收货时冻结发货单位、物品和收货点。`receipts.py` 按收货当时的台账版本生成打印回单，`exceptions.py` 按原拒收记录维护独立的办理历史。`static/` 是可离线加载的响应式前端。目录边界适用于本机教学演示，未接入统一身份认证。

工程主线参考 [课程教程](https://didilili.github.io/ai-agents-from-zero/) 与 [配套固定提交](https://github.com/didilili/deepsearch-agents/tree/8263e95444fd7113557d299d8aa826f7011b1b12)。本文档中的模拟采购数据由本项目编制。设备规格、框架与 API 资料见报告参考文献。
