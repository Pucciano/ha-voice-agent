"""Put the repository's scripts/ directory on sys.path for the X1 tests.

pytest imports conftest.py before collecting the test modules in this
directory, so a test can `import x1_push` (etc.) without first importing a
helper purely for its path side effect.
"""

import pathlib
import sys

SCRIPTS = pathlib.Path(__file__).resolve().parents[2] / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))
