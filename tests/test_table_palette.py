"""Saved appearance reaches actual PNG pixels without crossing club boundaries."""
import io
import re
import pytest
from PIL import Image, ImageColor

from app.db import connect
from app.service import Service
from app.table_images import publish_tables, public_table, render_pages
from app.table_palette import table_palette
from tests.test_clubs import hub as platform_hub, new_club
from tests.test_member_hub import hub, login


@pytest.mark.parametrize('accent', ['#197661', '#2864ce', '#a33868', '#ffffff', '#ffff00', '#000000', '#808080', '#777777'])
def test_saved_header_color_is_exact_and_text_is_legible(accent):
    palette = table_palette({'accent': accent})
    image = Image.open(io.BytesIO(next(render_pages(['姓名'], [['示例会员']], {'accent': accent}))))
    assert image.getpixel((21, 21)) == ImageColor.getrgb(accent)

    def luminance(value):
        rgb = [c / 255 for c in ImageColor.getrgb(value)]
        linear = [c / 12.92 if c <= .04045 else ((c + .055) / 1.055) ** 2.4 for c in rgb]
        return sum(c * w for c, w in zip(linear, (.2126, .7152, .0722)))
    a, b = sorted([luminance(accent), luminance(palette['header_text'])])
    assert (b + .05) / (a + .05) >= 4.5


@pytest.mark.parametrize('invalid', [None, {}, {'accent':'red'}, {'accent':'#12'}, {'accent':42}, []])
def test_invalid_theme_has_a_safe_default(invalid):
    assert table_palette(invalid)['header'] == '#197661'


def test_published_tables_read_each_club_and_keep_existing_images(platform_hub):
    contexts = [new_club(platform_hub, name=name)[2].state.platform.workspace_context()
                for name in ['蓝色俱乐部', '紫色俱乐部']]
    colors = ['#2864ce', '#a33868']
    source = '| 姓名 | 名额 |\n| --- | --- |\n| 示例会员 | 正式 |'
    previous = []
    for ctx, color in zip(contexts, colors):
        Service(ctx).update_config({'public_base_url':'https://example.test', 'theme':{'accent':color}})
        with connect(ctx.db_path, True) as db:
            result = publish_tables(source, ctx, db)
        token = re.search(r'/public/tables/[^.]+\.([^)]*)', result)[1]
        path = public_table(ctx, token)
        assert Image.open(path).getpixel((21, 21)) == ImageColor.getrgb(color)
        previous.append((path, path.read_bytes()))
    Service(contexts[0]).update_config({'theme':{'accent':'#ffcc00'}})
    with connect(contexts[0].db_path, True) as db:
        result = publish_tables(source, contexts[0], db)
    token = re.search(r'/public/tables/[^.]+\.([^)]*)', result)[1]
    assert Image.open(public_table(contexts[0], token)).getpixel((21, 21)) == (255, 204, 0)
    assert all(path.read_bytes() == blob for path, blob in previous)


def test_member_overview_exposes_only_the_club_accent(hub):
    app, platform, admin, ctx, client, bots, clock, groups = hub
    Service(ctx, clock).update_config({'theme':{'accent':'#2864ce','banner_url':'https://example.test/private-banner.png'}})
    login(hub)
    response = client.get('/member/overview')
    assert response.status_code == 200
    assert response.json()['appearance'] == {'accent':'#2864ce'}
