#!/usr/bin/env python3
"""
Claude가 쓴 제안서초안.md를 Word(docx)로 바꾼다 (ROUTINE_PROMPT.md 2-c절, proposal_prep.py 다음).

  python proposal_build.py                       # out/proposal_todo.json의 공고 전부
  python proposal_build.py --md 초안.md --docx 초안.docx   # 파일 하나만 (테스트)

- 지원하는 markdown: # ~ #### 제목, 문단, - / * 글머리표(들여쓰기 2칸마다 한 단계), 1. 번호, | 표 |, > 인용, **굵게**
- 서식: 맑은 고딕, 본문 10.5pt·표 10pt, 줄 간격 1.3, 표 칸 너비는 글자 양에 비례, 인용(>)은 회색 바른 글씨(기울임 없음)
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
from docx.shared import Mm, Pt, RGBColor

FONT = "Malgun Gothic"
BODY_PT, TABLE_PT, LINE = 10.5, 10, 1.3   # 본문·표 글자 크기와 줄 간격(배수) — 쪽마다 밀도가 달라 보이지 않게 거의 같게
TEXT_W = Mm(170)                         # A4 좌우 여백 20mm 뺀 본문 폭 — 표 칸 너비를 글자 양에 맞춰 나눈다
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


def disp_len(s: str) -> float:
    """화면 폭 어림: 한글·전각 1, 영문·숫자 0.55."""
    s = s.replace("**", "")
    return sum(1 if ord(ch) > 0x2E80 else 0.55 for ch in s)


def col_widths(data: list[list[str]], ncol: int) -> list[int]:
    """칸마다 가장 긴 글과 평균 글 길이로 비율을 정한다 — 같은 너비로 나누면 짧은 칸은 비고 긴 칸은 여러 줄로 접힌다."""
    w = []
    for j in range(ncol):
        lens = [disp_len(r[j]) for r in data if j < len(r)] or [1]
        w.append(max(4, min(max(lens), 28)) * 0.5 + max(4, min(sum(lens) / len(lens), 40)) * 0.5 + 1.5)   # +1.5: 칸 안 여백
    # 칸이 가장 긴 낱말(띄어쓰기 단위)보다 좁으면 "태블/릿"처럼 낱말이 끊긴다 — 그만큼은 보장하고 나머지 칸에서 덜어낸다
    need = [max((disp_len(word) for r in data if j < len(r) for word in r[j].split()), default=1) * Pt(TABLE_PT + 0.5) + Mm(4)
            for j in range(ncol)]
    width = [TEXT_W * x / sum(w) for x in w]
    for _ in range(3):
        short = sum(max(0, need[j] - width[j]) for j in range(ncol))
        spare = sum(max(0, width[j] - need[j]) for j in range(ncol))
        if not short or spare <= short:
            break
        width = [need[j] if width[j] < need[j] else width[j] - (width[j] - need[j]) * short / spare for j in range(ncol)]
    return [int(x) for x in width]


def add_table(doc, rows: list[str]) -> None:
    data = [cells(r) for r in rows if not re.fullmatch(r"\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?", r.strip())]
    if not data:
        return
    ncol = max(len(r) for r in data)
    t = doc.add_table(rows=len(data), cols=ncol)
    t.style = "Table Grid"
    t.autofit = False
    widths = col_widths(data, ncol)
    for j, wd in enumerate(widths):
        t.columns[j].width = wd
    for i, row in enumerate(data):
        for j in range(ncol):
            c = t.cell(i, j)
            c.text = ""
            c.width = widths[j]
            add_runs(c.paragraphs[0], row[j] if j < len(row) else "", bold=(i == 0))
            for p in c.paragraphs:
                p.paragraph_format.space_after = Pt(0)
                p.paragraph_format.line_spacing = 1.1
                for run in p.runs:
                    run.font.size = Pt(TABLE_PT)
            if i == 0:
                shd = c._tc.get_or_add_tcPr().makeelement(qn("w:shd"), {qn("w:val"): "clear", qn("w:color"): "auto", qn("w:fill"): "D9E1F2"})
                c._tc.get_or_add_tcPr().append(shd)
    doc.add_paragraph()


def build(md: str, dest: Path) -> dict:
    doc = Document()
    sec = doc.sections[0]
    sec.page_width, sec.page_height = Mm(210), Mm(297)
    sec.left_margin = sec.right_margin = Mm(20)
    sec.top_margin = sec.bottom_margin = Mm(20)
    set_font(doc.styles["Normal"], BODY_PT)
    npf = doc.styles["Normal"].paragraph_format
    npf.line_spacing, npf.space_after = LINE, Pt(2)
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
            add_runs(p, s.lstrip("> ").strip())
            for run in p.runs:   # 안내문: 회색 바른 글씨 (한글 기울임은 억지로 기울여 다른 글꼴처럼 보인다)
                run.font.size = Pt(BODY_PT - 1)
                run.font.color.rgb = RGBColor(0x66, 0x66, 0x66)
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
