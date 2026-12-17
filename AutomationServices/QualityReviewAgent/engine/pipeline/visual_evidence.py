"""Compose labelled, source-preserving figure evidence for one-image model requests."""

import base64
from dataclasses import dataclass
from io import BytesIO

import fitz
from PIL import Image


MAX_IMAGE_BYTES = 3 * 1024 * 1024
MAX_IMAGE_PIXELS = 16000000


@dataclass(frozen=True)
class VisualEvidence:
    image: bytes
    width: int
    height: int
    labels: tuple[str, ...]


def compose_visual_evidence(pictures, reference_pages=()):
    panels = []
    canvas_width = 1600
    canvas_height = 0

    def append_panel(label, image, width, height):
        nonlocal canvas_height
        scale = min(1, (canvas_width - 32) / width)
        displayed_width, displayed_height = width * scale, height * scale
        canvas_height += int(displayed_height) + 48
        if canvas_width * canvas_height > MAX_IMAGE_PIXELS:
            raise ValueError("Visual evidence exceeds the readable image capacity.")
        panels.append((label, image, displayed_width, displayed_height))

    for label, encoded in pictures:
        image = base64.b64decode(encoded, validate=True)
        with Image.open(BytesIO(image)) as picture:
            width, height = picture.size
            if width * height > MAX_IMAGE_PIXELS:
                raise ValueError("The inline image cannot be rendered safely.")
        append_panel(label, image, width, height)
    for label, pdf_bytes, page_index in reference_pages:
        with fitz.open(stream=pdf_bytes, filetype="pdf") as document:
            page = document[page_index]
            scale = min(1.5, (canvas_width - 32) / page.rect.width)
            if page.rect.width * page.rect.height * scale * scale > MAX_IMAGE_PIXELS:
                raise ValueError("The reference page exceeds the readable image capacity.")
            pixels = page.get_pixmap(matrix=fitz.Matrix(scale, scale), alpha=False)
            append_panel(label, pixels.tobytes("png"), pixels.width, pixels.height)
    if not panels:
        raise ValueError("No visual evidence was provided.")
    with fitz.open() as document:
        page = document.new_page(width=canvas_width, height=canvas_height)
        top = 0
        for label, image, width, height in panels:
            page.insert_text((16, top + 20), label, fontsize=14)
            page.insert_image(fitz.Rect(16, top + 32, 16 + width, top + 32 + height), stream=image)
            top += int(height) + 48
        pixels = page.get_pixmap(alpha=False)
        image = pixels.tobytes("png")
    if len(image) > MAX_IMAGE_BYTES:
        raise ValueError("Visual evidence exceeds the model's 3 MB image limit.")
    return VisualEvidence(image, pixels.width, pixels.height, tuple(panel[0] for panel in panels))