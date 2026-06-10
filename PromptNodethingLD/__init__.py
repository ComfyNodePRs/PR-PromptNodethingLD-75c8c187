"""
CinematicPromptLD — ComfyUI Node Package
LoRa-Daddy toolkit

Install: drop the CinematicPromptLD folder into ComfyUI/custom_nodes/
"""

from .cinematic_prompt_ld import NODE_CLASS_MAPPINGS, NODE_DISPLAY_NAME_MAPPINGS

WEB_DIRECTORY = "./js"

__all__ = ["NODE_CLASS_MAPPINGS", "NODE_DISPLAY_NAME_MAPPINGS", "WEB_DIRECTORY"]
