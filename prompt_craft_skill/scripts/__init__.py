"""prompt-craft v11.0 scripts package.

Exports package-safe entrypoints for linting, compiling, single-draft delivery,
batch delivery (ComfyUI-BatchPromptResParser), and cross-draft diversity checks.
Submodules are intentionally imported lazily so optional imaging dependencies
(Pillow / NumPy) are only required when explicitly requested.
"""

__all__ = [
    "batch_deliver",
    "compile_prompt",
    "deliver_prompt",
    "diversity",
    "lint",
]
