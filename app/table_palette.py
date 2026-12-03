"""Derive a legible table palette from the owning club's saved accent.

PNG tables use a light surface independent of a reader's device theme. Header
colors retain the saved RGB value; foreground selection preserves contrast.
"""
import re

DEFAULT_ACCENT = '#197661'


def table_palette(theme=None):
    """Return Pillow-compatible hex colors; invalid or absent accents use default."""
    accent = theme.get('accent') if isinstance(theme, dict) else None
    if not isinstance(accent, str) or not re.fullmatch(r'#[0-9a-fA-F]{6}', accent):
        accent = DEFAULT_ACCENT
    rgb = tuple(int(accent[i:i + 2], 16) for i in (1, 3, 5))

    def luminance(color):
        channels = [v / 255 for v in color]
        linear = [v / 12.92 if v <= .04045 else ((v + .055) / 1.055) ** 2.4 for v in channels]
        return sum(v * weight for v, weight in zip(linear, (.2126, .7152, .0722)))

    def tint(amount):
        return '#' + ''.join(f'{round(255 + (v - 255) * amount):02x}' for v in rgb)

    dark = (0, 0, 0)
    level = luminance(rgb)
    white_ratio = 1.05 / (level + .05)
    dark_ratio = (level + .05) / (luminance(dark) + .05)
    return {'header': accent, 'header_text': '#ffffff' if white_ratio >= dark_ratio else '#000000',
            'canvas': tint(.035), 'row': '#ffffff', 'alternate': tint(.075),
            'line': tint(.23), 'text': '#252d34'}
