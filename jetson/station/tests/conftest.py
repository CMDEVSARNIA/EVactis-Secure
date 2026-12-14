import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
ENGINE = os.path.join(os.path.dirname(ROOT), "engine")
for p in (ROOT, ENGINE, os.path.join(ENGINE, "tests", "integration")):
    if p not in sys.path:
        sys.path.insert(0, p)
