"""Draws the README banner and diagrams as SVG. Run: python3 docs/assets/build.py"""

from pathlib import Path
from xml.sax.saxutils import escape

BLACK, NAVY, ORANGE, GREY, WHITE = "#000000", "#14213d", "#fca311", "#e5e5e5", "#ffffff"
FONT = "Inter, 'Segoe UI', Helvetica, Arial, sans-serif"
MONO = "'JetBrains Mono', 'SFMono-Regular', Menlo, Consolas, monospace"
HERE = Path(__file__).parent

# Box styles: (fill, stroke, title colour, subtitle colour)
STYLES = {
    "plain": (WHITE, NAVY, NAVY, NAVY),
    "soft": (GREY, GREY, NAVY, NAVY),
    "dark": (NAVY, NAVY, WHITE, GREY),
    "accent": (ORANGE, ORANGE, BLACK, BLACK),
}


def text(x, y, content, size=16, colour=NAVY, weight=400, anchor="middle", font=FONT):
    return (
        f'<text x="{x}" y="{y}" font-family="{font}" font-size="{size}" font-weight="{weight}" '
        f'fill="{colour}" text-anchor="{anchor}">{escape(content)}</text>'
    )


def box(x, y, w, h, title, subtitle="", style="plain"):
    fill, stroke, title_colour, subtitle_colour = STYLES[style]
    parts = [f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="14" fill="{fill}" stroke="{stroke}" stroke-width="2"/>']
    middle = y + h / 2
    parts.append(text(x + w / 2, middle + (-5 if subtitle else 6), title, 18, title_colour, 700))
    if subtitle:
        parts.append(text(x + w / 2, middle + 19, subtitle, 13, subtitle_colour))
    return "".join(parts)


def arrow(points, dashed=False, both=False, colour=NAVY):
    path = "M" + " L".join(f"{x} {y}" for x, y in points)
    head = "orange" if colour == ORANGE else "navy"
    extra = ' stroke-dasharray="7 6"' if dashed else ""
    start = f' marker-start="url(#{head})"' if both else ""
    return (
        f'<path d="{path}" fill="none" stroke="{colour}" stroke-width="2.5" stroke-linejoin="round"'
        f'{extra} marker-end="url(#{head})"{start}/>'
    )


def label(x, y, content, width=None):
    width = width or len(content) * 7 + 20
    return (
        f'<rect x="{x - width / 2}" y="{y - 13}" width="{width}" height="22" rx="11" fill="{WHITE}" stroke="{GREY}"/>'
        + text(x, y + 3, content, 12, NAVY, 500)
    )


def document(name, width, height, description, body, background=WHITE, border=GREY):
    markers = "".join(
        f'<marker id="{key}" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="6" markerHeight="6" '
        f'orient="auto-start-reverse"><path d="M0 0L10 5L0 10z" fill="{colour}"/></marker>'
        for key, colour in (("navy", NAVY), ("orange", ORANGE))
    )
    svg = (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}" '
        f'role="img" aria-label="{escape(description)}"><defs>{markers}</defs>'
        f'<rect x="1" y="1" width="{width - 2}" height="{height - 2}" rx="22" fill="{background}" '
        f'stroke="{border}" stroke-width="2"/>{"".join(body)}</svg>\n'
    )
    (HERE / name).write_text(svg, encoding="utf-8")


def banner():
    body = [f'<path d="M760 1H1177a22 22 0 0 1 22 22v274a22 22 0 0 1-22 22H690Z" fill="{BLACK}"/>']
    # Bars and a line: statements over the years against a macro series.
    for i, height in enumerate((62, 96, 84, 134, 176)):
        x = 816 + i * 66
        body.append(f'<rect x="{x}" y="{262 - height}" width="40" height="{height}" rx="6" fill="{GREY if i < 4 else WHITE}"/>')
    points = [(836, 168), (902, 130), (968, 142), (1034, 90), (1100, 52)]
    body.append(arrow(points, colour=ORANGE).replace('stroke-width="2.5"', 'stroke-width="5"').replace(' marker-end="url(#orange)"', ""))
    body += [f'<circle cx="{x}" cy="{y}" r="8" fill="{ORANGE}" stroke="{BLACK}" stroke-width="3"/>' for x, y in points]
    body.append(f'<rect x="72" y="62" width="56" height="8" rx="4" fill="{ORANGE}"/>')
    body.append(text(68, 160, "Lastro", 92, WHITE, 800, "start"))
    body.append(text(72, 207, "Official Brazilian financial data for AI agents", 27, GREY, 500, "start"))
    x = 72
    for chip, width in (("CVM filings", 136), ("Central Bank series", 196), ("Every number sourced", 214)):
        body.append(f'<rect x="{x}" y="238" width="{width}" height="36" rx="18" fill="none" stroke="{ORANGE}" stroke-width="2"/>')
        body.append(text(x + width / 2, 261, chip, 15, WHITE, 600))
        x += width + 12
    document("banner.svg", 1200, 320, "Lastro: official Brazilian financial data for AI agents", body, NAVY, NAVY)


def architecture():
    body = [
        f'<rect x="232" y="40" width="536" height="420" rx="18" fill="{GREY}" opacity="0.45"/>',
        text(256, 70, "LASTRO · runs on your machine", 13, NAVY, 700, "start"),
        box(24, 130, 166, 84, "MCP client", "Claude Code, Desktop", "dark"),
        box(262, 130, 210, 84, "mcp_server", "tools · resources · contracts", "accent"),
        box(528, 90, 210, 74, "domain", "periods · indicators · inflation"),
        box(528, 190, 210, 74, "storage", "read-only SQL"),
        box(528, 296, 210, 62, "DuckDB", "one local file", "dark"),
        box(262, 276, 210, 74, "connectors", "BCB client"),
        box(528, 384, 210, 62, "ingestion", "download · clean · load"),
        box(24, 276, 166, 74, "BCB", "SGS API, live", "soft"),
        box(812, 378, 164, 74, "CVM", "open data, weekly", "soft"),
        arrow([(194, 172), (258, 172)], both=True),
        label(224, 144, "stdio", 56),
        arrow([(472, 152), (500, 152), (500, 127), (524, 127)]),
        arrow([(472, 192), (500, 192), (500, 227), (524, 227)]),
        arrow([(633, 264), (633, 292)]),
        arrow([(367, 214), (367, 272)]),
        arrow([(262, 313), (194, 313)]),
        arrow([(808, 415), (742, 415)]),
        arrow([(633, 384), (633, 362)]),
    ]
    document("architecture.svg", 1000, 490, "The MCP client talks to the Lastro server, which reads DuckDB and the BCB API", body)


def ingestion():
    steps = [
        ("1", "List files", "registry, DFP, ITR,", "FCA, IPE, FRE", "plain"),
        ("2", "Download", "only what changed,", "as .part until complete", "plain"),
        ("3", "Clean and load", "Latin-1 to UTF-8,", "quirks fixed in SQL", "accent"),
        ("4", "Swap", "replace the database", "only if all of it loaded", "dark"),
    ]
    body = []
    for i, (number, title, first, second, style) in enumerate(steps):
        x = 24 + i * 244
        fill, stroke, title_colour, subtitle_colour = STYLES[style]
        body.append(f'<rect x="{x}" y="52" width="212" height="132" rx="16" fill="{fill}" stroke="{stroke}" stroke-width="2"/>')
        body.append(text(x + 106, 96, title, 19, title_colour, 700))
        body.append(text(x + 106, 130, first, 14, subtitle_colour))
        body.append(text(x + 106, 152, second, 14, subtitle_colour))
        body.append(f'<circle cx="{x + 28}" cy="52" r="18" fill="{ORANGE if style != "accent" else NAVY}"/>')
        body.append(text(x + 28, 58, number, 16, BLACK if style != "accent" else WHITE, 800))
        if i:
            body.append(arrow([(x - 30, 118), (x - 4, 118)]))
    document("ingestion.svg", 1000, 212, "Ingestion: list, download, clean and load, then swap the database", body)


def tool_call():
    lanes = [("Model", 110, "dark"), ("Tool", 370, "accent"), ("DuckDB", 630, "plain"), ("Domain", 890, "plain")]
    body = []
    for name, x, style in lanes:
        body.append(f'<path d="M{x} 78V470" stroke="{GREY}" stroke-width="3"/>')
        body.append(box(x - 80, 26, 160, 52, name, style=style))
    messages = [
        (110, 370, 128, "compare_companies(ABEV3, MGLU3, 2025)", False),
        (370, 630, 232, "resolve companies, read lines", False),
        (630, 370, 284, "rows with filing and version", True),
        (370, 890, 336, "build the period, compute", False),
        (890, 370, 388, "values and what is unavailable", True),
        (370, 110, 440, "data · provenance · warnings", True),
    ]
    for start, end, y, content, reply in messages:
        step = 6 if end > start else -6
        body.append(arrow([(start + step, y), (end - step, y)], dashed=reply))
        middle = (start + end) / 2 if abs(end - start) < 300 else start + 130 * (1 if end > start else -1)
        if "compare_companies" in content:
            body.append(text(130, y - 12, content, 13, NAVY, 600, "start", MONO))
        else:
            body.append(label(middle, y - 18, content, len(content) * 6.4 + 24))
    body.append(box(290, 150, 160, 44, "validate, trace", style="soft"))
    document("tool-call.svg", 1000, 492, "One tool call, from the model to DuckDB and the domain layer and back", body)


def periods():
    body = [text(40, 52, "How the 4th quarter appears when nobody files it", 20, NAVY, 700, "start")]
    left, september, right = 60, 690, 940
    for y, end, title, style in ((92, right, "DFP · full year", "dark"), (162, september, "ITR · 9 months", "soft")):
        body.append(box(left, y, end - left, 52, title, style=style))
    body.append(box(september, 232, right - september, 52, "Q4 = year − 9 months", style="accent"))
    for x, name in ((left, "1 Jan"), (september, "30 Sep"), (right, "31 Dec")):
        body.append(f'<path d="M{x} 80V300" stroke="{NAVY}" stroke-width="1.5" stroke-dasharray="3 5"/>')
        body.append(text(x, 324, name, 14, NAVY, 600))
    document("periods.svg", 1000, 348, "The fourth quarter is the full year minus the first nine months", body)


if __name__ == "__main__":
    for draw in (banner, architecture, ingestion, tool_call, periods):
        draw()
