from datetime import UTC, datetime

import pytest

from app.costs import quote


@pytest.mark.parametrize("hour,multiple", [(0, 1), (1, 2), (4, 1), (6, 2), (10, 1)])
def test_estimates(hour, multiple):
    stamp = datetime(2026, 12, 28, hour, tzinfo=UTC)
    data = {
        "model": "deepseek-flash",
        "vendor": "deepseek",
        "inputTokens": 1100000,
        "cachedInputTokens": 100000,
        "outputTokens": 100000,
        "actual": 1.1,
    }
    assert quote(data, stamp)["cost"] == pytest.approx(1.402 * multiple)
    assert quote({**data, "cost": 4}, stamp)["cost"] == 4
    assert quote({**data, "vendor": "other"}, stamp)["cost"] is None
