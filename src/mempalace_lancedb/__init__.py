# Copyright (c) 2026 Six After, Inc
#
# This source code is licensed under the Apache 2.0 License found in the
# LICENSE file in the root directory of this source tree.

"""A LanceDB storage backend for MemPalace.

MemPalace discovers :class:`LanceBackend` through the ``mempalace.backends``
entry point under the name ``lance``.
"""

from importlib.metadata import PackageNotFoundError, version

from .backend import LanceBackend, LanceCollection

try:
    __version__ = version("mempalace-lancedb")
except PackageNotFoundError:
    __version__ = "0.0.0"

__all__ = ["LanceBackend", "LanceCollection", "__version__"]
