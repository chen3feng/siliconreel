"""Support code for the MiniMax-H3 ComfyUI backend.

The adapter spawns :mod:`siliconreel.comfy.runner` as its backend process, the
same way the macOS adapters spawn vpipe or MLX. The runner speaks ComfyUI's
HTTP and WebSocket API, so nothing else in SiliconReel needs to know that this
backend is a server rather than a command-line tool.
"""
