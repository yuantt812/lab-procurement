# 实测记录

[项目首页](../README.md) · [运行与复现](../docs/运行与复现.md) · [验收测试](../docs/验收测试.md)

## v1.1.1 复测

| 检查 | 结果 |
| --- | --- |
| [后端测试](checks/backend-regression.txt) | 64 项通过。其中一项覆盖 90 组核算条件，三项求解目标与独立算法一致。 |
| [便携版](reproduction.json) | 8 次任务与 4 种窗口尺寸下的 160 项界面检查通过。记录包含运行代码与测试脚本的指纹。 |
| [浏览器回归](checks/boundaries.json) | 4 组提问和 3 组附件测试通过。后三组在第 8 条事件后断线，从第 9 条继续。 |
| [真实服务复测](checks/recheck.json) | Flash 和 MySQL 对“只查库存，不需要预算”只派台账专家。混合核验接入 RAGFlow 并复用原 T3 厂家摘录，正常案例仍为 12,082 元，缺 V2 或改写 R04 时均拒绝导出。 |

本次在隔离服务中将公开摘录的有效期设为 10 小时。另做两次关闭缓存的 T3，Tavily 免密钥接口均返回 429，未通过实时检索检查。两次都只生成待核验说明，财务接口返回 409。下面保留 v1.1.0 归档的原始联网记录，报告图 2、表 4 和表 7 使用这些事件与耗时。

## 22 个工位的采购单怎么算出来的

[采购核验单](T3/LAB-001-采购核验.md) · [财务分单](T3/finance.csv) · [浏览器页面](T3/browser.png) · [事件日志](T3/events.jsonl)

2026 年 12 月 26 日，LAB-001 的 T3 核验得到 **22 个工位，支出 12,082 元，结余 218 元**。浏览器从点击到结束用时 5.481 秒。该次记录有 3 次专家委派、6 次业务工具调用、41 条事件。[运行摘要](T3/result.json)

| 核对内容 | 原始记录 |
| --- | --- |
| 库存、在途与供应商报价 | [台账版本](T3/case-revision.json) · [MySQL 查询结果](T3/work/ledger.csv) |
| 接口是否兼容 | [P2425H](T3/work/P2425H.json) · [E2425H](T3/work/E2425H.json) |
| 适用哪版制度 | [RAGFlow 条款](T3/work/rules.json) · [逐条校验](T3/work/policy-check.json) |
| 最低支出 | [求解结果](T3/work/allocation.json) · [逐笔金额](T3/finance.csv) |

DeepSeek Flash 判断意图和首查型号。财务表中的 9 行费用由程序按数量和单价计算。甲供应商 5,020 元，乙供应商 7,062 元，合计 12,082 元。

## 改变一个条件会怎样

| 测试 | 结果 |
| --- | --- |
| [T1 只查厂家](T1/result.json) | P2425H 支持 HDMI、DP 和 VGA，E2425H 支持 DP 和 VGA。 |
| [T2 只查库存](T2/result.json) | P2425H 账面 4 台、锁定 1 台。E2425H 可调 2 台、在途 2 台。 |
| [T4 交期推迟](T4/LAB-002-采购核验.md) | 乙供应商的 P 型显示器改到 D+6，原排期可装 19 个工位，支出 9,433 元。 |
| [T5 预算下调](T5/LAB-003-采购核验.md) | 预算降至 12,000 元，全数安装超支 82 元。 |
| [T6 版本缺失](T6/LAB-004-采购核验.md) | 要求 V2，知识库只有 V1。列出缺少的五条规则，暂停分单。 |
| T7b 并发上传 | [会话一](T7b-1/LAB-001-采购核验.md)与[会话二](T7b-2/LAB-001-采购核验.md)的附件同名，各自仅包含本会话备注。 |
| [T8 条款冲突](T8/LAB-001-采购核验.md) | R04 同号异文。系统交付待核验说明，财务导出返回 HTTP 409。 |

[九组浏览器记录](browser-results.json)中，T1、T3 直接调用 Tavily，T2 只查询台账。其余六组复用 T3 已验证的公开摘录，事件中的 `cache_hit` 记录原请求编号和取得时间。T7b 包含两个独立会话。

## 失败与恢复

- **制度冲突**　对比[原始文本块](ragflow.json)中的 R04。正式库要求计入运费和安装费，对照库免除两项。可查[正式库](ragflow-ui/T3-retrieval.png)、[对照库](ragflow-ui/T8-retrieval.png)和[拦截结果](T8/result.json)。
- **检索限流**　[首次请求](rate-limit-first/events.jsonl)和[等候后重试](rate-limit/events.jsonl)均收到 600 秒的等待要求。[财务响应](rate-limit/finance-error.json)保留了阻止导出的结果。
- **断线重连**　发送 12 个标记，上游示例收到 7 个，本项目收到 12 个。从第 8 个标记重连可以补收最后 4 个。[逐项对照](replay.json)
- **查询重试**　一次早期并发请求遇到网络错误，补查成功。该记录与两次限流分开保存。[说明](checks/observed-retry/说明.md) · [事件](checks/observed-retry/events.jsonl)

## 收货与回归测试

| 场景 | 记录 |
| --- | --- |
| 跨楼联考 LAB-005 | [收货回单](followup/收货回单.pdf) · [拒收与办结](followup/followup.json) · [复算对照](receiving/workflow.json) · [连续变更](workflow/workflow.json) |
| 本地复跑 | [便携版环境](reproduction.json) · [界面检查](accessibility/audit.json) · [软件版本](checks/versions.json) |
| 后端与接口 | [后端测试](checks/backend-regression.txt) · [回单测试](checks/receipt-tests.txt) · [接口契约](checks/adapter-contracts.txt) · [早期路由记录](checks/routing-before/) |

在仓库根目录运行 `python3.12 tests/verify_archive.py --check-source` 可离线核对九组运行和源码指纹。重新发起联网请求请看[验收测试](../docs/验收测试.md)。
