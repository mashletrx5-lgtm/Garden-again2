"""
Premium score card generator — dark gaming aesthetic.
Matches the dashboard palette (index.css dark theme).
"""

import io
import math
from PIL import Image, ImageDraw, ImageFont

# ── Fonts ──────────────────────────────────────────────────────────────────
_FONT_BOLD = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"
_FONT_REG  = "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"

def _f(size: int, bold: bool = True) -> ImageFont.FreeTypeFont:
    try:
        return ImageFont.truetype(_FONT_BOLD if bold else _FONT_REG, size)
    except Exception:
        return ImageFont.load_default()

# ── Palette ────────────────────────────────────────────────────────────────
BG_TOP      = ( 8,   8,  18)   # deep dark navy top
BG_BOT      = (14,  12,  26)   # slightly warmer dark bottom
CARD        = (18,  17,  30)   # card surface
CARD2       = (24,  22,  40)   # stat box background
BORDER      = (50,  46,  80)   # subtle border
BORDER_DIM  = (32,  30,  52)   # dimmer border

PRIMARY     = (200,  60, 240)  # neon purple-pink  hsl(~285,85%,59%)
SECONDARY   = (  0, 210, 220)  # cyan
GOLD        = (255, 195,  30)  # streak gold
PURPLE      = (155, 100, 255)  # highest streak purple

GREEN       = ( 50, 215, 110)  # wins
RED         = (240,  70,  70)  # losses
FG          = (240, 238, 252)  # main text
MUTED       = (130, 124, 165)  # labels
DIM         = ( 80,  75, 110)  # very dim

# ── Helpers ────────────────────────────────────────────────────────────────
def _blend(base, color, a):
    return tuple(int(base[i]*(1-a) + color[i]*a) for i in range(3))

def _rrect(draw, xy, r, fill=None, outline=None, width=1):
    draw.rounded_rectangle(xy, radius=r, fill=fill, outline=outline, width=width)

def _vgradient(img: Image.Image, y0: int, y1: int,
               c0: tuple, c1: tuple, x0: int = 0, x1: int = None):
    """Vertical gradient strip painted pixel-row by pixel-row."""
    if x1 is None:
        x1 = img.width
    px = img.load()
    h = y1 - y0
    if h <= 0:
        return
    for y in range(y0, y1):
        t = (y - y0) / h
        r = int(c0[0] + (c1[0]-c0[0])*t)
        g = int(c0[1] + (c1[1]-c0[1])*t)
        b = int(c0[2] + (c1[2]-c0[2])*t)
        for x in range(x0, x1):
            px[x, y] = (r, g, b)

def _accent_line(draw, x0, y, x1, color, width=2):
    draw.line([(x0, y), (x1, y)], fill=color, width=width)

def _circle_avatar(img: Image.Image, av_bytes: bytes | None,
                   cx: int, cy: int, r: int, fallback_letter: str,
                   accent: tuple):
    draw = ImageDraw.Draw(img)
    # Glow ring
    for t in range(4, 0, -1):
        ring_color = _blend(CARD, accent, 0.08 * t)
        draw.ellipse((cx-r-t*2, cy-r-t*2, cx+r+t*2, cy+r+t*2), fill=ring_color)
    # Border ring
    draw.ellipse((cx-r-2, cy-r-2, cx+r+2, cy+r+2), fill=_blend(CARD, accent, 0.55))

    if av_bytes:
        try:
            av = Image.open(io.BytesIO(av_bytes)).convert("RGBA").resize(
                (r*2, r*2), Image.LANCZOS)
            mask = Image.new("L", (r*2, r*2), 0)
            ImageDraw.Draw(mask).ellipse((0, 0, r*2-1, r*2-1), fill=255)
            base = Image.new("RGB", (r*2, r*2), CARD)
            base.paste(av, mask=mask)
            img.paste(base, (cx-r, cy-r))
            return
        except Exception:
            pass
    # Fallback: letter
    draw.ellipse((cx-r, cy-r, cx+r, cy+r), fill=_blend(CARD2, accent, 0.25))
    draw.text((cx, cy), fallback_letter.upper()[:1],
              font=_f(r-4), fill=accent, anchor="mm")

def _stat_box(draw, x, y, w, h, value: str, label: str, accent: tuple,
              fv: ImageFont.FreeTypeFont, fl: ImageFont.FreeTypeFont):
    bg  = _blend(CARD2, accent, 0.07)
    brd = _blend(CARD2, accent, 0.35)
    # Box body
    _rrect(draw, [x, y, x+w, y+h], r=10, fill=bg, outline=brd, width=1)
    # Top accent bar
    _rrect(draw, [x+2, y+2, x+w-2, y+7], r=3, fill=_blend(bg, accent, 0.6))
    # Value
    draw.text((x + w//2, y + h//2 - 6), value,
              font=fv, fill=accent, anchor="mm")
    # Label
    draw.text((x + w//2, y + h - 13), label,
              font=fl, fill=MUTED, anchor="mm")

def _progress_bar(draw, x, y, w, h, pct: float, accent: tuple, r=5):
    track_color = _blend(CARD2, accent, 0.10)
    _rrect(draw, [x, y, x+w, y+h], r=r, fill=track_color,
           outline=_blend(CARD2, accent, 0.25), width=1)
    fw = max(r*2+2, int(w * min(max(pct, 0), 1)))
    _rrect(draw, [x, y, x+fw, y+h], r=r, fill=accent)
    # Shine highlight
    _rrect(draw, [x+2, y+2, x+fw-2, y+h//2], r=r-2,
           fill=_blend(accent, (255,255,255), 0.25))

# ── Main ───────────────────────────────────────────────────────────────────
def build_score_card(
    username: str,
    game_title: str,
    wins: int,
    losses: int,
    rank: int | None,
    current_streak: int = 0,
    highest_streak: int = 0,
    avatar_bytes: bytes | None = None,
) -> io.BytesIO:
    W, H = 880, 420
    PAD  = 24

    # ── Base gradient background ──────────────────────────────────────────
    img = Image.new("RGB", (W, H), BG_TOP)
    _vgradient(img, 0, H, BG_TOP, BG_BOT)

    draw = ImageDraw.Draw(img)

    # Outer card with subtle glow border
    _rrect(draw, [PAD, PAD, W-PAD, H-PAD], r=16,
           fill=CARD, outline=_blend(CARD, PRIMARY, 0.45), width=1)

    # Top decorative accent strip (thin gradient-like bar at top of card)
    for i, x in enumerate(range(PAD+1, W-PAD-1)):
        t = i / (W - PAD*2 - 2)
        c = _blend(PRIMARY, SECONDARY, t)
        draw.point((x, PAD+1), fill=c)
        draw.point((x, PAD+2), fill=_blend(c, CARD, 0.5))

    # ── Avatar ────────────────────────────────────────────────────────────
    AV_R = 36
    AV_CX = PAD + 28 + AV_R
    AV_CY = PAD + 28 + AV_R
    _circle_avatar(img, avatar_bytes, AV_CX, AV_CY, AV_R,
                   username[:1], PRIMARY)

    # ── Username + subtitle ───────────────────────────────────────────────
    TXT_X = AV_CX + AV_R + 16
    TXT_Y = AV_CY - 16
    draw.text((TXT_X, TXT_Y), username,
              font=_f(20), fill=FG, anchor="lm")
    draw.text((TXT_X, TXT_Y + 26), game_title,
              font=_f(13, bold=False), fill=MUTED, anchor="lm")

    # Rank badge (top-right corner of card)
    if rank:
        rank_str = f"# {rank}"
        rx = W - PAD - 20
        ry = PAD + 20
        rbg = _blend(CARD, PRIMARY, 0.15)
        rbrd = _blend(CARD, PRIMARY, 0.50)
        rw = 70; rh = 30
        _rrect(draw, [rx - rw, ry - rh//2, rx, ry + rh//2], r=8,
               fill=rbg, outline=rbrd, width=1)
        draw.text((rx - rw//2, ry), rank_str,
                  font=_f(13), fill=PRIMARY, anchor="mm")
        draw.text((rx - rw//2, ry + 18), "RANK",
                  font=_f(8, bold=False), fill=MUTED, anchor="mm")

    # Separator line
    SEP_Y = AV_CY + AV_R + 20
    draw.line([(PAD+20, SEP_Y), (W-PAD-20, SEP_Y)],
              fill=BORDER_DIM, width=1)

    # ── Top row: 3 stat boxes (Wins | Losses | Win Rate) ─────────────────
    total    = wins + losses
    win_rate = wins / total if total else 0.0

    ROW1_Y   = SEP_Y + 16
    ROW1_H   = 90
    USABLE   = W - PAD*2 - 32
    BOX_GAP  = 10
    BOX3_W   = (USABLE - BOX_GAP*2) // 3
    BOX_X0   = PAD + 16

    fv3  = _f(30)
    fl   = _f(9, bold=False)

    _stat_box(draw, BOX_X0,                    ROW1_Y, BOX3_W, ROW1_H,
              str(wins),             "WINS",    GREEN,  fv3, fl)
    _stat_box(draw, BOX_X0 + BOX3_W + BOX_GAP, ROW1_Y, BOX3_W, ROW1_H,
              str(losses),           "LOSSES",  RED,    fv3, fl)
    _stat_box(draw, BOX_X0 + (BOX3_W+BOX_GAP)*2, ROW1_Y, BOX3_W, ROW1_H,
              f"{round(win_rate*100)}%", "WIN RATE", SECONDARY, fv3, fl)

    # ── Bottom row: 2 stat boxes (Current Streak | Highest Streak) ───────
    ROW2_Y  = ROW1_Y + ROW1_H + BOX_GAP
    ROW2_H  = 78
    BOX2_W  = (USABLE - BOX_GAP) // 2

    fv2 = _f(28)
    _stat_box(draw, BOX_X0,             ROW2_Y, BOX2_W, ROW2_H,
              f"🔥 {current_streak}", "CURRENT STREAK", GOLD,   fv2, fl)
    _stat_box(draw, BOX_X0 + BOX2_W + BOX_GAP, ROW2_Y, BOX2_W, ROW2_H,
              f"⚡ {highest_streak}", "HIGHEST STREAK", PURPLE, fv2, fl)

    # ── Win-rate progress bar ─────────────────────────────────────────────
    BAR_Y  = ROW2_Y + ROW2_H + 14
    BAR_X  = BOX_X0
    BAR_W  = USABLE
    BAR_H  = 8

    draw.text((BAR_X, BAR_Y - 11), "Win Rate",
              font=_f(10, bold=False), fill=MUTED, anchor="lm")
    draw.text((BAR_X + BAR_W, BAR_Y - 11), f"{round(win_rate*100)}%",
              font=_f(10), fill=FG, anchor="rm")
    _progress_bar(draw, BAR_X, BAR_Y, BAR_W, BAR_H, win_rate, PRIMARY, r=4)

    # ── Watermark ─────────────────────────────────────────────────────────
    draw.text((W - PAD - 16, H - PAD - 6), "Garden Bot",
              font=_f(9, bold=False), fill=DIM, anchor="rm")

    buf = io.BytesIO()
    img.save(buf, format="PNG", optimize=True)
    buf.seek(0)
    return buf


# ── Global Leaderboard Image ───────────────────────────────────────────────
SILVER = (192, 192, 200)
BRONZE = (205, 127,  50)

_MEDAL_COLOR = {1: GOLD, 2: SILVER, 3: BRONZE}

def build_leaderboard_image(
    game_title: str,
    entries: list,          # list of dicts: name, wins, losses
    subtitle: str = "",
) -> io.BytesIO:
    """
    Render a premium top-100 leaderboard image.
    entries: [{"name": str, "wins": int, "losses": int}, ...]  (already sorted)
    """
    W       = 920
    PAD     = 20
    INNER_W = W - PAD * 2          # 880
    ROW_H   = 36
    HDR_H   = 100
    COL_HDR = 44
    FOOT_H  = 36
    n       = len(entries)
    H       = HDR_H + COL_HDR + ROW_H * n + FOOT_H + PAD * 2

    # ── Background ────────────────────────────────────────────────────────
    img  = Image.new("RGB", (W, H), BG_TOP)
    _vgradient(img, 0, H, BG_TOP, BG_BOT)
    draw = ImageDraw.Draw(img)

    # Top rainbow accent bar
    for x in range(W):
        t = x / W
        c = _blend(PRIMARY, SECONDARY, t)
        for dy in range(3):
            draw.point((x, dy), fill=c)

    # ── Header ────────────────────────────────────────────────────────────
    _rrect(draw, [PAD, 6, W - PAD, HDR_H - 4], r=12,
           fill=_blend(CARD, PRIMARY, 0.06),
           outline=_blend(CARD, PRIMARY, 0.30), width=1)

    draw.text((W // 2, 32), "🏆  " + game_title,
              font=_f(22), fill=FG, anchor="mm")
    sub = subtitle or f"Top {n} Players — Sorted by Wins"
    draw.text((W // 2, 62), sub,
              font=_f(12, bold=False), fill=MUTED, anchor="mm")
    draw.text((W // 2, 83), f"Total entries: {n}",
              font=_f(10, bold=False), fill=DIM, anchor="mm")

    # ── Column headers ────────────────────────────────────────────────────
    col_y = HDR_H + 2
    _rrect(draw, [PAD, col_y, W - PAD, col_y + COL_HDR - 2], r=8,
           fill=_blend(CARD, PRIMARY, 0.12),
           outline=_blend(CARD, PRIMARY, 0.22), width=1)

    cx_rank   = PAD + 30
    cx_name   = PAD + 100
    cx_wins   = PAD + 490
    cx_losses = PAD + 600
    cx_rate   = PAD + 730
    cx_bar    = PAD + 720

    fhdr = _f(10, bold=False)
    mid_col = col_y + COL_HDR // 2
    draw.text((cx_rank,   mid_col), "RANK",     font=fhdr, fill=MUTED, anchor="mm")
    draw.text((cx_name,   mid_col), "PLAYER",   font=fhdr, fill=MUTED, anchor="lm")
    draw.text((cx_wins,   mid_col), "WINS",     font=fhdr, fill=MUTED, anchor="mm")
    draw.text((cx_losses, mid_col), "LOSSES",   font=fhdr, fill=MUTED, anchor="mm")
    draw.text((cx_rate,   mid_col), "WIN RATE", font=fhdr, fill=MUTED, anchor="mm")

    # thin separator under col header
    sep_y = col_y + COL_HDR - 1
    draw.line([(PAD + 8, sep_y), (W - PAD - 8, sep_y)], fill=BORDER_DIM, width=1)

    # ── Row data ──────────────────────────────────────────────────────────
    f_rank  = _f(13)
    f_name  = _f(13)
    f_num   = _f(13)
    f_pct   = _f(11)

    for i, entry in enumerate(entries):
        rank  = i + 1
        name  = entry["name"][:28]        # truncate long names
        wins  = entry["wins"]
        losses = entry["losses"]
        total  = wins + losses
        wr     = wins / total if total else 0.0

        row_y  = HDR_H + COL_HDR + i * ROW_H
        row_y2 = row_y + ROW_H

        # Row background
        if rank == 1:
            row_bg  = _blend(BG_TOP, GOLD,   0.06)
            row_brd = _blend(BG_TOP, GOLD,   0.20)
        elif rank == 2:
            row_bg  = _blend(BG_TOP, SILVER, 0.05)
            row_brd = _blend(BG_TOP, SILVER, 0.15)
        elif rank == 3:
            row_bg  = _blend(BG_TOP, BRONZE, 0.07)
            row_brd = _blend(BG_TOP, BRONZE, 0.20)
        elif rank <= 10:
            row_bg  = _blend(BG_TOP, PRIMARY, 0.04) if i % 2 == 0 else CARD
            row_brd = None
        else:
            row_bg  = CARD if i % 2 == 0 else BG_BOT
            row_brd = None

        _rrect(draw, [PAD + 2, row_y + 1, W - PAD - 2, row_y2 - 1], r=5,
               fill=row_bg, outline=row_brd, width=1)

        mid_row = row_y + ROW_H // 2

        # Rank badge
        rank_color = _MEDAL_COLOR.get(rank, (MUTED if rank <= 10 else DIM))
        draw.text((cx_rank, mid_row), str(rank),
                  font=f_rank, fill=rank_color, anchor="mm")

        # Medal emoji for top 3
        if rank <= 3:
            medals = {1: "🥇", 2: "🥈", 3: "🥉"}
            draw.text((cx_rank + 16, mid_row), medals[rank],
                      font=_f(10, bold=False), fill=FG, anchor="lm")

        # Player name
        draw.text((cx_name, mid_row), name,
                  font=f_name, fill=FG if rank <= 10 else _blend(FG, BG_TOP, 0.25),
                  anchor="lm")

        # Wins
        draw.text((cx_wins, mid_row), str(wins),
                  font=f_num, fill=GREEN, anchor="mm")

        # Losses
        draw.text((cx_losses, mid_row), str(losses),
                  font=f_num, fill=RED, anchor="mm")

        # Win rate: mini bar + %
        bar_x   = cx_bar - 60
        bar_w   = 90
        bar_h   = 8
        bar_y   = mid_row - bar_h // 2

        track = _blend(BG_TOP, PRIMARY, 0.10)
        _rrect(draw, [bar_x, bar_y, bar_x + bar_w, bar_y + bar_h], r=4,
               fill=track)
        filled_w = max(4, int(bar_w * wr))
        fill_c = _MEDAL_COLOR.get(rank, PRIMARY)
        _rrect(draw, [bar_x, bar_y, bar_x + filled_w, bar_y + bar_h], r=4,
               fill=fill_c)

        draw.text((bar_x + bar_w + 6, mid_row),
                  f"{round(wr * 100)}%",
                  font=f_pct, fill=FG if rank <= 10 else MUTED, anchor="lm")

    # ── Footer ────────────────────────────────────────────────────────────
    foot_y = HDR_H + COL_HDR + n * ROW_H + 8
    draw.line([(PAD + 8, foot_y), (W - PAD - 8, foot_y)], fill=BORDER_DIM, width=1)
    draw.text((W // 2, foot_y + 16), "Garden Bot  •  Sorted by Wins",
              font=_f(10, bold=False), fill=DIM, anchor="mm")

    buf = io.BytesIO()
    img.save(buf, format="PNG", optimize=True)
    buf.seek(0)
    return buf


# ── !l  Fact-game stats table ─────────────────────────────────────────────

def build_fact_game_stats_image(rows: list, title: str = "Game Stats") -> "io.BytesIO":
    """
    Dark-themed stats table for the !l fact game.

    rows – list of dicts:
        name          str   display name
        game_correct  int   correct answers this game
        game_wrong    int   wrong answers this game
        total_correct int   all-time correct
        total_wrong   int   all-time wrong
    title – header text
    """
    W          = 760
    PAD        = 18
    HDR_H      = 74
    COL_HDR_H  = 40
    ROW_H      = 50
    FOOTER_H   = 32

    n = max(1, len(rows))
    H = HDR_H + COL_HDR_H + n * ROW_H + FOOTER_H

    img  = Image.new("RGB", (W, H), BG_TOP)
    draw = ImageDraw.Draw(img)
    _vgradient(img, 0, H, BG_TOP, BG_BOT)

    # ── Header card ─────────────────────────────────────────────────────────
    _rrect(draw, [PAD, 10, W - PAD, HDR_H - 8], r=10,
           fill=CARD, outline=BORDER, width=1)
    _accent_line(draw, PAD + 14, HDR_H - 8, PAD + 80, SECONDARY, width=3)

    draw.text((W // 2, 22), title,      font=_f(19),           fill=FG,   anchor="mt")
    draw.text((W // 2, 52), "Fact Game  \u2022  Garden Bot",
              font=_f(11, bold=False), fill=MUTED, anchor="mt")

    # Column positions
    cx_rank    = PAD + 22     # center
    cx_name_l  = PAD + 50     # left-anchor for name
    cx_game_c  = 342
    cx_game_w  = 448
    cx_total_c = 558
    cx_total_w = 668

    # ── Column header row ────────────────────────────────────────────────────
    col_y  = HDR_H
    col_y2 = col_y + COL_HDR_H
    _rrect(draw, [PAD, col_y, W - PAD, col_y2], r=6, fill=CARD2)

    fhdr    = _f(10, bold=False)
    mid_col = col_y + COL_HDR_H // 2
    draw.text((cx_rank,    mid_col), "#",       font=fhdr, fill=MUTED, anchor="mm")
    draw.text((cx_name_l,  mid_col), "PLAYER",  font=fhdr, fill=MUTED, anchor="lm")
    draw.text((cx_game_c,  mid_col), "GAME +",  font=fhdr, fill=GREEN, anchor="mm")
    draw.text((cx_game_w,  mid_col), "GAME -",  font=fhdr, fill=RED,   anchor="mm")
    draw.text((cx_total_c, mid_col), "ALL +",   font=fhdr, fill=GREEN, anchor="mm")
    draw.text((cx_total_w, mid_col), "ALL -",   font=fhdr, fill=RED,   anchor="mm")

    draw.line([(PAD + 8, col_y2 - 1), (W - PAD - 8, col_y2 - 1)],
              fill=BORDER_DIM, width=1)

    # ── Row data ─────────────────────────────────────────────────────────────
    RANK_COLORS = {1: GOLD, 2: SECONDARY, 3: PURPLE}
    ROW_BG_MAP  = {
        1: (_blend(BG_TOP, GOLD,      0.07), _blend(BG_TOP, GOLD,      0.28)),
        2: (_blend(BG_TOP, SECONDARY, 0.05), _blend(BG_TOP, SECONDARY, 0.20)),
        3: (_blend(BG_TOP, PURPLE,    0.06), _blend(BG_TOP, PURPLE,    0.22)),
    }

    f_name = _f(13)
    f_big  = _f(16)
    f_all  = _f(13)
    f_rank = _f(14)

    for i, row in enumerate(rows):
        rank = i + 1
        name = str(row.get("name", "?"))[:26]
        g_c  = int(row.get("game_correct",  0))
        g_w  = int(row.get("game_wrong",    0))
        t_c  = int(row.get("total_correct", 0))
        t_w  = int(row.get("total_wrong",   0))

        ry  = HDR_H + COL_HDR_H + i * ROW_H
        ry2 = ry + ROW_H

        if rank in ROW_BG_MAP:
            rb, ro = ROW_BG_MAP[rank]
        else:
            rb = CARD if i % 2 == 0 else BG_BOT
            ro = None

        _rrect(draw, [PAD + 2, ry + 2, W - PAD - 2, ry2 - 2], r=6,
               fill=rb, outline=ro, width=1)

        mid = ry + ROW_H // 2

        draw.text((cx_rank,    mid), str(rank), font=f_rank,
                  fill=RANK_COLORS.get(rank, MUTED), anchor="mm")
        draw.text((cx_name_l,  mid), name, font=f_name, fill=FG, anchor="lm")
        draw.text((cx_game_c,  mid), str(g_c), font=f_big, fill=GREEN, anchor="mm")
        draw.text((cx_game_w,  mid), str(g_w), font=f_big, fill=RED,   anchor="mm")
        draw.text((cx_total_c, mid), str(t_c), font=f_all,
                  fill=_blend(GREEN, FG, 0.40), anchor="mm")
        draw.text((cx_total_w, mid), str(t_w), font=f_all,
                  fill=_blend(RED,   FG, 0.40), anchor="mm")

    # ── Footer ────────────────────────────────────────────────────────────────
    foot_y = HDR_H + COL_HDR_H + n * ROW_H + 6
    draw.line([(PAD + 8, foot_y), (W - PAD - 8, foot_y)],
              fill=BORDER_DIM, width=1)
    draw.text((W // 2, foot_y + 10), "Garden Bot  \u2022  !l Fact Game",
              font=_f(10, bold=False), fill=DIM, anchor="mt")

    buf = io.BytesIO()
    img.save(buf, format="PNG", optimize=True)
    buf.seek(0)
    return buf
