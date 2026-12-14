"""Pure-stdlib OOXML (.pptx) writer.

Why this exists: the evaluation image may not ship `python-pptx`.  This module
writes a valid OOXML presentation package with nothing but `zipfile` and
`xml.etree`, so slide generation never depends on a third-party library.

Two modes:
  * ``Deck(None)``      -> build a deck from the bundled skeleton master/layouts.
  * ``Deck("t.pptx")``  -> reuse a real template's master, layouts, theme and
                           media; new slides reference those layouts, so the
                           template's fonts, colours and placeholder geometry are
                           genuinely inherited (``slide -> layout -> master``).

The public surface mirrors the subset of python-pptx this skill needs, so
``decklib/with_pptx.py`` and this module are interchangeable.
"""

from __future__ import annotations

import datetime
import hashlib
import os
import re
import struct
import zipfile
from xml.sax.saxutils import escape as _esc

NS_A = "http://schemas.openxmlformats.org/drawingml/2006/main"
NS_P = "http://schemas.openxmlformats.org/presentationml/2006/main"
NS_R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
NS_PKG_REL = "http://schemas.openxmlformats.org/package/2006/relationships"
NS_CT = "http://schemas.openxmlformats.org/package/2006/content-types"

REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
CT = "application/vnd.openxmlformats-officedocument"

CONTENT_TYPES = {
    "presentation": CT + ".presentationml.presentation.main+xml",
    "slide": CT + ".presentationml.slide+xml",
    "slideMaster": CT + ".presentationml.slideMaster+xml",
    "slideLayout": CT + ".presentationml.slideLayout+xml",
    "notesSlide": CT + ".presentationml.notesSlide+xml",
    "notesMaster": CT + ".presentationml.notesMaster+xml",
    "theme": CT + ".theme+xml",
    "presProps": CT + ".presentationml.presProps+xml",
    "viewProps": CT + ".presentationml.viewProps+xml",
    "tableStyles": CT + ".presentationml.tableStyles+xml",
    "core": "application/vnd.openxmlformats-package.core-properties+xml",
    "app": CT + ".extended-properties+xml",
}

IMAGE_CT = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".gif": "image/gif",
    ".bmp": "image/bmp",
    ".tif": "image/tiff",
    ".tiff": "image/tiff",
    ".emf": "image/x-emf",
    ".wmf": "image/x-wmf",
    ".svg": "image/svg+xml",
}

XML_HEAD = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'


def esc(value) -> str:
    return _esc("" if value is None else str(value), {'"': "&quot;"})


def emu(value) -> int:
    return int(round(float(value)))


def image_size(path):
    """(width_px, height_px, dpi_x, dpi_y) read from the file header."""
    with open(path, "rb") as fh:
        head = fh.read(32)
        if head[:8] == b"\x89PNG\r\n\x1a\n":
            w, h = struct.unpack(">II", head[16:24])
            dpi_x = dpi_y = 96
            # pHYs chunk (optional): pixels per metre
            fh.seek(0)
            data = fh.read()
            pos = data.find(b"pHYs")
            if pos > 0 and pos + 13 <= len(data):
                px, py, unit = struct.unpack(">IIB", data[pos + 4:pos + 13])
                if unit == 1 and px and py:
                    dpi_x, dpi_y = px * 0.0254, py * 0.0254
            return w, h, dpi_x, dpi_y
        if head[:2] == b"\xff\xd8":
            fh.seek(2)
            dpi_x = dpi_y = 96
            while True:
                marker = fh.read(2)
                if len(marker) < 2 or marker[0] != 0xFF:
                    break
                code = marker[1]
                if code in (0xD8, 0xD9):
                    continue
                seg_len = struct.unpack(">H", fh.read(2))[0]
                seg = fh.read(max(0, seg_len - 2))
                if code in (0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF):
                    h, w = struct.unpack(">HH", seg[1:5])
                    return w, h, dpi_x, dpi_y
                if code == 0xE0 and seg[:5] == b"JFIF\x00":
                    units = seg[7] if len(seg) > 7 else 0
                    if units == 1 and len(seg) >= 10:
                        dpi_x = struct.unpack(">H", seg[8:10])[0] or 96
                        dpi_y = struct.unpack(">H", seg[10:12])[0] if len(seg) >= 12 else dpi_x
                    elif units == 2 and len(seg) >= 10:
                        dpi_x = struct.unpack(">H", seg[8:10])[0] * 2.54 or 96
                        dpi_y = dpi_x
            return 0, 0, 96, 96
    return 0, 0, 96, 96


def _grad(color_a, color_b, angle=5400000):
    return (
        '<a:gradFill rotWithShape="1"><a:gsLst>'
        f'<a:gs pos="0"><a:srgbClr val="{color_a}"/></a:gs>'
        f'<a:gs pos="100000"><a:srgbClr val="{color_b}"/></a:gs>'
        f'</a:gsLst><a:lin ang="{angle}" scaled="0"/></a:gradFill>'
    )


def theme_xml(latin="Arial", ea="Microsoft YaHei", dark="1F3864", accent="2E75B6"):
    return XML_HEAD + (
        f'<a:theme xmlns:a="{NS_A}" name="Academic Clean">'
        "<a:themeElements>"
        '<a:clrScheme name="Academic Clean">'
        '<a:dk1><a:sysClr val="windowText" lastClr="000000"/></a:dk1>'
        '<a:lt1><a:sysClr val="window" lastClr="FFFFFF"/></a:lt1>'
        f'<a:dk2><a:srgbClr val="{dark}"/></a:dk2>'
        '<a:lt2><a:srgbClr val="EEF2F8"/></a:lt2>'
        f'<a:accent1><a:srgbClr val="{accent}"/></a:accent1>'
        '<a:accent2><a:srgbClr val="C00000"/></a:accent2>'
        '<a:accent3><a:srgbClr val="ED7D31"/></a:accent3>'
        '<a:accent4><a:srgbClr val="548235"/></a:accent4>'
        '<a:accent5><a:srgbClr val="7030A0"/></a:accent5>'
        '<a:accent6><a:srgbClr val="00B0F0"/></a:accent6>'
        '<a:hlink><a:srgbClr val="0563C1"/></a:hlink>'
        '<a:folHlink><a:srgbClr val="954F72"/></a:folHlink>'
        "</a:clrScheme>"
        '<a:fontScheme name="Academic Clean">'
        f'<a:majorFont><a:latin typeface="{esc(latin)}"/><a:ea typeface="{esc(ea)}"/><a:cs typeface=""/></a:majorFont>'
        f'<a:minorFont><a:latin typeface="{esc(latin)}"/><a:ea typeface="{esc(ea)}"/><a:cs typeface=""/></a:minorFont>'
        "</a:fontScheme>"
        '<a:fmtScheme name="Academic Clean">'
        "<a:fillStyleLst>"
        '<a:solidFill><a:schemeClr val="phClr"/></a:solidFill>'
        + _grad("D9E2F3", "FFFFFF")
        + _grad("FFFFFF", "D9E2F3", 2700000)
        + "</a:fillStyleLst>"
        "<a:lnStyleLst>"
        '<a:ln w="6350" cap="flat" cmpd="sng" algn="ctr"><a:solidFill><a:schemeClr val="phClr"/></a:solidFill><a:prstDash val="solid"/><a:miter lim="800000"/></a:ln>'
        '<a:ln w="12700" cap="flat" cmpd="sng" algn="ctr"><a:solidFill><a:schemeClr val="phClr"/></a:solidFill><a:prstDash val="solid"/><a:miter lim="800000"/></a:ln>'
        '<a:ln w="19050" cap="flat" cmpd="sng" algn="ctr"><a:solidFill><a:schemeClr val="phClr"/></a:solidFill><a:prstDash val="solid"/><a:miter lim="800000"/></a:ln>'
        "</a:lnStyleLst>"
        "<a:effectStyleLst><a:effectStyle><a:effectLst/></a:effectStyle>"
        "<a:effectStyle><a:effectLst/></a:effectStyle>"
        "<a:effectStyle><a:effectLst/></a:effectStyle></a:effectStyleLst>"
        "<a:bgFillStyleLst>"
        '<a:solidFill><a:schemeClr val="phClr"/></a:solidFill>'
        + _grad("FFFFFF", "D9E2F3")
        + _grad("D9E2F3", "FFFFFF", 2700000)
        + "</a:bgFillStyleLst>"
        "</a:fmtScheme>"
        "</a:themeElements>"
        f'<a:objectDefaults/><a:extraClrSchemeLst/>'
        "</a:theme>"
    )


def _ph_shape(shape_id, name, ph_type, idx, x, y, cx, cy, lines, size=2000, bold=False,
              color="tx1", align="l", valign="t", anchor="t", autofit=True, bullet=False):
    """One placeholder shape. ``ph_type``/``idx`` are None for a plain text box.

    ``size`` and every per-paragraph size are in points; DrawingML wants
    hundredths of a point, so they are multiplied here exactly once.
    """
    if ph_type:
        nv = (f'<p:nvSpPr><p:cNvPr id="{shape_id}" name="{esc(name)}"/>'
              '<p:cNvSpPr><a:spLocks noGrp="1"/></p:cNvSpPr>'
              f'<p:nvPr><p:ph type="{ph_type}"' + (f' idx="{idx}"' if idx is not None else "") + "/></p:nvPr></p:nvSpPr>")
    else:
        nv = (f'<p:nvSpPr><p:cNvPr id="{shape_id}" name="{esc(name)}"/>'
              '<p:cNvSpPr><a:spLocks noGrp="1"/></p:cNvSpPr><p:nvPr/></p:nvSpPr>')
    xfrm = ""
    if x is not None:
        xfrm = (f'<a:xfrm><a:off x="{emu(x)}" y="{emu(y)}"/>'
                f'<a:ext cx="{emu(cx)}" cy="{emu(cy)}"/></a:xfrm>')
    body = '<a:bodyPr' + (' wrap="square"' if autofit else "") + f' anchor="{anchor}">'
    body += '<a:normAutofit/>' if autofit else '<a:noAutofit/>'
    body += "</a:bodyPr>"
    paras = []
    for line in lines:
        if isinstance(line, str):
            line = {"text": line}
        psize = line.get("size", size)
        pbold = line.get("bold", bold)
        pcolor = line.get("color", color)
        palign = line.get("align", align)
        lvl = line.get("level", 0)
        run_props = (f' lang="zh-CN" altLang="en-US" sz="{int(round(float(psize) * 100))}"'
                     + (' b="1"' if pbold else ""))
        fill = _color_fill(pcolor)
        bu = ""
        if line.get("bullet", bullet):
            bu = '<a:buFont typeface="Arial"/><a:buChar char="&#8226;"/>'
        else:
            bu = "<a:buNone/>"
        paras.append(
            f'<a:p><a:pPr lvl="{lvl}" algn="{palign}">{bu}</a:pPr>'
            f'<a:r><a:rPr{run_props}>{fill}</a:rPr><a:t>{esc(line.get("text", ""))}</a:t></a:r>'
            "</a:p>"
        )
    if not paras:
        paras.append(f'<a:p><a:endParaRPr lang="zh-CN"/></a:p>')
    return (f"<p:sp>{nv}<p:spPr>{xfrm}</p:spPr><p:txBody>{body}<a:lstStyle/>"
            + "".join(paras) + "</p:txBody></p:sp>")


def _color_fill(color):
    if not color:
        return ""
    if re.fullmatch(r"[0-9A-Fa-f]{6}", str(color)):
        return f'<a:solidFill><a:srgbClr val="{color}"/></a:solidFill>'
    if color.startswith("#"):
        return f'<a:solidFill><a:srgbClr val="{color[1:]}"/></a:solidFill>'
    if color.upper().startswith("RGB:"):
        return f'<a:solidFill><a:srgbClr val="{color[4:]}"/></a:solidFill>'
    return f'<a:solidFill><a:schemeClr val="{color}"/></a:solidFill>'


def _empty_tree():
    return (
        '<p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr>'
        '<p:grpSpPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="0" cy="0"/>'
        '<a:chOff x="0" y="0"/><a:chExt cx="0" cy="0"/></a:xfrm></p:grpSpPr>'
    )


def _norm_lines(lines, default_size):
    out = []
    for line in lines or []:
        if isinstance(line, dict):
            item = dict(line)
            item.setdefault("size", default_size)
            out.append(item)
        else:
            out.append({"text": str(line), "size": default_size})
    return out


def skeleton(size=(12192000, 6858000), latin="Arial", ea="Microsoft YaHei",
             dark="1F3864", accent="2E75B6"):
    """Return (parts, layouts) for a from-scratch presentation."""
    W, H = size
    parts = {}

    def frac(x, y, w, h):
        return (int(W * x), int(H * y), int(W * w), int(H * h))

    title_box = frac(0.075, 0.105, 0.85, 0.16)
    body_box = frac(0.075, 0.30, 0.85, 0.56)
    sub_box = frac(0.075, 0.62, 0.85, 0.14)
    half_w = 0.415
    left_box = frac(0.075, 0.30, half_w, 0.56)
    right_box = frac(0.51, 0.30, half_w, 0.56)

    layouts = [
        {"key": "title", "name": "Title Slide", "type": "title", "ph": [
            ("ctrTitle", 1, "Title", title_box),
            ("subTitle", 2, "Subtitle", sub_box)]},
        {"key": "bullets", "name": "Title and Content", "type": "obj", "ph": [
            ("title", None, "Title", title_box),
            ("body", 1, "Content", body_box)]},
        {"key": "section", "name": "Section Header", "type": "secHead", "ph": [
            ("title", 1, "Section Title", frac(0.075, 0.34, 0.85, 0.18)),
            ("body", 2, "Section Text", sub_box)]},
        {"key": "title-only", "name": "Title Only", "type": "titleOnly", "ph": [
            ("title", None, "Title", title_box)]},
        {"key": "two-content", "name": "Two Content", "type": "twoObj", "ph": [
            ("title", None, "Title", title_box),
            ("body", 1, "Left", left_box),
            ("body2", 2, "Right", right_box)]},
        {"key": "closing", "name": "Closing", "type": "titleOnly", "ph": [
            ("title", 1, "Closing Title", frac(0.075, 0.38, 0.85, 0.18)),
            ("body", 2, "Closing Text", sub_box)]},
    ]

    # ---- master -----------------------------------------------------------
    master_ph = _ph_shape(2, "Title Placeholder 1", "title", None, *title_box,
                          [""], size=32, bold=True, color="tx1", align="l")
    master_ph += _ph_shape(3, "Text Placeholder 2", "body", 1, *body_box,
                           [""], size=20, color="tx1", bullet=True)
    parts["ppt/slideMasters/slideMaster1.xml"] = XML_HEAD + (
        f'<p:sldMaster xmlns:a="{NS_A}" xmlns:r="{NS_R}" xmlns:p="{NS_P}">'
        "<p:cSld>"
        '<p:bg><p:bgRef idx="1001"><a:schemeClr val="bg1"/></p:bgRef></p:bg>'
        f"<p:spTree>{_empty_tree()}{master_ph}</p:spTree>"
        "</p:cSld>"
        '<p:clrMap bg1="lt1" tx1="dk1" bg2="lt2" tx2="dk2" accent1="accent1" '
        'accent2="accent2" accent3="accent3" accent4="accent4" accent5="accent5" '
        'accent6="accent6" hlink="hlink" folHlink="folHlink"/>'
        "<p:sldLayoutIdLst>"
        + "".join(f'<p:sldLayoutId id="{2147483649 + i}" r:id="rId{i + 1}"/>'
                  for i in range(len(layouts)))
        + "</p:sldLayoutIdLst>"
        "<p:txStyles>"
        '<p:titleStyle><a:lvl1pPr algn="l"><a:defRPr sz="3200" b="1">'
        '<a:solidFill><a:schemeClr val="tx1"/></a:solidFill>'
        '<a:latin typeface="+mj-lt"/></a:defRPr></a:lvl1pPr></p:titleStyle>'
        '<p:bodyStyle><a:lvl1pPr marL="285750" indent="-285750"><a:defRPr sz="2000">'
        '<a:solidFill><a:schemeClr val="tx1"/></a:solidFill>'
        '<a:latin typeface="+mn-lt"/></a:defRPr>'
        '<a:buFont typeface="Arial"/><a:buChar char="&#8226;"/></a:lvl1pPr></p:bodyStyle>'
        '<p:otherStyle><a:lvl1pPr><a:defRPr sz="1800">'
        '<a:solidFill><a:schemeClr val="tx1"/></a:solidFill></a:defRPr></a:lvl1pPr></p:otherStyle>'
        "</p:txStyles>"
        "</p:sldMaster>"
    )
    parts["ppt/slideMasters/_rels/slideMaster1.xml.rels"] = XML_HEAD + (
        f'<Relationships xmlns="{NS_PKG_REL}">'
        + "".join(
            f'<Relationship Id="rId{i + 1}" Type="{REL}/slideLayout" '
            f'Target="../slideLayouts/slideLayout{i + 1}.xml"/>'
            for i in range(len(layouts)))
        + f'<Relationship Id="rId{len(layouts) + 1}" Type="{REL}/theme" '
        f'Target="../theme/theme1.xml"/>'
        "</Relationships>"
    )

    # ---- layouts ----------------------------------------------------------
    for i, layout in enumerate(layouts):
        shapes = []
        sid = 2
        for ph_type, idx, name, box in layout["ph"]:
            default_size = 40 if ph_type == "ctrTitle" else (
                18 if ph_type == "subTitle" else (32 if ph_type == "title" else 20))
            bold = ph_type in ("ctrTitle", "title") or (layout["key"] == "section" and idx == 1)
            shapes.append(_ph_shape(sid, f"{name} Placeholder", ph_type, idx, *box,
                                    [""], size=default_size, bold=bold,
                                    align="ctr" if layout["key"] in ("title", "closing") and ph_type != "body" else "l",
                                    bullet=ph_type in ("body", "body2") and layout["key"] == "bullets"))
            sid += 1
        parts[f"ppt/slideLayouts/slideLayout{i + 1}.xml"] = XML_HEAD + (
            f'<p:sldLayout xmlns:a="{NS_A}" xmlns:r="{NS_R}" xmlns:p="{NS_P}" '
            f'type="{layout["type"]}" preserve="1">'
            f'<p:cSld name="{esc(layout["name"])}">'
            f"<p:spTree>{_empty_tree()}{''.join(shapes)}</p:spTree></p:cSld>"
            "<p:clrMapOvr><a:masterClrMapping/></p:clrMapOvr></p:sldLayout>"
        )
        parts[f"ppt/slideLayouts/_rels/slideLayout{i + 1}.xml.rels"] = XML_HEAD + (
            f'<Relationships xmlns="{NS_PKG_REL}">'
            f'<Relationship Id="rId1" Type="{REL}/slideMaster" '
            f'Target="../slideMasters/slideMaster1.xml"/></Relationships>'
        )
        layout["part"] = f"ppt/slideLayouts/slideLayout{i + 1}.xml"
        layout["phs"] = [
            {"type": t, "idx": ix, "name": n, "box": b} for t, ix, n, b in layout["ph"]
        ]
        del layout["ph"]

    parts["ppt/theme/theme1.xml"] = theme_xml(latin, ea, dark, accent)
    parts["ppt/presProps.xml"] = XML_HEAD + (
        f'<p:presentationPr xmlns:a="{NS_A}" xmlns:r="{NS_R}" xmlns:p="{NS_P}"/>'
    )
    parts["ppt/viewProps.xml"] = XML_HEAD + (
        f'<p:viewPr xmlns:a="{NS_A}" xmlns:r="{NS_R}" xmlns:p="{NS_P}">'
        "<p:normalViewPr><p:restoredLeft sz=\"15620\"/><p:restoredTop sz=\"94660\"/></p:normalViewPr>"
        "<p:gridSpacing cx=\"76200\" cy=\"76200\"/></p:viewPr>"
    )
    parts["ppt/tableStyles.xml"] = XML_HEAD + (
        f'<a:tblStyleLst xmlns:a="{NS_A}" def="{{5C22544A-7EE6-4342-B048-85BDC9FD1C3A}}"/>'
    )
    parts["docProps/app.xml"] = XML_HEAD + (
        '<Properties xmlns="http://schemas.openxmlformats.org/officeDocument/2006/extended-properties" '
        'xmlns:vt="http://schemas.openxmlformats.org/officeDocument/2006/docPropsVTypes">'
        "<Application>academic-slide-builder</Application></Properties>"
    )
    parts["_rels/.rels"] = XML_HEAD + (
        f'<Relationships xmlns="{NS_PKG_REL}">'
        f'<Relationship Id="rId1" Type="{REL}/officeDocument" Target="ppt/presentation.xml"/>'
        '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/package/2006/relationships/metadata/core-properties" Target="docProps/core.xml"/>'
        f'<Relationship Id="rId3" Type="{REL}/extended-properties" Target="docProps/app.xml"/>'
        "</Relationships>"
    )
    return parts, layouts


class Slide:
    def __init__(self, part, layout, shapes, notes=""):
        self.part = part
        self.layout = layout
        self.shapes = shapes
        self.notes = notes


class Deck:
    """Minimal presentation writer."""

    def __init__(self, template=None, latin="Arial", ea="Microsoft YaHei",
                 dark="1F3864", accent="2E75B6", title="", author=""):
        self.title = title
        self.author = author
        self.slides = []
        self.media = {}
        self.layouts = []
        self.template = template
        if template and os.path.exists(template):
            self._load_template(template)
        else:
            parts, layouts = skeleton((12192000, 6858000), latin, ea, dark, accent)
            self.parts = parts
            self.layouts = layouts
            self.size = (12192000, 6858000)
            self._init_presentation()

    # -- template -----------------------------------------------------------
    def _load_template(self, path):
        import xml.etree.ElementTree as ET
        self.parts = {}
        self._media_from_template = {}
        with zipfile.ZipFile(path) as zf:
            names = zf.namelist()
            for name in names:
                self.parts[name] = zf.read(name)
        self._template_ct = None
        if "[Content_Types].xml" in self.parts:
            try:
                self._template_ct = ET.fromstring(self.parts["[Content_Types].xml"])
            except Exception:
                self._template_ct = None
        self._template_notes_master = None
        for name in self.parts:
            if re.match(r"ppt/notesMasters/notesMaster\d+\.xml$", name):
                self._template_notes_master = name
                break
        pres = ET.fromstring(self.parts["ppt/presentation.xml"])
        sz = pres.find(f"{{{NS_P}}}sldSz")
        self.size = (int(sz.get("cx")), int(sz.get("cy"))) if sz is not None else (12192000, 6858000)
        self.pres_rels = ET.fromstring(self.parts["ppt/_rels/presentation.xml.rels"])
        self.layouts = []
        # placeholder geometry often lives on the master, not the layout
        self._master_boxes = {}
        for name in self.parts:
            if re.match(r"ppt/slideMasters/slideMaster\d+\.xml$", name):
                try:
                    master = ET.fromstring(self.parts[name])
                except Exception:  # noqa: BLE001
                    continue
                for sp in master.iter(f"{{{NS_P}}}sp"):
                    ph = sp.find(f"{{{NS_P}}}nvSpPr/{{{NS_P}}}nvPr/{{{NS_P}}}ph")
                    if ph is None:
                        continue
                    xfrm = sp.find(f"{{{NS_P}}}spPr/{{{NS_A}}}xfrm")
                    if xfrm is None:
                        continue
                    off = xfrm.find(f"{{{NS_A}}}off")
                    ext = xfrm.find(f"{{{NS_A}}}ext")
                    if off is None or ext is None:
                        continue
                    key = ph.get("type") or ""
                    self._master_boxes.setdefault(key, (
                        int(off.get("x")), int(off.get("y")),
                        int(ext.get("cx")), int(ext.get("cy"))))
        for rel in self.pres_rels.findall(f"{{{NS_PKG_REL}}}Relationship"):
            if rel.get("Type", "").endswith("/slideMaster"):
                target = "ppt/" + rel.get("Target", "").replace("../", "")
                master_rels = "ppt/slideMasters/_rels/" + os.path.basename(target) + ".rels"
                if master_rels not in self.parts:
                    continue
                mrels = ET.fromstring(self.parts[master_rels])
                for mr in mrels.findall(f"{{{NS_PKG_REL}}}Relationship"):
                    if not mr.get("Type", "").endswith("/slideLayout"):
                        continue
                    lname = "ppt/" + mr.get("Target", "").replace("../", "")
                    if lname not in self.parts:
                        continue
                    root = ET.fromstring(self.parts[lname])
                    csld = root.find(f"{{{NS_P}}}cSld")
                    phs = []
                    for sp in root.iter(f"{{{NS_P}}}sp"):
                        ph = sp.find(f"{{{NS_P}}}nvSpPr/{{{NS_P}}}nvPr/{{{NS_P}}}ph")
                        if ph is None:
                            continue
                        box = None
                        xfrm = sp.find(f"{{{NS_P}}}spPr/{{{NS_A}}}xfrm")
                        if xfrm is not None:
                            off = xfrm.find(f"{{{NS_A}}}off")
                            ext = xfrm.find(f"{{{NS_A}}}ext")
                            if off is not None and ext is not None:
                                box = (int(off.get("x")), int(off.get("y")),
                                       int(ext.get("cx")), int(ext.get("cy")))
                        phs.append({"type": ph.get("type"), "idx": ph.get("idx"),
                                    "name": ph.get("name") or "", "box": box})
                    if box is None and ph.get("type") in self._master_boxes:
                        phs[-1]["box"] = self._master_boxes[ph.get("type")]
                    self.layouts.append({
                        "key": _layout_key((csld.get("name") if csld is not None else "") or ""),
                        "name": (csld.get("name") if csld is not None else "") or "",
                        "part": lname,
                        "phs": phs,
                    })
        # drop existing slides and note slides: rebuild keeps the template anatomy
        drop = [n for n in self.parts
                if re.match(r"ppt/slides/slide\d+\.xml$", n)
                or re.match(r"ppt/slides/_rels/slide\d+\.xml\.rels$", n)
                or re.match(r"ppt/notesSlides/notesSlide\d+\.xml$", n)
                or re.match(r"ppt/notesSlides/_rels/notesSlide\d+\.xml\.rels$", n)]
        for name in drop:
            del self.parts[name]
        self._init_presentation()

    # -- package plumbing ---------------------------------------------------
    def _init_presentation(self):
        self._slide_rels = []   # rId -> target
        self._next_media = 1
        self._next_notes = 1

    def _media_part(self, path):
        key = os.path.abspath(path)
        if key in self.media:
            return self.media[key]
        ext = os.path.splitext(path)[1].lower()
        # content-addressed names keep the package byte-identical across runs
        # even when the same image sits at a different temporary path
        with open(path, "rb") as fh:
            digest = hashlib.sha1(fh.read()).hexdigest()[:8]
        part = f"ppt/media/image{self._next_media}_{digest}{ext}"
        self._next_media += 1
        with open(path, "rb") as fh:
            self.parts[part] = fh.read()
        self.media[key] = part
        return part

    def add_slide(self, layout_key, shapes, notes="", background=None):
        layout = layout_key if isinstance(layout_key, dict) else self._pick_layout(layout_key)
        index = len(self.slides) + 1
        part = f"ppt/slides/slide{index}.xml"
        xml, rels = self._slide_xml(shapes, layout, index)
        self.parts[part] = xml
        if rels:
            self.parts[f"ppt/slides/_rels/slide{index}.xml.rels"] = rels
        slide = Slide(part, layout, shapes, notes)
        self.slides.append(slide)
        if notes:
            self._write_notes(index, notes)
        return slide

    def _write_notes(self, index, text):
        nidx = self._next_notes
        self._next_notes += 1
        part = f"ppt/notesSlides/notesSlide{nidx}.xml"
        paras = []
        for line in str(text).split("\n"):
            paras.append('<a:p><a:r><a:rPr lang="zh-CN" altLang="en-US" sz="1200"/>'
                         f"<a:t>{esc(line)}</a:t></a:r></a:p>")
        if not paras:
            paras.append("<a:p/>")
        self.parts[part] = XML_HEAD + (
            f'<p:notes xmlns:a="{NS_A}" xmlns:r="{NS_R}" xmlns:p="{NS_P}">'
            f"<p:cSld><p:spTree>{_empty_tree()}"
            '<p:sp><p:nvSpPr><p:cNvPr id="2" name="Notes Placeholder 1"/>'
            '<p:cNvSpPr><a:spLocks noGrp="1"/></p:cNvSpPr>'
            '<p:nvPr><p:ph type="body" idx="1"/></p:nvPr></p:nvSpPr><p:spPr/>'
            f"<p:txBody><a:bodyPr/><a:lstStyle/>{''.join(paras)}</p:txBody></p:sp>"
            "</p:spTree></p:cSld><p:clrMapOvr><a:masterClrMapping/></p:clrMapOvr></p:notes>"
        )
        self.parts[f"ppt/notesSlides/_rels/notesSlide{nidx}.xml.rels"] = XML_HEAD + (
            f'<Relationships xmlns="{NS_PKG_REL}">'
            f'<Relationship Id="rId1" Type="{REL}/notesMaster" Target="../notesMasters/notesMaster1.xml"/>'
            f'<Relationship Id="rId2" Type="{REL}/slide" Target="../slides/slide{index}.xml"/>'
            "</Relationships>"
        )
        rels_part = f"ppt/slides/_rels/slide{index}.xml.rels"
        current = self.parts.get(rels_part, "")
        if current:
            current = current.replace(
                "</Relationships>",
                f'<Relationship Id="rIdNotes" Type="{REL}/notesSlide" '
                f'Target="../notesSlides/notesSlide{nidx}.xml"/></Relationships>')
            self.parts[rels_part] = current

    def _slide_xml(self, shapes, layout, index):
        body = []
        sid = 2
        rels = []
        image_rels = []
        for shape in shapes:
            kind = shape.get("kind", "text")
            if kind == "text":
                ph_key = shape.get("ph")
                ph = self._resolve_ph(layout, ph_key) if ph_key else None
                box = shape.get("box") or (ph or {}).get("box")
                if ph_key and ph is None:
                    # requested placeholder does not exist in this layout
                    box = shape.get("box") or layout["phs"][0]["box"]
                body.append(_ph_shape(
                    sid, shape.get("name") or f"TextBox {sid}",
                    (ph or {}).get("type") if ph_key and ph else None,
                    (ph or {}).get("idx") if ph_key and ph else None,
                    *(box or (0, 0, 100, 100)),
                    _norm_lines(shape.get("paras") or shape.get("lines"), shape.get("size", 1800)),
                    size=shape.get("size", 18),
                    bold=shape.get("bold", False),
                    color=shape.get("color", "tx1"),
                    align=shape.get("align", "l"),
                    anchor=shape.get("anchor", "t"),
                    autofit=shape.get("autofit", True),
                    bullet=shape.get("bullet", False),
                ))
                sid += 1
            elif kind == "rect":
                box = shape.get("box") or (0, 0, 100000, 100000)
                fill = _color_fill(shape.get("fill", "accent1"))
                line = ""
                if shape.get("line"):
                    line = (f'<a:ln w="{int(shape.get("line_width", 12700))}">'
                            f'{_color_fill(shape["line"])}</a:ln>')
                body.append(
                    f'<p:sp><p:nvSpPr><p:cNvPr id="{sid}" name="{esc(shape.get("name") or f"Shape {sid}")}"/>'
                    '<p:cNvSpPr/><p:nvPr/></p:nvSpPr>'
                    f'<p:spPr><a:xfrm><a:off x="{emu(box[0])}" y="{emu(box[1])}"/>'
                    f'<a:ext cx="{emu(box[2])}" cy="{emu(box[3])}"/></a:xfrm>'
                    f'<a:prstGeom prst="{shape.get("prst", "rect")}"><a:avLst/></a:prstGeom>'
                    f'{fill}{line}</p:spPr>'
                    f'<p:txBody><a:bodyPr/><a:lstStyle/><a:p><a:endParaRPr lang="zh-CN"/></a:p></p:txBody></p:sp>'
                )
                sid += 1
            elif kind == "pic":
                path = shape["path"]
                part = self._media_part(path)
                rid = f"rIdImg{len(image_rels) + 2}"
                image_rels.append((rid, part))
                box = shape.get("box")
                if not box:
                    w, h, dpi_x, dpi_y = image_size(path)
                    box = _fit_box(self.size, w, h)
                body.append(
                    f'<p:pic><p:nvPicPr><p:cNvPr id="{sid}" name="{esc(os.path.basename(path))}"/>'
                    '<p:cNvPicPr><a:picLocks noChangeAspect="1"/></p:cNvPicPr><p:nvPr/></p:nvPicPr>'
                    f'<p:blipFill><a:blip r:embed="{rid}"/><a:stretch><a:fillRect/></a:stretch></p:blipFill>'
                    f'<p:spPr><a:xfrm><a:off x="{emu(box[0])}" y="{emu(box[1])}"/>'
                    f'<a:ext cx="{emu(box[2])}" cy="{emu(box[3])}"/></a:xfrm>'
                    '<a:prstGeom prst="rect"><a:avLst/></a:prstGeom></p:spPr></p:pic>'
                )
                sid += 1
        shapes_xml = "".join(body)
        xml = XML_HEAD + (
            f'<p:sld xmlns:a="{NS_A}" xmlns:r="{NS_R}" xmlns:p="{NS_P}">'
            f'<p:cSld><p:spTree>{_empty_tree()}{shapes_xml}</p:spTree></p:cSld>'
            "<p:clrMapOvr><a:masterClrMapping/></p:clrMapOvr></p:sld>"
        )
        rel_parts = [
            f'<Relationship Id="rId1" Type="{REL}/slideLayout" Target="../slideLayouts/{os.path.basename(layout["part"])}"/>'
        ]
        for rid, part in image_rels:
            rel_parts.append(f'<Relationship Id="{rid}" Type="{REL}/image" Target="../media/{os.path.basename(part)}"/>')
        rels = XML_HEAD + f'<Relationships xmlns="{NS_PKG_REL}">' + "".join(rel_parts) + "</Relationships>"
        return xml, rels

    def _pick_layout(self, key):
        if not self.layouts:
            raise RuntimeError("no layouts")
        by_key = {l["key"]: l for l in self.layouts}
        if key in by_key:
            return by_key[key]
        return self.layouts[0]

    def _resolve_ph(self, layout, key):
        if not key:
            return None
        aliases = {
            "title": ("title", "ctrTitle"),
            "subtitle": ("subTitle", "body"),
            "body": ("body", "obj", "tx"),
            "body2": ("body2",),
        }
        wanted = aliases.get(key, (key,))
        phs = layout.get("phs") or []
        if key in ("body",):
            bodies = [p for p in phs if p["type"] in ("body", "obj", "tx")]
            return bodies[0] if bodies else None
        if key == "body2":
            bodies = [p for p in phs if p["type"] in ("body", "obj", "tx")]
            return bodies[1] if len(bodies) > 1 else (bodies[0] if bodies else None)
        for ph in phs:
            if ph["type"] in wanted:
                return ph
        return None

    def save(self, path):
        self._finalise()
        os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
        with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zf:
            for name in sorted(self.parts):
                info = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
                info.compress_type = zipfile.ZIP_DEFLATED
                info.external_attr = 0o600 << 16
                data = self.parts[name]
                zf.writestr(info, data if isinstance(data, bytes) else data.encode("utf-8"))

    def _finalise(self):
        n = len(self.slides)
        notes_master_part = (getattr(self, "_template_notes_master", None)
                             or "ppt/notesMasters/notesMaster1.xml")
        sld_ids = "".join(
            f'<p:sldId id="{256 + i}" r:id="rId{100 + i}"/>' for i in range(n))
        self.parts["ppt/presentation.xml"] = XML_HEAD + (
            f'<p:presentation xmlns:a="{NS_A}" xmlns:r="{NS_R}" xmlns:p="{NS_P}" saveSubsetFonts="1">'
            '<p:sldMasterIdLst><p:sldMasterId id="2147483648" r:id="rId1"/></p:sldMasterIdLst>'
            '<p:notesMasterIdLst><p:notesMasterId r:id="rId7"/></p:notesMasterIdLst>'
            f"<p:sldIdLst>{sld_ids}</p:sldIdLst>"
            f'<p:sldSz cx="{self.size[0]}" cy="{self.size[1]}"/>'
            '<p:notesSz cx="6858000" cy="9144000"/>'
            '<p:defaultTextStyle><a:lvl1pPr><a:defRPr sz="1800"/></a:lvl1pPr></p:defaultTextStyle>'
            "</p:presentation>"
        )
        rels = [
            f'<Relationship Id="rId1" Type="{REL}/slideMaster" Target="slideMasters/slideMaster1.xml"/>',
            f'<Relationship Id="rId3" Type="{REL}/theme" Target="theme/theme1.xml"/>',
            f'<Relationship Id="rId4" Type="{REL}/presProps" Target="presProps.xml"/>',
            f'<Relationship Id="rId5" Type="{REL}/viewProps" Target="viewProps.xml"/>',
            f'<Relationship Id="rId6" Type="{REL}/tableStyles" Target="tableStyles.xml"/>',
            f'<Relationship Id="rId7" Type="{REL}/notesMaster" Target="notesMasters/{os.path.basename(notes_master_part)}"/>',
        ]
        for i, slide in enumerate(self.slides):
            rels.append(f'<Relationship Id="rId{100 + i}" Type="{REL}/slide" Target="slides/{os.path.basename(slide.part)}"/>')
        self.parts["ppt/_rels/presentation.xml.rels"] = XML_HEAD + (
            f'<Relationships xmlns="{NS_PKG_REL}">' + "".join(rels) + "</Relationships>")
        if not getattr(self, "_template_notes_master", None):
            self.parts[notes_master_part] = XML_HEAD + (
            f'<p:notesMaster xmlns:a="{NS_A}" xmlns:r="{NS_R}" xmlns:p="{NS_P}">'
            f"<p:cSld><p:spTree>{_empty_tree()}"
            '<p:sp><p:nvSpPr><p:cNvPr id="2" name="Slide Image Placeholder 1"/>'
            '<p:cNvSpPr><a:spLocks noGrp="1" noRot="1" noChangeAspect="1"/></p:cNvSpPr>'
            '<p:nvPr><p:ph type="sldImg" idx="2"/></p:nvPr></p:nvSpPr>'
            '<p:spPr><a:xfrm><a:off x="381000" y="685800"/><a:ext cx="6096000" cy="3429000"/></a:xfrm>'
            '<a:prstGeom prst="rect"><a:avLst/></a:prstGeom></p:spPr></p:sp>'
            '<p:sp><p:nvSpPr><p:cNvPr id="3" name="Notes Placeholder 2"/>'
            '<p:cNvSpPr><a:spLocks noGrp="1"/></p:cNvSpPr>'
            '<p:nvPr><p:ph type="body" sz="quarter" idx="3"/></p:nvPr></p:nvSpPr>'
            '<p:spPr><a:xfrm><a:off x="685800" y="4343400"/><a:ext cx="5486400" cy="4114800"/></a:xfrm>'
            '<a:prstGeom prst="rect"><a:avLst/></a:prstGeom></p:spPr>'
            '<p:txBody><a:bodyPr/><a:lstStyle/><a:p><a:endParaRPr lang="zh-CN"/></a:p></p:txBody></p:sp>'
            "</p:spTree></p:cSld>"
            '<p:clrMap bg1="lt1" tx1="dk1" bg2="lt2" tx2="dk2" accent1="accent1" '
            'accent2="accent2" accent3="accent3" accent4="accent4" accent5="accent5" '
            'accent6="accent6" hlink="hlink" folHlink="folHlink"/>'
            "</p:notesMaster>"
            )
            self.parts["ppt/notesMasters/_rels/notesMaster1.xml.rels"] = XML_HEAD + (
            f'<Relationships xmlns="{NS_PKG_REL}">'
            f'<Relationship Id="rId1" Type="{REL}/theme" Target="../theme/theme1.xml"/>'
            "</Relationships>")
        # content types
        overrides = [
            ("/ppt/presentation.xml", CONTENT_TYPES["presentation"]),
            ("/ppt/slideMasters/slideMaster1.xml", CONTENT_TYPES["slideMaster"]),
            ("/ppt/theme/theme1.xml", CONTENT_TYPES["theme"]),
            ("/ppt/presProps.xml", CONTENT_TYPES["presProps"]),
            ("/ppt/viewProps.xml", CONTENT_TYPES["viewProps"]),
            ("/ppt/tableStyles.xml", CONTENT_TYPES["tableStyles"]),
            ("/" + notes_master_part, CONTENT_TYPES["notesMaster"]),
            ("/docProps/core.xml", CONTENT_TYPES["core"]),
            ("/docProps/app.xml", CONTENT_TYPES["app"]),
        ]
        for i, _ in enumerate(self.layouts):
            overrides.append((f"/ppt/slideLayouts/slideLayout{i + 1}.xml", CONTENT_TYPES["slideLayout"]))
        for i, _ in enumerate(self.slides):
            overrides.append((f"/ppt/slides/slide{i + 1}.xml", CONTENT_TYPES["slide"]))
        for i in range(self._next_notes - 1):
            overrides.append((f"/ppt/notesSlides/notesSlide{i + 1}.xml", CONTENT_TYPES["notesSlide"]))
        if getattr(self, "_template_ct", None) is not None:
            self.parts["[Content_Types].xml"] = _merge_content_types(self._template_ct, overrides)
        else:
            defaults = "".join(
                f'<Default Extension="{ext[1:]}" ContentType="{ct}"/>' for ext, ct in IMAGE_CT.items())
            self.parts["[Content_Types].xml"] = XML_HEAD + (
                f'<Types xmlns="{NS_CT}">'
                '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
                '<Default Extension="xml" ContentType="application/xml"/>'
                + defaults
                + "".join(f'<Override PartName="{p}" ContentType="{c}"/>' for p, c in overrides)
                + "</Types>"
            )
        epoch = os.environ.get("SOURCE_DATE_EPOCH")
        try:
            stamp = (datetime.datetime.utcfromtimestamp(int(epoch)).strftime("%Y-%m-%dT%H:%M:%SZ")
                     if epoch else datetime.datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ"))
        except Exception:  # noqa: BLE001
            stamp = datetime.datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ")
        self.parts["docProps/core.xml"] = XML_HEAD + (
            '<cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties" '
            'xmlns:dc="http://purl.org/dc/elements/1.1/" xmlns:dcterms="http://purl.org/dc/terms/" '
            'xmlns:dcmitype="http://purl.org/dc/dcmitype/" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">'
            f"<dc:title>{esc(self.title)}</dc:title><dc:creator>{esc(self.author or 'academic-slide-builder')}</dc:creator>"
            f'<dcterms:created xsi:type="dcterms:W3CDTF">{stamp}</dcterms:created>'
            "</cp:coreProperties>"
        )


def _layout_key(name):
    low = (name or "").lower()
    table = [
        (("title slide", "标题幻灯片", "title"), "title"),
        (("section", "节标题", "section header"), "section"),
        (("two content", "两栏", "comparison", "比较"), "two-content"),
        (("title only", "仅标题"), "title-only"),
        (("blank", "空白"), "blank"),
        (("content", "内容"), "bullets"),
    ]
    for needles, key in table:
        for needle in needles:
            if needle in low:
                return key
    return "bullets"


def _merge_content_types(template_root, overrides):
    """Keep the template's declararations, refresh ours, drop stale slide parts."""
    defaults, over = [], []
    seen = set()
    own_parts = {p for p, _ in overrides}
    for child in list(template_root):
        tag = child.tag.split("}")[-1]
        if tag == "Override":
            part = child.get("PartName") or ""
            if part in own_parts:
                continue
            if re.match(r"/ppt/(slides|notesSlides)/", part):
                continue
            over.append(child)
        elif tag == "Default":
            defaults.append(child)
    ns = template_root.tag.split("}")[0].strip("{") if "}" in template_root.tag else NS_CT
    body = []
    # element names are written by hand: re-serialising with ElementTree adds
    # ns0: prefixes that strict consumers (LibreOffice) refuse to load
    for child in defaults + over:
        tag = child.tag.split("}")[-1]
        attrs = "".join(f' {k}="{esc(v)}"' for k, v in child.attrib.items())
        body.append(f"<{tag}{attrs}/>")
    for part, ct in overrides:
        body.append(f'<Override PartName="{part}" ContentType="{ct}"/>')
    return XML_HEAD + f'<Types xmlns="{ns}">' + "".join(body) + "</Types>"


def _fit_box(size, w, h):
    W, H = size
    max_w, max_h = int(W * 0.82), int(H * 0.55)
    if w <= 0 or h <= 0:
        return (int(W * 0.09), int(H * 0.28), max_w, max_h)
    scale = min(max_w / w, max_h / h)
    cw, ch = int(w * scale), int(h * scale)
    return (int((W - cw) / 2), int(H * 0.26), cw, ch)


__all__ = ["Deck", "skeleton", "image_size", "CONTENT_TYPES"]
