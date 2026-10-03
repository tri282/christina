import pytest

from src.mediation.wiring import reset_spend_ceiling
from src.providers.lookup import reset_pacing
from src.providers.registry import reset_limiters


@pytest.fixture(autouse=True)
def _fresh_process_state():
    """D174/D176: one limiter per scope and one spend ceiling per process; each test is a process."""
    reset_limiters()
    reset_spend_ceiling()
    reset_pacing()
    yield
    reset_limiters()
    reset_spend_ceiling()
    reset_pacing()
