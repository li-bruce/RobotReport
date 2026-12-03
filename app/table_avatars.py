"""Local, club-scoped avatar decoration for rendered person-name table cells.

Legacy message tables carry display names rather than IDs. Decorate only exact,
unambiguous member names, never guess an identity from a substring or guest label.
No avatar URL, filesystem path or user ID is added to outgoing message text.
"""
import re
from collections import Counter
from PIL import Image, ImageOps, ImageDraw
from .db import connect

PERSON_HEADERS = {'姓名','报名人','成员','成员（等级）','成员(等级)','甲方','乙方',
                  '对战及比分','对战与比分','搭档组合','对手个人','对手组合','参赛人员'}


class TableAvatars:
    """Resolve local portraits once per publication; missing/ambiguous data stays text."""
    size = 30

    def __init__(self, ctx, db):
        self.paths = {}
        self.cache = {}
        if not ctx.platform_root or ctx.id == 'workspace':
            return
        with connect(ctx.platform_root / 'registry.sqlite3') as registry:
            columns = {r['name'] for r in registry.execute('PRAGMA table_info(bots)')}
            if 'show_member_avatars' not in columns:
                return
            bot = registry.execute('SELECT show_member_avatars FROM bots WHERE id=?', (ctx.id,)).fetchone()
        if not bot or not bot[0]:
            return
        tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if not {'member_avatars','member_records'}.issubset(tables):
            return
        rows = list(db.execute('''SELECT p.name,m.status,a.filename FROM member_records m
            LEFT JOIN profiles p ON p.chat_id=m.chat_id AND p.user_id=m.user_id
            LEFT JOIN member_avatars a ON a.scope_id=m.chat_id AND a.user_id=m.user_id
            WHERE m.chat_id=?''', (ctx.scope_id,)))
        counts = Counter(r['name'] for r in rows)
        # A guest may share a member's name in old schedules that lack identity
        # metadata. Such names stay undecorated across the legacy text renderer.
        guests = set()
        if 'registrations' in tables:
            guests.update(r[0] for r in db.execute('SELECT name FROM registrations WHERE chat_id=? AND guest_index>0', (ctx.scope_id,)))
            guests.update(r[0] for r in db.execute('SELECT guest_name FROM registrations WHERE chat_id=? AND guest_index>0', (ctx.scope_id,)))
        if 'tour_participants' in tables:
            guests.update(r[0] for r in db.execute('SELECT name FROM tour_participants WHERE guest_index>0 OR is_proxy=1'))
        folder = (ctx.root / 'avatars').resolve()
        for row in rows:
            name, filename = row['name'], row['filename']
            if not name or counts[name] != 1 or name in guests or row['status'] != 'approved':
                continue
            if not filename or not re.fullmatch(r'[a-f0-9]{64}\.png', filename):
                continue
            path = (folder / filename).resolve()
            if path.is_relative_to(folder) and path.is_file():
                self.paths[name] = path

    def portrait(self, name):
        """Return a cached circular RGBA thumbnail or None; decoding cannot break replies."""
        if name not in self.paths:
            return None
        if name not in self.cache:
            try:
                with Image.open(self.paths[name]) as source:
                    if source.width * source.height > 16_000_000:
                        raise ValueError('avatar exceeds decoded size limit')
                    picture = ImageOps.fit(source.convert('RGB'), (self.size, self.size)).convert('RGBA')
                mask = Image.new('L', (self.size, self.size))
                ImageDraw.Draw(mask).ellipse((0,0,self.size-1,self.size-1), fill=255)
                picture.putalpha(mask)
                self.cache[name] = picture
            except (OSError, ValueError, Image.DecompressionBombError):
                self.cache[name] = None
        return self.cache[name]

    def runs(self, header, value):
        """Yield text and optional portrait at exact person-token starts, preserving all text."""
        text = str(value)
        if header not in PERSON_HEADERS or not self.paths:
            return [(text, None)]
        # Separate player names without changing scores, level suffixes or delimiters.
        parts = re.split(r'(\s+VS\s+|[、，,]| / )', text, flags=re.I)
        result = []
        for part in parts:
            if any(label in part for label in ('代报名','访客','未注册')) or re.search(r'\+\d',part):
                result.append((part,None));continue
            match = re.fullmatch(r'(\s*)(.*?)([（(][^）)]*[）)])?(\s*)', part)
            name = match[2] if match else part
            portrait = self.portrait(name)
            if portrait and match:
                if match[1]:result.append((match[1],None))
                result.append((part[len(match[1]):],portrait))
            else:result.append((part,None))
        return result
