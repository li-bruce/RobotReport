"""Render business tables for clients whose Markdown subset has no table support."""
from datetime import timedelta
from pathlib import Path
import hashlib
import html
import io
import json
import re
import secrets
from PIL import Image, ImageDraw, ImageFont
from .db import stamp, now, connect
from .table_palette import table_palette

FONT = Path(__file__).parent / 'assets' / 'fonts' / 'NotoSansCJKsc-Regular.otf'


def cells(line):
    return [html.unescape(re.sub(r'\\(.)', r'\1', cell.strip())) for cell in re.split(r'(?<!\\)\|', line.strip().strip('|'))]


def table_blocks(text):
    lines = text.splitlines()
    i, title = 0, '羽协活动'
    while i < len(lines):
        if lines[i].startswith('#'):
            title = lines[i].lstrip('# ').strip()
        if (lines[i].lstrip().startswith('|') and i + 1 < len(lines)
                and re.fullmatch(r'\s*\|?(?:\s*:?-{3,}:?\s*\|)+\s*', lines[i + 1])):
            start = i
            headers = cells(lines[i])
            i += 2
            rows = []
            while i < len(lines) and lines[i].lstrip().startswith('|'):
                row = cells(lines[i])
                rows.append((row + [''] * len(headers))[:len(headers)])
                i += 1
            yield start, i, title, headers, rows
        else:
            i += 1


def render_pages(headers, rows, theme=None, avatars=None):
    """Yield complete table PNGs using an optional owning-club theme dictionary."""
    if not 1 <= len(headers) <= 10 or len(rows) > 2000:
        raise ValueError('表格行列过多，请缩小查询范围')
    font = ImageFont.truetype(str(FONT), 24)
    palette = table_palette(theme)
    def avatar_runs(value, column):
        return avatars.runs(headers[column], value) if avatars else [(str(value), None)]

    def measured(value, column):
        return font.getlength(str(value)) + sum(38 for _, picture in avatar_runs(value,column) if picture is not None)

    widths = [min(340, max(100, int(max(measured(r[i], i) for r in [headers, *rows]) + 32))) for i in range(len(headers))]
    if sum(widths) > 1460:
        factor = 1460 / sum(widths)
        widths = [max(72, int(w * factor)) for w in widths]
    width = sum(widths) + 40

    def wrap(value, max_width):
        result, current = [], ''
        for char in str(value):
            if char == '\n' or (current and font.getlength(current + char) > max_width):
                result.append(current)
                current = '' if char == '\n' else char
            else:
                current += char
        return result + [current]

    def rich_lines(value, column, header=False):
        runs = [(str(value),None)] if header else avatar_runs(value,column)
        if not any(picture is not None for _,picture in runs):
            return [[(line,None)] for line in wrap(value,widths[column]-24)]
        lines, current, used = [], [], 0
        for text, picture in runs:
            atoms = ([(None,picture)] if picture is not None else []) + [(char,None) for char in text]
            for char, portrait in atoms:
                size = 38 if portrait is not None else font.getlength(char)
                if char == '\n' or (current and used + size > widths[column]-24):
                    lines.append(current);current=[];used=0
                if char != '\n':current.append((char,portrait));used+=size
        return lines + [current]

    prepared = [[rich_lines(v, i, rno==0) for i, v in enumerate(row)] for rno,row in enumerate([headers, *rows])]
    heights = [max(len(v) for v in row) * 34 + 24 for row in prepared]
    page_rows, used = [], 0
    pages = []
    for index in range(1, len(prepared)):
        if page_rows and (used + heights[index] > 1800 or len(page_rows) >= 20):
            pages.append(page_rows)
            page_rows, used = [], 0
        page_rows.append(index)
        used += heights[index]
    pages.append(page_rows)
    for indices in pages:
        top = 20
        height = top + heights[0] + sum(heights[x] for x in indices) + 20
        if height * width > 6_000_000:
            raise ValueError('表格单元内容过长')
        picture = Image.new('RGB', (width, height), palette['canvas'])
        draw = ImageDraw.Draw(picture)
        y = top
        for rno, idx in enumerate([0, *indices]):
            h = heights[idx]
            draw.rectangle((20, y, width - 20, y + h), fill=palette['header'] if idx == 0 else (palette['row'] if rno % 2 else palette['alternate']))
            x = 20
            for col, lines in enumerate(prepared[idx]):
                for ln, atoms in enumerate(lines):
                    cursor = x + 12
                    for value, portrait in atoms:
                        if portrait is not None:
                            picture.paste(portrait,(int(cursor),y+11+ln*34),portrait);cursor+=38
                        else:
                            draw.text((cursor, y + 8 + ln * 34), value, font=font, fill=palette['header_text'] if idx == 0 else palette['text'])
                            cursor+=font.getlength(value)
                draw.line((x, y, x, y + h), fill=palette['line'], width=1)
                x += widths[col]
            draw.line((20, y + h, width - 20, y + h), fill=palette['line'], width=1)
            y += h
        output = io.BytesIO()
        picture.save(output, format='PNG', optimize=True)
        yield output.getvalue()


def ensure_schema(db):
    db.execute('CREATE TABLE IF NOT EXISTS generated_tables(token_hash TEXT PRIMARY KEY,expires_at TEXT NOT NULL,created_at TEXT NOT NULL)')


def publish_tables(text, ctx, db, clock=now):
    from .storage import save_asset, StorageFull, StorageUnavailable
    blocks = list(table_blocks(text))
    if not blocks:
        return text
    config = db.execute("SELECT value FROM config WHERE key='public_base_url'").fetchone()
    base = json.loads(config[0]) if config else ''
    if not base:
        # Local simulation has no public image origin; retain full semantic table.
        return text
    ensure_schema(db)
    # The supplied connection belongs to this bot's business workspace; do not
    # cache a global palette, as different clubs can render concurrently.
    saved_theme = db.execute("SELECT value FROM config WHERE key='theme'").fetchone()
    theme = json.loads(saved_theme[0]) if saved_theme else {}
    from .table_avatars import TableAvatars
    avatars = TableAvatars(ctx, db)
    folder = ctx.root / 'tables'
    folder.mkdir(exist_ok=True)
    lines = text.splitlines()
    generated = []
    for start, end, title, headers, rows in reversed(blocks):
        links = []
        for page in render_pages(headers, rows, theme, avatars):
            token = secrets.token_urlsafe(32)
            digest = hashlib.sha256(token.encode()).hexdigest()
            path = folder / (digest + '.png')
            try:
                save_asset(ctx, path, page)
            except (StorageFull, StorageUnavailable):
                # Text remains a complete, readable fallback when images no
                # longer fit. Remove only files created by this invocation.
                for old_path, old_digest in generated:
                    old_path.unlink(missing_ok=True)
                    db.execute('DELETE FROM generated_tables WHERE token_hash=?', (old_digest,))
                return text
            generated.append((path, digest))
            db.execute('INSERT INTO generated_tables VALUES(?,?,?)', (digest, stamp(clock() + timedelta(hours=24)), stamp(clock())))
            links.append(f'![{title.replace("[", "").replace("]", "")}表格]({base}/public/tables/{ctx.id}.{token})')
        lines[start:end] = ['\n\n'.join(links)]
    return '\n'.join(lines)


def public_table(ctx, token, clock=now):
    if not re.fullmatch(r'[A-Za-z0-9_-]{40,60}', token):
        raise PermissionError('表格链接无效')
    digest = hashlib.sha256(token.encode()).hexdigest()
    with connect(ctx.db_path) as db:
        ensure_schema(db)
        row = db.execute('SELECT 1 FROM generated_tables WHERE token_hash=? AND expires_at>?', (digest, stamp(clock()))).fetchone()
    path = ctx.root / 'tables' / (digest + '.png')
    if not row or not path.is_file():
        raise PermissionError('表格链接已失效，请重新查询')
    return path


def cleanup(ctx, clock=now):
    with connect(ctx.db_path, True) as db:
        ensure_schema(db)
        old = list(db.execute('SELECT token_hash FROM generated_tables WHERE expires_at<=?', (stamp(clock()),)))
        for row in old:
            (ctx.root / 'tables' / (row[0] + '.png')).unlink(missing_ok=True)
        db.execute('DELETE FROM generated_tables WHERE expires_at<=?', (stamp(clock()),))
