"""Animates the log of a real Claude Code run with Lastro (2026-12-08). Needs Pillow and the Inter and
DejaVu Sans Mono fonts. Run: python3 docs/assets/demo.py

The question, the three calls and the answer below are copied from that run. Its internal step that
only loads tool definitions is left out, and the timing is not the original one (the run took 14 s).
"""

import subprocess
import textwrap
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

BLACK, NAVY, ORANGE, GREY, WHITE = "#000000", "#14213d", "#fca311", "#e5e5e5", "#ffffff"
WIDTH, HEIGHT, LEFT = 960, 700, 36

QUESTION = "A receita da Ambev cresceu de verdade entre 2021 e 2025, ou foi só inflação? Seja breve."
CALLS = [
    ("get_financial_statement", "ABEV3 · conta 3.01 · 2021 a 2025", "CVM: receita de 5 anos"),
    ("adjust_for_inflation", "IPCA · totais anuais · preços de dez/2025", "BCB: série 433"),
    ("present_analysis", "1 gráfico · conclusão · 1 lacuna", "formato conferido"),
]
HEADLINE = "Foi só inflação."
LEAD = "Entre 2021 e 2025, a receita da Ambev subiu 21,1% em valores nominais, mas caiu 3,3% descontado o IPCA."
TABLE = [
    ("R$ bilhões", "2021", "2022", "2023", "2024", "2025"),
    ("Nominal", "72,9", "79,7", "79,7", "89,5", "88,2"),
    ("Real (preços de dez/2025)", "92,6", "92,7", "88,6", "95,3", "89,5"),
]
PATH = "O melhor ano em termos reais foi 2024, e em 2025 houve queda de 6,1%."
CAVEAT = (
    "Ressalva: pelo que sei de forma geral (não vem destes dados), a Ambev tem operações relevantes fora do Brasil. "
    "O IPCA é então uma régua imperfeita para a receita consolidada, e o câmbio também pesa."
)
UNKNOWN = (
    "O que não dá para saber aqui: quanto da variação veio de volume, preço, câmbio ou de cada país. Isso estaria "
    "nas notas por segmento e nos releases da empresa, que o Lastro não traz."
)
SOURCES = (
    "Fontes: CVM, DFPs de 2022 a 2025 (receita consolidada, conta 3.01), e BCB, SGS 433 (IPCA). A coluna nominal "
    "aparece de propósito, só para contraste com a real."
)


def font(name: str, size: int) -> ImageFont.FreeTypeFont:
    # A font file can hold several styles, so fontconfig's index is needed along with the path.
    found = subprocess.check_output(["fc-match", "-f", "%{file}|%{index}", name], text=True)
    path, index = found.split("|")
    return ImageFont.truetype(path, size, index=int(index))


REGULAR = font("Inter:style=Regular", 17)
BOLD = font("Inter:style=Bold", 17)
HEAD = font("Inter:style=Bold", 22)
SMALL = font("Inter:style=Regular", 13)
MONO = font("DejaVu Sans Mono", 15)


def frame(typed: int, calls: int, done: int, answer: int) -> Image.Image:
    """typed: characters of the question. calls: calls shown. done: calls with a result. answer: blocks shown."""
    image = Image.new("RGB", (WIDTH, HEIGHT), BLACK)
    draw = ImageDraw.Draw(image)
    draw.rectangle((0, 0, WIDTH, 48), fill=NAVY)
    draw.text((LEFT, 24), "Claude Code + Lastro", font=BOLD, fill=WHITE, anchor="lm")
    draw.text((WIDTH - LEFT, 24), "replay de uma execução real", font=SMALL, fill=ORANGE, anchor="rm")

    y = 70
    draw.text((LEFT, y), "›", font=HEAD, fill=ORANGE)
    for line in textwrap.wrap(QUESTION[:typed], 88) or [""]:
        draw.text((LEFT + 24, y + 3), line, font=REGULAR, fill=WHITE)
        y += 26
    y = 134
    for index, (name, arguments, result) in enumerate(CALLS[:calls]):
        colour = ORANGE if index < done else GREY
        draw.ellipse((LEFT, y + 5, LEFT + 10, y + 15), fill=colour)
        draw.text((LEFT + 24, y), name, font=MONO, fill=WHITE)
        draw.text((LEFT + 280, y), arguments, font=SMALL, fill=GREY)
        if index < done:
            draw.text((WIDTH - LEFT, y), result, font=SMALL, fill=ORANGE, anchor="ra")
        y += 30

    y = 242
    if answer >= 1:
        draw.line((LEFT, y - 8, WIDTH - LEFT, y - 8), fill=NAVY, width=2)
        draw.text((LEFT, y + 6), HEADLINE, font=HEAD, fill=ORANGE)
        draw.text((LEFT, y + 42), LEAD, font=REGULAR, fill=WHITE)
    y += 82
    if answer >= 2:
        draw.rounded_rectangle((LEFT, y, WIDTH - LEFT, y + 110), radius=12, fill=NAVY)
        for row, cells in enumerate(TABLE):
            top = y + 14 + row * 32
            draw.text((LEFT + 18, top), cells[0], font=BOLD if row == 0 else REGULAR, fill=GREY if row == 0 else WHITE)
            for column, cell in enumerate(cells[1:]):
                x = 400 + column * 112
                colour = GREY if row == 0 else ORANGE if row == 2 else WHITE
                draw.text((x, top), cell, font=BOLD if row != 1 else REGULAR, fill=colour, anchor="ma")
    y += 132
    for block, content, colour in ((3, PATH, WHITE), (4, CAVEAT, GREY), (5, UNKNOWN, GREY), (6, SOURCES, ORANGE)):
        lines = textwrap.wrap(content, 100)
        if answer >= block:
            for number, line in enumerate(lines):
                draw.text((LEFT, y + number * 25), line, font=REGULAR, fill=colour)
        y += len(lines) * 25 + 14
    return image


def main() -> None:
    frames: list[tuple[Image.Image, int]] = []  # image, milliseconds on screen
    for typed in range(0, len(QUESTION), 3):
        frames.append((frame(typed, 0, 0, 0), 45))
    frames.append((frame(len(QUESTION), 0, 0, 0), 600))
    for call in range(1, len(CALLS) + 1):
        frames.append((frame(len(QUESTION), call, call - 1, 0), 800))
        frames.append((frame(len(QUESTION), call, call, 0), 500))
    for block in range(1, 7):
        frames.append((frame(len(QUESTION), 3, 3, block), 1100 if block < 6 else 6000))
    images = [image for image, _ in frames]
    images[0].save(
        Path(__file__).parent / "demo.gif",
        save_all=True,
        append_images=images[1:],
        duration=[duration for _, duration in frames],
        loop=0,
        optimize=True,
    )


if __name__ == "__main__":
    main()
