"""Translation: the offline path, and the optional chain that improves on it.

ADR-018 puts a local NMT engine at the bottom of this package and an
OpenAI-compatible endpoint above it. The ordering is the whole design: the
local path is complete on its own, so dubbing never needs configuration, and
the chain is something added to a working result rather than a dependency of
it.
"""
