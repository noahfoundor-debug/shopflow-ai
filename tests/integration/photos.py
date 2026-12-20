"""Synthetic RGB illustrations. No external assets."""
from hashlib import sha256
from io import BytesIO
from PIL import Image, ImageDraw


def photos():
    for role in ("sign", "dish", "store"):
        image = Image.new("RGB", (1080, 1440), "#ffedcc")
        draw = ImageDraw.Draw(image)
        if role == "sign":
            draw.rectangle((50, 450, 1030, 990), "#a62819", "gold", 20)
            draw.text((540, 720), "HOT POT", "white", anchor="mm", font_size=180)
        elif role == "dish":
            draw.ellipse((60, 240, 1020, 1200), "#b83212", "#343434", 55)
            for x, y in [(350, 470), (640, 530), (410, 800), (690, 840)]:
                draw.ellipse((x-90, y-70, x+90, y+70), "#68ac43")
                draw.rectangle((x-60, y, x+60, y+100), "ivory")
        else:
            draw.rectangle((100, 420, 980, 1250), "#784d35")
            draw.rectangle((390, 690, 690, 1250), "#88cada")
            for x in range(40, 1040, 100):
                draw.rectangle((x, 350, x+99, 600), "red" if x % 200 == 40 else "white")
        buf = BytesIO()
        image.save(buf, "PNG")
        raw = buf.getvalue()
        with Image.open(BytesIO(raw)) as decoded:
            assert decoded.format == "PNG" and decoded.mode == "RGB"
            assert decoded.size == (1080, 1440) and decoded.tobytes() == image.tobytes()
            assert len(decoded.getcolors(10000)) >= 3
        print(role, len(raw), sha256(raw).hexdigest())
        yield role, raw
