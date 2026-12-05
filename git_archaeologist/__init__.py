"""Git-Archaeologist: read a repository's history like a story.

Zero third-party dependencies; it only needs Python 3.8+ and the ``git`` binary.
"""

__version__ = "0.1.0"

from .analysis import Analysis, analyze  # noqa: E402,F401
from .parser import Commit, FileChange, GitError, load_commits  # noqa: E402,F401

__all__ = [
    "Analysis",
    "Commit",
    "FileChange",
    "GitError",
    "analyze",
    "load_commits",
    "__version__",
]
