"""Load the native camera bindings before GPIO mocks restore sys.modules.

Otherwise the first patch.dict can unload newly imported NumPy extensions
and trigger a second initialization during pytest collection on Windows.
"""

import cv2  # noqa: F401
