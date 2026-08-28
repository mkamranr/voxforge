"""Containers, streams, and the ffmpeg tools that read them.

Split deliberately from ``voxforge_core.dubbing``: that package is pure
arithmetic over text and durations, while this one is where an external binary
gets invoked. Keeping the boundary means the rules a viewer notices stay
testable without ffmpeg installed, and the subprocess handling stays in one
place with one error vocabulary.

ADR-020 covers where the binary comes from.
"""
