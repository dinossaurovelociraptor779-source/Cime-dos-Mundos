"""Local media handling for image recognition. Recognition need not save uploads."""
from pathlib import Path
from uuid import uuid4


def prepare_recognition_media(body: bytes, extension: str, media_dir, persist: bool):
    """Keep compatibility with the explicit upload route; identification is transient."""
    if not persist:
        return None
    name = uuid4().hex + extension
    with (Path(media_dir) / name).open("wb") as output:
        output.write(body)
    return name
