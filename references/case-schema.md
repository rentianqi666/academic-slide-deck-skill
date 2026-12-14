# Reading an unfamiliar case.json

平台没有承诺统一的 case 结构。本文件记录 `probe.py` 认得的写法，以及认不出时
的行为；它不是对平台的规范，而是本 Skill 的**宽容读取规则**。

## 1. 三种可能形态

```jsonc
// A. 平铺
{"case_id": "x", "paper": "p.pdf", "template": "t.pptx", "output_contract": {"deck": "..."}}

// B. 嵌套
{"case_id": "x", "input": {"paper": {"path": "p.pdf"}, "template": "t.pptx"},
 "requirements": {"slide_count": 12}}

// C. 列表式
{"case_id": "x", "materials": [{"path": "p.pdf", "kind": "paper"}],
 "output_contract": ["slide_deck", "evidence", "pdf"]}
```

三种都由同一套逻辑处理：遍历整棵 JSON 树（含容器节点），把每个字符串当作
候选路径，按扩展名归类，再按 key 名修正。

## 2. 路径解析顺序

对每个候选字符串 `s`：

1. `s` 本身是绝对路径且存在 → 采用；
2. `dirname(case.json)/s`；
3. `/input/s`；
4. `dirname(case.json)/input/s`、`/input/input/s`。

全部失败则丢弃，并继续看其它字段。都找不到时扫描 `/input` 与 case 目录
（跳过 `/app`、`node_modules`），按扩展名补全角色。

## 3. 角色判定

| 扩展名 | 默认角色 | 被 key 名改写为 |
|-|-|-|
| `.pdf` `.docx` `.md` `.txt` `.tex` `.html` | `paper_*` | — |
| `.pptx` `.potx` | `deck` | key 含 `template/master/theme/模板` → `template` |
| `.csv` `.tsv` `.xlsx` | `table` | — |
| `.png` `.jpg` `.svg` … | `figure` | — |

`paper` 的优先级是 `pdf > docx > text > tex`；同角色多个候选时取体积最大者。

## 4. 输出契约的四种形状

```jsonc
"output_contract": {"deck": "pptx 路径", "evidence": "页级证据"}   // 字典：键是字段名
"output_contract": ["deck", "evidence", "pdf"]                     // 列表
"output_contract": {"fields": ["deck", "evidence"]}                // 包一层
"output_contract": "deck, evidence, pdf"                           // 逗号分隔字符串
```

四种都归一成 `[{name, description}]`。case 没声明契约时，`probe.py` 尝试从
`task.md` 的 `output_contract` 段落恢复，并在 `brief.json` 里标明来源；
仍然没有就使用默认字段集（`case_id`/`status`/`artifacts`/`summary`）并把
`declared=false` 写进结果。

## 5. 认不出时

`brief.json` 永远会写出来，包含：

```jsonc
{
  "case_encoding": "utf-8",
  "case_parse_error": null,        // 解析失败时是异常文本
  "files": [{"path": "...", "pointer": "/input/paper", "role": "paper_pdf", "sha256": "..."}],
  "warnings": ["contract recovered from task.md prose, not from case.json"]
}
```

`pointer` 是 JSON 路径，用来回答「凭什么把这份文件当论文」。评审或作者可以直接
按指针回到 case.json 核对，而不是相信脚本的猜测。
