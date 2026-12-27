import warnings
from io import BytesIO

from PIL import Image, ImageOps, UnidentifiedImageError


class ImageProcessingError(ValueError):
    pass


def prepare_jpeg(source: bytes, max_dimension: int = 1280) -> bytes:
    """Normalize orientation, resize and convert an image to a privacy-friendly JPEG."""

    if not source:
        raise ImageProcessingError("Пустой файл изображения")

    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(BytesIO(source)) as opened:
                opened.load()
                image = ImageOps.exif_transpose(opened)
                if image.mode in {"RGBA", "LA"} or (
                    image.mode == "P" and "transparency" in image.info
                ):
                    rgba = image.convert("RGBA")
                    rgb = Image.new("RGB", rgba.size, "white")
                    rgb.paste(rgba, mask=rgba.getchannel("A"))
                    image = rgb
                elif image.mode != "RGB":
                    image = image.convert("RGB")

                image.thumbnail((max_dimension, max_dimension), Image.Resampling.LANCZOS)
                output = BytesIO()
                image.save(output, format="JPEG", quality=88, optimize=True)
                return output.getvalue()
    except Image.DecompressionBombError as exc:
        raise ImageProcessingError("Изображение слишком большое") from exc
    except (UnidentifiedImageError, OSError, ValueError) as exc:
        raise ImageProcessingError("Не удалось прочитать изображение") from exc
    except Image.DecompressionBombWarning as exc:
        raise ImageProcessingError("Изображение слишком большое") from exc
