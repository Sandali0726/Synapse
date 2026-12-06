import os

import pytest

os.environ["SYNAPSE_OFFLINE"] = "1"  # tests never call the Claude API

from synapse.db import Graph  # noqa: E402
from synapse.seed import load_course  # noqa: E402


@pytest.fixture()
def g():
    graph = Graph(":memory:")
    yield graph
    graph.close()


@pytest.fixture()
def seeded(g):
    load_course(g)
    return g
