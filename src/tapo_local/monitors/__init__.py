"""Long-running monitors. Each module has a pure state machine (unit-tested with fake
inputs) and an async ``run`` loop that feeds it real probes and acts on its events."""
