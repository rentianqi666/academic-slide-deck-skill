# 最小调用示例

> 这里的一切都是**示例**：`paper_synthetic.md` 是为演示接口而编造的合成材料，
> 其中的数字不对应任何真实研究。示例输出仅用于说明字段与文件形状。

## 输入

| 文件 | 说明 |
|-|-|
| `case_simple.json` | 一个最小 case：材料路径、听众、时长、页数、`output_contract` |
| `paper_synthetic.md` | 合成材料，含摘要/引言/方法/结果/讨论/结论六个小节 |

## 调用

```bash
python3 scripts/run_all.py \
  --case examples/case_simple.json \
  --out /tmp/deck-out --work /tmp/deck-work
```

## 预期输出（示例）

```
/tmp/deck-out/
├── deck.pptx            # 9 页，标题/大纲/背景/方法/结果×2/讨论/结论/致谢
├── deck.pdf             # 同一份文件的导出（有 LibreOffice 时）
├── preview/slide-01.png # 逐页 PNG
├── evidence_map.json    # 每页 -> 原文小节、页码、原句
├── result.json          # case_id + 上面 5 个 output_contract 字段
├── verify.json          # PASS/FAIL 逐项
└── REPORT.md            # 人读摘要
```

`result.json` 里与上面契约对应的片段（**示例，不是正式案例结果**）：

```json
{
  "case_id": "example-synthetic-001",
  "status": "success",
  "slide_deck": "/tmp/deck-out/deck.pptx",
  "page_evidence": [{"slide": 3, "claim": "……", "evidence": [{"page": 2, "section": "introduction"}]}],
  "speaker_notes": {"1": "……", "2": "……"},
  "export_pdf": "/tmp/deck-out/deck.pdf"
}
```

## 换成你自己的材料

把 `case_simple.json` 里的 `paper` 指向你的 PDF 或 Markdown，页数与语言按需要改；
若手上有一份母版，再加 `"template": "your-template.pptx"`，构建时会优先使用它。
