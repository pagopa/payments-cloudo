import os

# Signing secrets are mandatory outside LOCAL_DEV; set them before core.config is imported.
os.environ.setdefault("APPROVAL_SECRET", "test-approval-secret")
os.environ.setdefault("SESSION_SECRET", "test-session-secret")
os.environ["CLOUDO_SECRET_KEY"] = "test-cloudo-key"


import pytest  # noqa: E402


@pytest.fixture(autouse=True)
def _reset_maintenance_cache():
    from core import maintenance

    maintenance.invalidate()
    yield
    maintenance.invalidate()
