import os

# the hunt judges racks in a worker process in the app; tests run it in-process (fast, no child processes) except
# tests/test_offline.py, which switches the worker on to check it gives the identical result
os.environ.setdefault("DXHQ_OFFLOAD", "0")
os.environ.setdefault("DXHQ_PRIORITY", "0")   # don't raise the test runner's process priority
