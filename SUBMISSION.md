# 学术 PPT 生成与编辑 — 提交说明

作品名：`academic-slide-deck`（证据可追溯的学术汇报生成 Skill）

## 好任务：为什么值得做

把论文变成幻灯片，难点不在「复制段落」，而在**取舍与可核对**：哪些结果值得单独
一页、方法压到几条、图 3 和图 4 谁先出现、这一页的数字到底出自原文哪一句。
现有 Agent 的失败很集中：整段摘要塞进文本框、数字按印象取整、图表位置放占位图、
模板母版被覆盖、导出后字体被替换或文字溢出、多轮修改后说不清哪一版是交付版。

这道题要求的正是这些失败点上的**可核验改进**：交付可编辑的演示文件，同时交付
「每页内容 ↔ 原文位置」的映射、导出件、逐页检查记录。这正是科研组会、开题、
答辩的真实工作量所在，也是当前工具最容易糊弄过去的地方。

## 好作品：怎么用、做了什么

一条命令：

```bash
python3 /skills/weekly-skill/scripts/run_all.py \
  --case /input/case.json --task /input/task.md \
  --out /app/output --work /app/work
```

七步流程，每步可单独重跑：

| 步骤 | 产出 | 关键设计 |
|-|-|-|
| probe | `brief.json` | case.json 无固定 schema，遍历全树、按扩展名+键名判定角色，记下每个决定的 JSON 指针 |
| extract | `paper.json` | `pdftotext → pypdf → fitz → pdfminer` 四级回退；每句带页码/小节定位 |
| plan | `plan.json` | 页级角色 + 单句主张 + 3–5 条 bullet + 讲稿 + 证据；纯 JSON，可人工/Agent 改写后重跑 |
| build | `deck.pptx` `evidence_map.json` | 内容写入模板**真实占位符**，字体/配色/几何走 `slide→layout→master` 继承 |
| render | `deck.pdf` `preview/*.png` `render_report.json` | 导出后复核页数、字体替换、文本溢出、逐页文字命中 |
| emit | `result.json` `REPORT.md` | 契约字段同时写顶层与 `output_contract`；不可解字段置 null 并单列 |
| verify | `verify.json` | 机械闸门：页数/讲稿/证据/页码合法性/数字可追溯/契约字段 |

三个值得单独说的点：

1. **数字保真做成闸门，不是提示词**。`verify.py` 把每页出现的数字与原文数字索引
   比对，`Figure 3`/`Table 2` 这类引用编号除外；对不上就 FAIL。内容阶段只「挑句子、
   在子句边界截断」，从不重写数字。
2. **模板继承可查**。`build_log.json` 记录每页用了哪个版式、字号多少、裁掉几条；
   名字含 `vertical`/`caption` 的近似版式会被跳过——那是「文字被挤进 3 英寸窄栏」
   的实测原因。
3. **零依赖也能出稿**。`scripts/decklib/pure.py` 用标准库直接写 OOXML，
   不依赖 python-pptx，所以评测镜像里没有第三方库时依然能交付可编辑 pptx。

输入输出、异常处置、自检清单见 `SKILL.md`；案例读取规则见
`references/case-schema.md`；模板规则见 `references/template-and-layout.md`。

## 好效果：可复核的实测

> 说明：官方 3 个固定案例的数据集在本机不可下载（需 Bohrium 账号，见下），
> 以下数据来自**本地合成材料**上的端到端运行，属于「机制自证」，不冒充官方案例成绩。

| 场景 | 输入 | 结果 |
|-|-|-|
| 英文论文（15 页 PDF，无模板） | 12 页稿 | `verify PASS`；导出 12/12 页 PNG；逐页文字命中率 1.00；溢出 0 |
| 中文材料 + 4:3 外部模板 | 10 页稿 | `verify PASS`；版式继承 `Title and Content`/`Section Header`；字体替换被检出并记录 |
| 确定性 | 同输入同目录跑两次 | `deck.pptx` 与 `plan.json` sha256 完全一致 |
| 边界：坏 JSON / 无材料 | — | 仍写出 `result.json`（`status=failed` + 原因），不虚构产物 |
| 边界：无小节的纯文本 | 6 页稿 | 回退到全长选句，`verify PASS` |

相对「直接把段落塞进页面」的基础做法，本作品在四件事上提供**机制**而非承诺：
每页可回溯到原句、每个数字可核对、每页版式可审计、每次导出的页数/字体/溢出可复核。
与基础 Agent 的对照由平台按同一案例同一条件生成，本包不预置对照结论。

## 已知限制

* 官方固定案例的数据集（`paper2arm-task-ppt-6ad93034-8aa206d4@1`）在本机需要
  Bohrium 登录才能拉取，未能取得；因此本包按「未知 case 自适应」设计并只用合成
  材料验证，未针对官方样例做过拟合。
* 页序与取舍由 `plan.py` 的规则产生，属于**可复核的初稿**，不是作者的最终判断；
  `plan.json` 可直接改写后重跑。
* 扫描版 PDF 需要 OCR；无 OCR 时如实标 `partial`，不猜正文。
* 无 LibreOffice 时没有真实 PDF/PNG，只留 SVG 页卡并标 `partial`。

## 目录

```
SKILL.md                  Skill 本体（平台安装到 /skills/weekly-skill）
SUBMISSION.md             本文件
README.md                 文件地图与快速开始
GITHUB_URL.txt            公开仓库地址
scripts/                  8 个流水线脚本 + decklib（纯标准库 OOXML 写入器）
references/               案例结构、模板继承、证据模型、故障排查
examples/                 最小示例（合成材料，明确标注）
```
