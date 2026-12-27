import pytest

from app.snapshots import RunError
from app.work import enforce, matches


def test_restrict_both_agent_and_subtask_paths():
    assert matches("web/app.ts", "web/**/*.ts")
    assert matches("web/src/app.ts", "web/**/*.ts")
    assert not matches("web/src/app.ts", "web/*.ts")
    assert not matches("web2/app.ts", "web/**")
    with pytest.raises(RunError):
        enforce(
            {"paths": ["web/**"]}, {"task_paths": ["web/src/**"]}, {"web/a": ""}, {}
        )
    with pytest.raises(RunError):
        enforce({"readonly": True}, {}, {}, {"readme": ""})
