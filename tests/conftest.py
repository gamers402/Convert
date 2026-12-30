import sys
from pathlib import Path

import pytest

sys.path[:0] = [str(Path(__file__).parent), str(Path(__file__).parent.parent)]


@pytest.fixture(scope="session")
def samples(tmp_path_factory):
    from samples import make_all

    return make_all(tmp_path_factory.mktemp("samples"))
