#!/usr/bin/env python3
"""
Claude가 쓴 제안서초안.md를 Word(docx)로 바꾼다 (ROUTINE_PROMPT.md 2-c절, proposal_prep.py 다음).

  python proposal_build.py                       # out/proposal_todo.json의 공고 전부
  python proposal_build.py --md 초안.md --docx 초안.docx   # 파일 하나만 (테스트)

- 지원하는 markdown: # ~ #### 제목, 문단, - / * 글머리표(들여쓰기 2칸마다 한 단계), 1. 번호, | 표 |, > 인용, **굵게**
- 개조식 기호 체계(PROPOSAL_GUIDE.md 2절): 줄 머리 □ / ○ / ☐ / - / ※ 는 Word 글머리표 대신 기호를 그대로 둔 들여쓰기 문단으로 (□ 굵게).
  초안에 줄 머리 □·○가 하나라도 있으면 이 방식으로 읽는다 — 그때 "- "는 맨 아래 단계 설명. 없으면 예전처럼 - / * 를 글머리표로
- [담당자 기재·확인·작성·판단 …] / [확인 필요 …] 자리는 노란 형광으로 칠해 빈칸이 눈에 띄게 한다
- 결과: <공고 폴더>/제안서초안_<사업명 앞부분>.docx — discord_post.py가 카드에, sheet_export.py가 드라이브 공고 폴더에 붙인다
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

from docx import Document
from docx.enum.text import WD_COLOR_INDEX
from docx.oxml.ns import qn
from docx.shared import Pt, RGBColor

FONT = "Malgun Gothic"
INLINE = re.compile(r"(\*\*[^*]+\*\*|\[(?:담당자 (?:기재|확인|작성|판단|작업)|확인 필요)[^\]]*\])")
PLACEHOLDER = re.compile(r"\[(?:담당자 (?:기재|확인|작성|판단|작업)|확인 필요)[^\]]*\]")
SYM = re.compile(r"(\s*)([□○☐※]|-(?=\s))\s+(.*)")   # 개조식 기호 줄
SYM_INDENT = {"□": 0, "○": 10, "☐": 10, "-": 22, "※": 22}   # 왼쪽 들여쓰기(pt), 둘째 줄부터는 기호 뒤에 맞춤


def set_font(style_or_run, size: float | None = None) -> None:
    f = style_or_run.font
    f.name = FONT
    if size:
        f.size = Pt(size)
    el = style_or_run.element if hasattr(style_or_run, "element") else style_or_run._element
    rpr = el.get_or_add_rPr()
    fonts = rpr.find(qn("w:rFonts"))
    if fonts is None:
        fonts = rpr.makeelement(qn("w:rFonts"), {})
        rpr.append(fonts)
    for k in ("w:ascii", "w:hAnsi", "w:eastAsia", "w:cs"):
        fonts.set(qn(k), FONT)


def add_runs(par, text: str, bold: bool = False) -> None:
    for tok in INLINE.split(text):
        if not tok:
            continue
        if tok.startswith("**") and tok.endswith("**"):
            run = par.add_run(tok[2:-2])
            run.bold = True
        else:
            run = par.add_run(tok)
            run.bold = bold or None
            if PLACEHOLDER.fullmatch(tok):
                run.font.highlight_color = WD_COLOR_INDEX.YELLOW
        set_font(run)


def cells(line: str) -> list[str]:
    return [c.strip() for c in line.strip().strip("|").split("|")]


def add_table(doc, rows: list[str]) -> None:
    data = [cells(r) for r in rows if not re.fullmatch(r"\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?", r.strip())]
    if not data:
        return
    ncol = max(len(r) for r in data)
    t = doc.add_table(rows=len(data), cols=ncol)
    t.style = "Table Grid"
    for i, row in enumerate(data):
        for j in range(ncol):
            c = t.cell(i, j)
            c.text = ""
            add_runs(c.paragraphs[0], row[j] if j < len(row) else "", bold=(i == 0))
            for p in c.paragraphs:
                p.paragraph_format.space_after = Pt(0)
                for run in p.runs:
                    run.font.size = Pt(9)
            if i == 0:
                shd = c._tc.get_or_add_tcPr().makeelement(qn("w:shd"), {qn("w:val"): "clear", qn("w:color"): "auto", qn("w:fill"): "D9E1F2"})
                c._tc.get_or_add_tcPr().append(shd)
    doc.add_paragraph()


def build(md: str, dest: Path) -> dict:
    doc = Document()
    sec = doc.sections[0]
    from docx.shared import Mm
    sec.page_width, sec.page_height = Mm(210), Mm(297)
    sec.left_margin = sec.right_margin = Mm(20)
    sec.top_margin = sec.bottom_margin = Mm(20)
    set_font(doc.styles["Normal"], 10.5)
    for name, size in (("Title", 20), ("Heading 1", 15), ("Heading 2", 13), ("Heading 3", 11.5), ("Heading 4", 10.5)):
        set_font(doc.styles[name], size)
        doc.styles[name].font.color.rgb = RGBColor(0x1F, 0x2A, 0x44)
    head = sec.header.paragraphs[0]
    add_runs(head, "제안서 초안 — 자동 생성, 제출 전 담당자 검토 필수")
    for run in head.runs:
        run.font.size = Pt(8)
        run.font.color.rgb = RGBColor(0x80, 0x80, 0x80)

    lines = md.replace("\r\n", "\n").split("\n")
    sym_mode = any(re.match(r"\s*[□○]\s", ln) for ln in lines)
    i = 0
    while i < len(lines):
        ln = lines[i]
        s = ln.strip()
        if not s or re.fullmatch(r"-{3,}|\*{3,}", s):
            i += 1
            continue
        if s.startswith("|"):
            block = []
            while i < len(lines) and lines[i].strip().startswith("|"):
                block.append(lines[i])
                i += 1
            add_table(doc, block)
            continue
        m = re.match(r"(#{1,4})\s+(.*)", s)
        if m:
            level = len(m.group(1))
            if level == 1 and not any(p.style.name == "Title" for p in doc.paragraphs):
                p = doc.add_paragraph(style="Title")
            else:
                p = doc.add_paragraph(style=f"Heading {min(level, 4) if level > 1 else 1}")
            add_runs(p, m.group(2).strip())
            i += 1
            continue
        m = SYM.match(ln) if sym_mode else None
        if m:
            sym = m.group(2)
            p = doc.add_paragraph()
            pf = p.paragraph_format
            pf.left_indent = Pt(SYM_INDENT[sym] + 11)
            pf.first_line_indent = Pt(-11)
            pf.space_before = Pt(6 if sym == "□" else 1)
            pf.space_after = Pt(1)
            add_runs(p, f"{sym} {m.group(3)}", bold=(sym == "□"))
            i += 1
            continue
        m = re.match(r"(\s*)([-*•]|\d+[.)])\s+(.*)", ln)
        if m:
            depth = len(m.group(1).replace("\t", "  ")) // 2
            numbered = m.group(2)[0].isdigit()
            style = ("List Number" if numbered else "List Bullet") + (f" {min(depth + 1, 3)}" if depth else "")
            p = doc.add_paragraph(style=style)
            add_runs(p, m.group(3))
            i += 1
            continue
        if s.startswith(">"):
            p = doc.add_paragraph()
            p.paragraph_format.left_indent = Pt(12)
            add_runs(p, s.lstrip("> ").strip())
            for run in p.runs:
                run.italic = True
                run.font.color.rgb = RGBColor(0x55, 0x55, 0x55)
            i += 1
            continue
        para = [s]   # 이어지는 줄은 한 문단으로
        i += 1
        while i < len(lines) and lines[i].strip() and not re.match(r"\s*(#{1,4}\s|[-*•]\s|\d+[.)]\s|\||>)", lines[i]) \
                and not (sym_mode and SYM.match(lines[i])):
            para.append(lines[i].strip())
            i += 1
        add_runs(doc.add_paragraph(), " ".join(para))
    dest.parent.mkdir(parents=True, exist_ok=True)
    doc.save(dest)
    return {"chars": len(md), "placeholders": len(PLACEHOLDER.findall(md))}


def short(title: str, n: int = 30) -> str:
    return re.sub(r"\s+", " ", re.sub(r'[\\/:*?"<>|\[\]()\r\n\t]+', " ", title)).strip()[:n].strip()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--todo", default="out/proposal_todo.json")
    ap.add_argument("--md")
    ap.add_argument("--docx")
    a = ap.parse_args()
    if a.md:
        info = build(Path(a.md).read_text("utf-8"), Path(a.docx or Path(a.md).with_suffix(".docx")))
        print(f"만듦: {a.docx} ({info['chars']:,}자, 담당자 기재 {info['placeholders']}곳)")
        return 0
    if not Path(a.todo).is_file():
        print("제안서 초안: 할 일 목록 없음 (proposal_prep.py를 먼저 실행)")
        return 0
    todo = json.loads(Path(a.todo).read_text("utf-8"))
    made = missing = 0
    for t in todo:
        src = Path(t["draft"])
        if not src.is_file() or len(src.read_text("utf-8").strip()) < 200:
            print(f"  ! 초안 없음: {t['title'][:50]} ({src.as_posix()})")
            missing += 1
            continue
        for old in src.parent.glob("제안서초안*.docx"):
            old.unlink()
        dest = src.parent / f"제안서초안_{short(t['title'])}.docx"
        info = build(src.read_text("utf-8"), dest)
        t.update(docx=dest.as_posix(), **info)
        made += 1
        print(f"  만듦: {dest.as_posix()} ({info['chars']:,}자, 담당자 기재 {info['placeholders']}곳)")
    Path(a.todo).write_text(json.dumps(todo, ensure_ascii=False, indent=1), "utf-8")
    print(f"제안서 초안 docx: {made}건 만듦" + (f", {missing}건 초안 없음" if missing else ""))
    return 1 if missing and not made else 0


if __name__ == "__main__":
    sys.exit(main())
