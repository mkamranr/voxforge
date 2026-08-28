"""The dubbing pipeline's logic, with no engine or binary behind it.

Everything here is a pure function of its arguments: line wrapping, subtitle
compliance, and speech-rate adaptation. That is deliberate. These are the
decisions a viewer actually notices -- a line too long to read, a dubbed line
that runs past its shot -- and keeping them free of ffmpeg, models, and job
state means they can be tested exhaustively at their boundaries rather than
through a pipeline that takes minutes to run.

The stages that do have engines behind them live in
``voxforge_core.jobs.kinds.dub`` and call into here.
"""
