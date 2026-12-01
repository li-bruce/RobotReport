"""A shareable enrollment QR contains the same public URL as the text link."""
from functools import lru_cache
import io
import qrcode


@lru_cache(maxsize=32)
def render_qr(url):
    qr=qrcode.QRCode(error_correction=qrcode.constants.ERROR_CORRECT_M,box_size=10,border=4)
    qr.add_data(url);qr.make(fit=True)
    picture=qr.make_image(fill_color='black',back_color='white')
    output=io.BytesIO();picture.save(output,format='PNG')
    return output.getvalue()
