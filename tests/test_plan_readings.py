import json
import os
import tempfile

from opentab.persistence.plan_readings import latest_claude_reading


def _write(path, records, tail=""):
    with open(path, "w") as fh:
        for record in records:
            fh.write(json.dumps(record) + "\n")
        fh.write(tail)


def test_newest_reading_across_endpoint_and_tap_wins():
    with tempfile.TemporaryDirectory() as root:
        _write(
            os.path.join(root, "claude-api.jsonl"),
            [
                {"ts": 100.0, "tier": "claude_pro", "limits": {"5h": [10.0, 500.0]}},
                {
                    "ts": 200.0,
                    "tier": "claude_pro",
                    "limits": {"5h": [22.0, 900.0], "7d": [43.0, 5000.0]},
                },
            ],
            tail='{"ts": 300, "limi',  # a half-written last line is skipped
        )
        _write(
            os.path.join(root, "claude-tap.jsonl"),
            [{"ts": 150.0, "tier": "claude_max_5x", "limits": {"5h": [90.0, 600.0]}}],
        )
        entry = latest_claude_reading(root)
        assert entry["vendor"] == "Claude" and entry["tier"] == "claude_pro"
        assert entry["observed_at"] == 200.0
        assert entry["limits"] == [
            {"limit": "5h", "used_pct": 22.0, "resets_at": 900.0},
            {"limit": "7d", "used_pct": 43.0, "resets_at": 5000.0},
        ]


def test_no_files_or_unusable_readings_mean_no_claude_plan():
    with tempfile.TemporaryDirectory() as root:
        assert latest_claude_reading(root) is None
        _write(os.path.join(root, "claude-api.jsonl"), [{"ts": 1.0, "limits": {"5h": ["x"]}}])
        assert latest_claude_reading(root) is None
