"""The job kinds VoxForge knows how to run.

Each module exposes a ``definition(...)`` factory taking the service it needs,
so a caller wires the dependency and nothing here reaches for a global. That is
what lets the worker and a test build the same job against different services.
"""
