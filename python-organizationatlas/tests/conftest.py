import pytest
from providerkit.kit import memory


@pytest.fixture(autouse=True)
def clear_process_memory():
    memory.clear()
    yield
    memory.clear()
