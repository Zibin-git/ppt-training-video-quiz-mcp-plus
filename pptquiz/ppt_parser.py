# -*- coding: utf-8 -*-
"""PPTX -> slide text, using Python standard library only.

Reads ppt/slides/slideN.xml directly from the OOXML zip. No python-pptx
installation is required. Slide notes are read as a secondary source when
available. Older binary .ppt files are rejected with a clear message.
"""
import posixpath
import re
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

A = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
P = "{http://schemas.openxmlformats.org/presentationml/2006/main}"
R = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"

SLIDE_RE = re.compile(r"^ppt/slides/slide(\d+)\.xml$")
REL_RE = re.compile(r"^ppt/slides/_rels/slide(\d+)\.xml\.rels$")


def _natural_key(name):
    m = SLIDE_RE.match(name)
    return int(m.group(1)) if m else 0


def _paragraph_text(para):
    return "".join((t.text or "") for t in para.iter(A + "t")).strip()


def _shape_blocks(root):
    """Return [(placeholder_type, [paragraph strings])] in document order."""
    blocks = []
    for sp in root.iter(P + "sp"):
        ph = sp.find(".//" + P + "ph")
        ph_type = ph.get("type", "") if ph is not None else ""
        paras = [_paragraph_text(p) for p in sp.iter(A + "p")]
        paras = [p for p in paras if p]
        if paras:
            blocks.append((ph_type, paras))
    return blocks


def _all_paragraphs(root):
    paras = [_paragraph_text(p) for p in root.iter(A + "p")]
    return [p for p in paras if p]


def _notes_for_slide(zf, slide_name):
    """Find the notes slide linked from slideN.xml.rels, if any."""
    number = SLIDE_RE.match(slide_name).group(1)
    rel_name = "ppt/slides/_rels/slide%s.xml.rels" % number
    if rel_name not in zf.namelist():
        return ""
    try:
        rels = ET.fromstring(zf.read(rel_name))
    except ET.ParseError:
        return ""
    targets = []
    for rel in rels:
        if rel.get("Type", "").endswith("/notesSlide"):
            targets.append(rel.get("Target", ""))
    out = []
    for target in targets:
        name = posixpath.normpath(posixpath.join("ppt/slides", target))
        if name not in zf.namelist():
            continue
        try:
            root = ET.fromstring(zf.read(name))
        except ET.ParseError:
            continue
        for p in _all_paragraphs(root):
            # Speaker notes often carry a slide-number placeholder: keep only
            # text with real content, never bare digits.
            if p and not re.fullmatch(r"[\d\s./-]+", p):
                out.append(p)
    return "\n".join(out)


def parse_pptx(path):
    """Parse a .pptx file into [{index, title, bullets, notes, raw}]."""
    path = Path(path)
    suffix = path.suffix.lower()
    if suffix == ".ppt":
        raise ValueError("旧版 .ppt 无法直接解析，请另存为 .pptx 后上传")
    if suffix != ".pptx":
        raise ValueError("仅支持 .pptx 文件")

    slides = []
    with zipfile.ZipFile(path) as zf:
        names = [n for n in zf.namelist() if SLIDE_RE.match(n)]
        names.sort(key=_natural_key)
        if not names:
            raise ValueError("PPTX 中没有找到幻灯片内容")
        for idx, name in enumerate(names, 1):
            try:
                root = ET.fromstring(zf.read(name))
            except ET.ParseError:
                continue
            blocks = _shape_blocks(root)
            title = ""
            body = []
            if blocks:
                title_idx = next(
                    (i for i, (typ, _) in enumerate(blocks)
                     if typ in ("title", "ctrTitle")),
                    None,
                )
                if title_idx is None:
                    title_idx = 0
                title = " ".join(blocks[title_idx][1]).strip()
                for i, (_, paras) in enumerate(blocks):
                    if i == title_idx:
                        continue
                    body.extend(paras)
            else:
                body = _all_paragraphs(root)
                if body:
                    title = body.pop(0)

            # Collapse obvious duplicate lines inside one slide.
            seen = set()
            bullets = []
            for line in body:
                key = re.sub(r"\s+", "", line)
                if key and key not in seen:
                    seen.add(key)
                    bullets.append(line)
            notes = _notes_for_slide(zf, name)
            slides.append({
                "index": idx,
                "title": title[:160],
                "bullets": bullets[:60],
                "notes": notes[:2000],
                "raw": "\n".join([title] + bullets)[:6000],
            })
    if not slides:
        raise ValueError("幻灯片内容为空或格式无法识别")
    return slides


def slides_to_outline(slides, max_chars=24000):
    """Compact text feed for the LLM analysis step."""
    chunks = []
    for s in slides:
        lines = ["【第 %d 页】%s" % (s["index"], s["title"] or "（无标题）")]
        lines += ["- " + b for b in s["bullets"]]
        if s.get("notes"):
            lines.append("- 演讲备注：" + s["notes"].replace("\n", " / "))
        chunks.append("\n".join(lines))
    text = "\n\n".join(chunks)
    return text[:max_chars]
