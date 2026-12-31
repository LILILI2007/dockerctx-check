"""Offline Docker build-context preflight checks.

Predicts whether ``COPY`` / ``ADD`` sources in a Dockerfile will actually be
present in the build context that the builder sees, without running Docker.
"""

__version__ = "0.1.0"

__all__ = ["__version__"]
