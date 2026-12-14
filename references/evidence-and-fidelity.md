# 页级证据与数字保真

评分里「结果正确性」和「可核验性」占很大比重，本文件说明这两项如何被**机制**
保证，而不是靠自觉。

## 1. 证据对象

`evidence_map.json` 的每个条目：

```jsonc
{
  "slide": 5,
  "role": "results",
  "claim": "在英德任务上，大模型取得 28.4 BLEU…",
  "layout": "Title and Content",
  "template_inherited": true,
  "bullets": ["…"],
  "figures": [{"label": "Figure 2", "path": "figures/pdfimg_p8_1.png", "caption": "…"}],
  "evidence": [
    {"kind": "section", "section": "results", "page": 8,
     "quote": "…原文原句…", "numbers": ["28.4"]}
  ],
  "notes": "…讲稿…"
}
```

`quote` 是**原文原句**（截断到 400 字符），不是改写；`page` 是抽取阶段的页码。
评审可以拿 quote 去原文里搜，能搜到才算通过。

## 2. 数字为什么不会「按印象取整」

内容选择阶段只做两件事：**挑句子**和**截断句子**。数字从不重写：

* 句子来自 `paper.json` 的 `sentences`，是原文切片；
* 截断优先在 `；`、`，`、`and/but/which` 等子句边界，绝不在数字中间；
* `plan.py` 不生成任何新数字，`build.py` 只负责排版。

随后 `verify.py` 做机械核对：把每页 claim + bullets 里的数字 token 抽出来，
要求它出现在 `paper.json` 的 `numbers` 索引或图表注里；`Figure 3`、`Table 2`、
`第 3 节` 这类引用编号不计入。任何一个数对不上，自检直接 FAIL。

## 3. 图怎么办

优先级：

1. `pdfimages` / PyMuPDF 抽出的**嵌入位图**；
2. pypdf 的 `page.images`（无需 PyMuPDF）；
3. 矢量图无法抽取时，用 `pdftoppm` / PyMuPDF 渲染**该页**作为图像（并在图注里
   标明来自第几页，属于「原页截取」而非重绘）；
4. 都不行：只保留图注文字 + 页码引用，并在 `result.json.limitations` 里如实说明。

永远不会做的事：生成一张示意曲线、用占位图、或把图注当成图。

## 4. 讲稿

每页 notes 由三部分组成：这一页要说的 2–3 句（取自该页的句子）+ 图注（若有）+
`原文位置：第 N 页`。`verify.py` 要求除致谢页外每页都有非空 notes。

## 5. 不确定性怎么写

`result.json` 固定两个字段：

* `uncertainty`：可核验性上的保留（契约未声明、条目被裁剪、自检未过）；
* `limitations`：能力边界（无可抽取图、无渲染器、规则规划不等于作者判断）。

两者都只在**确有其事**时写，模板句不会出现。
