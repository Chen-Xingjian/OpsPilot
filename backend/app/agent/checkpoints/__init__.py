"""Application checkpoints commit in the same fenced transaction as run events.

The store reconstructs one versioned LangGraph transition from this boundary.
It does not use an unfenced stock saver or persist private reasoning traces.
"""
