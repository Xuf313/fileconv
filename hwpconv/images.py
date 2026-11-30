import io

from PIL import Image as PILImage

WEB_FORMATS = {"PNG", "JPEG", "GIF"}


def normalize_image(data):
    try:
        with PILImage.open(io.BytesIO(data)) as picture:
            if picture.format in WEB_FORMATS:
                return data
            converted = picture.convert("RGBA" if "A" in picture.getbands() else "RGB")
            output = io.BytesIO()
            converted.save(output, format="PNG")
            return output.getvalue()
    except Exception:
        return None
