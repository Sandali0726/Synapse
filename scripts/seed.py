"""Rebuild data/synapse.rl from seed/: python scripts/seed.py [--fresh]"""

from __future__ import annotations

import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from synapse import queries as Q  # noqa: E402
from synapse.db import DEFAULT_STORE, Graph  # noqa: E402
from synapse.seed import load_course  # noqa: E402

if __name__ == "__main__":
    store = Path(DEFAULT_STORE)
    if "--fresh" in sys.argv and store.exists():
        shutil.rmtree(store) if store.is_dir() else store.unlink()
    with Graph(store) as g:
        print("loaded", load_course(g))
        print("store", store, Q.stats(g))
