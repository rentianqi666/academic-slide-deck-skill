# 故障排查

按现象查，不要按猜测查。每条都给出「怎么确认」和「怎么处置」。

## 1. `status: failed`，`reason: no readable paper file`

**确认**：看 `brief.json` 的 `files[]` 与 `warnings`。

**处置**：

* 若 `files` 为空 → `/input` 里确实没有材料，如实报告，不要造稿；
* 若有文件但角色是 `other` → 扩展名不在支持列表；把路径用
  `--paper` 直接传给 `extract.py`，或先把内容转成 `.md`/`.txt`。

## 2. `backend: null`，PDF 抽不出文字

**确认**：`extract.py` 的 stdout 里有 `tried: [pdftotext, pypdf, fitz, pdfminer]`。

**处置**：这是扫描版 PDF（整页是图）。装 `pypdf` 或 `PyMuPDF` 通常无效，需要
OCR。没有 OCR 时如实标注：本 Skill 不猜正文，`result.json.status=partial`。

## 3. 页面文字很窄 / 挤成一条

**确认**：`build_log.json.slides[].layout_name`。如果出现 `Vertical`、`Caption`，
说明选版式错了；如果版式正常但文字极窄，说明占位符几何没解析到。

**处置**：

* 检查模板版式的 `a:xfrm` 是否只在母版里（本 Skill 已支持回落）；
* 用 `--template` 指定一份结构清晰的母版重跑；
* 仍不对时，把该版式从模板里删掉——名字带 `vertical` 的版式会被跳过。

## 4. `render_report.json.status: unavailable`

**确认**：`tools.soffice` 是否为 `null`。

**处置**：装 LibreOffice（`apt-get install libreoffice-impress` 或等价），或用
`SOFFICE_PATH` 指向已有 `soffice`。没有渲染器时产物仍可用（pptx + SVG 页卡），
但 `result.json` 会标 `partial`——这是诚实状态，不是失败。

## 5. `verify.json: FAIL — numbers on pages trace back to the paper`

**确认**：看失败条目里的 `number` 与 `slide`，回 `plan.json` 找该条 bullet。

**处置**：这条 bullet 的数字确实不在原文（可能来自你自己的推断）。改
`plan.json` 删掉或换成原文句子，再 `--plan` 重跑；**不要**放宽校验。

## 6. `verify.json: FAIL — every content page cites a source`

**确认**：`plan.json` 里对应页的 `evidence` 为空。

**处置**：手写 `plan.json` 时容易漏。给该页补一条
`{"kind":"section","section":"results","page":8,"quote":"原文原句","numbers":[]}`。

## 7. 中文排版：字距怪 / 字体被换

**确认**：`render_report.json.font_checks.not_embedded`。

**处置**：渲染环境没有模板声明的中文字体。两种做法：

* 在模板里把主题的 `ea` 字体改成环境已有字体（如 `Noto Sans CJK SC`）；
* 或接受替换，并在报告里记录替换了哪一个——`result.json.limitations` 会写。

## 8. 想改某一页，不想重跑全流程

编辑 `/app/work/plan.json` 里该页的 `claim`/`bullets`/`notes`/`evidence`，然后：

```bash
python3 scripts/build.py --plan /app/work/plan.json --brief /app/work/brief.json --out /app/output
python3 scripts/render.py --deck /app/output/deck.pptx --plan /app/work/plan.json --out /app/output
python3 scripts/emit.py  --out /app/output --work /app/work
python3 scripts/verify.py --out /app/output --work /app/work
```

内容改动只发生在 plan 层，版式与导出不受影响——这是把「改一页」和「改母版」
分开的收益。
