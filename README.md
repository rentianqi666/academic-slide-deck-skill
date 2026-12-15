# academic-slide-deck

把一篇论文做成一份**可编辑、可追溯、可导出复核**的学术汇报。

## 快速开始

```bash
# 评测入口：读 /input/case.json，写 /app/output
python3 /skills/weekly-skill/scripts/run_all.py \
  --case /input/case.json --task /input/task.md \
  --out /app/output --work /app/work

# 本地试跑（用自带示例，材料是合成数据）
python3 scripts/run_all.py \
  --case examples/case_simple.json \
  --out /tmp/deck-out --work /tmp/deck-work
```

看到 `"status": "success"` 与 `"verify": "PASS"` 即完成。产物在 `/app/output`。

## 产物

| 文件 | 内容 |
|-|-|
| `deck.pptx` | 可编辑演示稿，内容在模板占位符内 |
| `deck.pdf` / `preview/*.png` | 真实导出与逐页预览 |
| `evidence_map.json` | 每页主张 ↔ 原文页码/小节/原句 |
| `SPEAKER_NOTES.md` | 独立讲稿（按页编号，含证据页码） |
| `result.json` | `case_id` + `output_contract` 全部字段 + 状态/不确定性/局限 |
| `build_log.json` | 版式、字号、被裁条目 |
| `render_report.json` | 页数、字体、溢出、逐页文字命中 |
| `page_diff.json` | 逐页 diff：规划文本 vs 导出页实际文本 |
| `verify.json` | 自检逐项结果 |
| `REPORT.md` | 人读摘要 |

## 文件地图

```
SKILL.md                     Skill 说明（平台读取）
scripts/run_all.py           一键流水线
scripts/probe.py             case.json → brief.json
scripts/extract.py           论文 → paper.json（分节/句子/图注/数字索引）
scripts/fonts.py             探测本机字体 → theme.json
scripts/plan.py              叙事规划 → plan.json
scripts/build.py             plan + 模板 → deck.pptx + evidence_map.json
scripts/render.py            导出 PDF/PNG 并复核
scripts/emit.py              result.json + REPORT.md + 版本清单
scripts/verify.py            自检闸门
scripts/decklib/pure.py      纯标准库 OOXML 写入器
references/                  细则：case 结构 / 模板 / 证据 / 排障
examples/                    合成示例与调用说明
```

## 依赖

必需：Python 3.8+ 标准库。

可选（能提升效果，缺失时按降级路径运行并在结果里标注）：
`pdftotext`（poppler）、`pypdf`、`PyMuPDF`、`pdftoppm`、LibreOffice。

## 版本

`1.0.0` — 首个可用版本：七步流水线、模板继承、数字闸门、导出复核、可复现构建。
