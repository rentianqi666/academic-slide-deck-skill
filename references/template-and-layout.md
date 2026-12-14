# 模板继承与版式选择

目标：**内容进模板槽位，版式与主题不被覆盖**。改坏的典型症状是「看起来像 PPT，
但母版已死」——本文件说明本 Skill 如何避免。

## 1. 角色 → 版式

`plan.py` 给每页一个语义角色，`build.py` 再把它映到模板里**结构最接近**的版式：

| 角色 | 需要的占位符 | 版式名优先匹配 |
|-|-|-|
| `title` / `closing` | `ctrTitle` 或 `title + subTitle` | `Title Slide` / `标题幻灯片` |
| `background` / `method` / `results` / `limitations` | `title + 1 个 body` | `Title and Content` / `标题和内容` |
| `analysis` | `title + 2 个 body` | `Two Content` / `两栏内容` / `Comparison` |
| `figure` | 只需 `title` | `Title Only` / `仅标题` |
| `conclusion` | `title + body` | `Section Header` / `节标题` |

匹配是**先按名字加分、再按占位符结构加分**。名字里出现 `vertical` / `竖排`
的版式直接跳过；出现 `caption` / `picture` 的版式在正文页被显著扣分——这两类
是「文字被挤进 3 英寸窄栏」的常见原因（实测于一个 11 版式模板）。

## 2. 占位符继承链

```
slide placeholder  →  slideLayout placeholder  →  slideMaster placeholder
        (内容)              (几何 + 样式)              (主题 + 默认字号)
```

实现要点：

1. 读模板时先解析 **版式** 的 `p:ph type/idx` 与 `a:xfrm`；
2. 版式没写 `xfrm` 时回落到 **母版** 同名占位符的几何（很多模板把几何只放在母版）；
3. 写入时用真实存在的 `type`/`idx`，不带 `idx` 的 `title`/`ctrTitle` 只写 `type`；
4. 页面显式写出解析出的 `xfrm`，同时保留继承链——这样即使某个渲染器不擅长继承，
   几何也不会塌成 0×0。

第 4 条是踩过的坑：只写空 `<p:spPr/>` 依赖继承时，LibreOffice 可能把占位符当成
零尺寸，`normAutofit` 遂把 40 pt 缩到 0.4 pt，页面上只剩一条细线。

## 3. 主题、字体、颜色

* 正文字体**不显式指定** `typeface`，由模板主题（`+mn-lt` / `+ea`）决定；
* 颜色只用 `schemeClr`（`tx1`、`accent1`、`dk2`），不用硬编码 RGB，换模板即换色；
* 未提供模板时，内置骨架使用 `Arial` + `Microsoft YaHei`（可被 `--theme theme.json`
  覆盖），16:9，六个语义版式；
* 骨架模式会在标题下加一条主题色细线、右下角加页码；模板模式**不加**任何装饰，
  避免在别人的母版上叠形状。

## 4. 溢出控制

1. 用占位符几何 + 字号估算文本高度（CJK 按 1 em/字，拉丁按 0.5 em/字）；
2. 超出 96% 高度时按 2 pt 递减，最低 12–13 pt；
3. 仍超出则从末尾删条目，删了哪条写进 `build_log.json` 的 `dropped`；
4. 导出后再用 PDF 文字块坐标复核一次（`render_report.json.overflow`）。

## 5. 模板不可用

模板损坏、缺版式、或只有 `Blank` 版式时，`build.py` 退回内置骨架并在
`build_log.json.template_inherited=false` 记录；`result.json.limitations` 里会说明
本次没有继承到外部模板。
