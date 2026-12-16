"""Experimental: show the user what was sent to the model, and how an answer came about.

Three things are kept apart on purpose. See spikes/07-inference-inspector.

- `lookup`: sizes and decisions of one tool call, never values.
- `spans`: the trace of a run. Only what its allowlist names is kept, or exported.
- `http` and `records`: the requests to the model provider. Their bodies are kept only when the user
  asked for it before the question, in memory, and are never part of a span.
"""
