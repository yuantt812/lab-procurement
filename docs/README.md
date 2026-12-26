# 项目文档

[项目首页](../README.md) · [实测记录](../evidence/README.md)

第一次使用可以直接[启动便携版](运行与复现.md)。下面两条路径使用不同的教学台账，金额和工位数分别核算。

- **跨楼联考机房保障**　[登记收货、处理拒收并重新分单](到货验收.md)。比较同一份 14,200 元预算下保工位和保预算的差别。
- **教学机房分期改造**　[配置联网服务](联网配置.md)，再[复跑 T3 和 T8](验收测试.md)。核对 22 个工位的采购明细，观察制度条款冲突时如何暂停核算。

## 从提问到分单

1. 先识别要查的内容和明确排除的内容。库存与采购问题在提交时固定相应的台账基线。只查厂家规格可以独立运行。
2. 主智能体把问题交给相应专家。完整核验会查库存和交期、核对显示器接口、检索制度条款。
3. 核算前检查来源、版本和条款内容。缺件或冲突时，系统提供待核验说明并暂停财务导出。
4. 求解器先尽量满足按期工位数，再优先使用可调库存和已确认的按期调拨，最后最小化本批含税支出。金额以分计算，按元展示。

[服务架构](assets/architecture.svg) · [T3 调用时序](assets/sequence.svg) · [逐行财务明细](../evidence/T3/finance.csv)

## 源码导航

| 环节 | 入口 |
| --- | --- |
| 页面与接口 | [浏览器工作台](../static/index.html) · [FastAPI 与 WebSocket](../lab/server.py) |
| 任务调度 | [请求范围](../lab/routing.py) · [专家委派](../lab/agents.py) · [会话、文件与事件](../lab/runtime.py) |
| 数据与制度 | [台账](../lab/ledger.py) · [检索工具](../lab/sources.py) · [条款校验](../lab/policy.py) |
| 采购分单 | [整数规划](../lab/solver.py) · [采购核验单](../lab/delivery.py) · [财务导出](../lab/finance.py) |
| 到货验收 | [签收与修订](../lab/operations.py) · [收货回单](../lab/receipts.py) · [异常处理](../lab/exceptions.py) |
| 部署与验收 | [RAGFlow 部署](../deployment/ragflow/) · [测试代码](../tests/) · [离线核对脚本](../tests/verify_archive.py) |

## 数据来源

采购、报价、调拨和校内制度均为教学模拟数据。LAB-001 至 LAB-004 从[基础台账](../data/ledger.csv)派生，LAB-005 使用[跨楼台账](../data/joint-exam.csv)和[到货通知](../data/arrival-notices.csv)。显示器接口取自 Dell 产品资料，[规格快照](../data/spec-snapshot.json)保留了型号、摘录、来源和采集日期。

项目参考[课程教程](https://didilili.github.io/ai-agents-from-zero/)与[对应版本的示例工程](https://github.com/didilili/deepsearch-agents/tree/8263e95444fd7113557d299d8aa826f7011b1b12)。工作台按会话与运行隔离数据，供本机教学使用，尚未接入统一身份认证。
