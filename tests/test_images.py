from io import BytesIO

import pytest
from PIL import Image

from pressurebot.images import ImageProcessingError, prepare_jpeg


def test_prepare_jpeg_resizes_and_converts_to_rgb() -> None:
    source = BytesIO()
    Image.new("RGBA", (2000, 1000), (255, 255, 255, 128)).save(source, format="PNG")

    result = prepare_jpeg(source.getvalue(), max_dimension=512)

    with Image.open(BytesIO(result)) as image:
        assert image.format == "JPEG"
        assert image.mode == "RGB"
        assert max(image.size) <= 512


def test_prepare_jpeg_rejects_invalid_image() -> None:
    with pytest.raises(ImageProcessingError):
        prepare_jpeg(b"not an image")
