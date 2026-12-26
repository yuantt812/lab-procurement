# 机房采购核验助手

[报告 PDF](https://github.com/yuantt812/lab-procurement/releases/download/v1.1.0/course-report.pdf "下载 15 页课程报告") · [可编辑 Word](https://github.com/yuantt812/lab-procurement/releases/download/v1.1.0/course-report.docx "下载可编辑的课程设计报告") · [提交包 ZIP](https://github.com/yuantt812/lab-procurement/releases/download/v1.1.0/course-submission.zip "下载课程报告和项目源码") · [文档](docs/README.md) · [实测](evidence/README.md)

为高校机房改造计算**按期可装的工位数和最低支出**。DeepAgents 核对库存、厂家规格和校内制度，整数规划求解器按房间和供应商生成采购分单。

## 两台显示器被拒收之后

三间机房要装 32 个工位，预算 14,200 元。到货的显示器有两台无法点亮。按原排期补购，每台 545 元，原本结余的 225 元变成了 865 元的缺口。

| 方案 | 工位 | 含税支出 |
| --- | ---: | ---: |
| [原计划](evidence/receiving/R0-分单.csv) | 32 | 13,975 元 |
| [补齐两台](evidence/receiving/R1-分单.csv) | 32 | 15,065 元 |
| [预算封顶](evidence/receiving/R1-预算内备选.csv) | 31 | 14,102 元 |

预算不变时，东楼考场少装一个工位，另外两间照常启用，还剩 98 元。[查看复算过程](docs/到货验收.md)

## 本地运行

在仓库根目录使用 Python 3.12。安装依赖后，默认配置可离线演示，无需 API 密钥。

```bash
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.lock
test -e .env || cp .env.example .env
python -m uvicorn lab.server:app --host 127.0.0.1 --port 18765
```

打开 [本机工作台](http://127.0.0.1:18765/)，在「跨楼联考机房保障」中选择调拨单 `TX-E`，即可复现上面的案例。

[联网配置](docs/联网配置.md) · [三源核验单](evidence/T3/LAB-001-采购核验.md) · [验收测试](docs/验收测试.md)
