"""Slide writer used by the skill.

`pure.Deck` is the only implementation: it writes OOXML with the standard
library, so generation never depends on python-pptx being installed in the
evaluation image.
"""

from .pure import Deck, image_size  # noqa: F401

__all__ = ["Deck", "image_size"]
