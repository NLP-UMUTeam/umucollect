import subprocess

import pytest

from umucollect.config.schema import UMUCollectProjectConfig
from umucollect.scheduler import cron


def config(base="/data/p/bbk", **extra):
    return UMUCollectProjectConfig.model_validate(
        {
            "project": {"id": "bbk"},
            "paths": {"base": base},
            "credentials": [
                {"id": "apify_main", "provider": "apify"},
                {"id": "yt_main", "provider": "youtube"},
            ],
            "accounts": [{"id": "bbk", "platforms": {"x": "bbk", "youtube": "@bbk"}}],
            **extra,
        }
    )


SCHEDULED = {
    "schedules": {"twice_daily": "0 8,20 * * *", "noon": "0 12 * * *", "unused": "0 3 * * *"},
    "schedule": "twice_daily",
    "account_defaults": {"schedule_by_platform": {"youtube": "noon"}},
}


def test_sources_get_their_schedule():
    sources = {source.id: source.schedule for source in config(**SCHEDULED).sources}

    assert sources == {
        "bbk_x_profile": "twice_daily",
        "bbk_x_posts": "twice_daily",
        "bbk_x_comments": "twice_daily",
        "bbk_youtube_channel": "noon",
    }
    assert [s.id for s in config(**SCHEDULED).sources_of_schedule("noon")] == [
        "bbk_youtube_channel"
    ]
    assert len(config(**SCHEDULED).sources_of_schedule(None)) == 4


def test_one_cron_line_per_used_schedule(tmp_path):
    yaml_file = tmp_path / "bbk.yaml"
    block = cron.project_block(config(**SCHEDULED), yaml_file)

    assert block[0].startswith("# >>> umucollect bbk (from ")
    assert block[-1] == "# <<< umucollect bbk"
    script = cron.DAILY_SCRIPT
    assert block[1:-1] == [
        (
            f"0 8,20 * * * {script} {yaml_file} --schedule twice_daily "
            ">> /data/p/bbk/logs/cron.log 2>&1"
        ),
        f"0 12 * * * {script} {yaml_file} --schedule noon >> /data/p/bbk/logs/cron.log 2>&1",
    ]  # `unused` has no sources: no line
    assert cron.project_block(config(), yaml_file) == []  # no schedules: no cron


CRONTAB = """# m h  dom mon dow   command
0 6 * * * /other/job.sh
# >>> umucollect bbk (from /old.yaml; edit the YAML, not these lines)
0 */3 * * * old line
# <<< umucollect bbk
# >>> umucollect los40 (from /los40.yaml; edit the YAML, not these lines)
5 */3 * * * los40 line
# <<< umucollect los40
"""


def test_replace_block_keeps_everything_else():
    updated = cron.replace_block(
        CRONTAB, "bbk", ["# >>> umucollect bbk", "new", "# <<< umucollect bbk"]
    )

    assert updated == CRONTAB.replace(
        "# >>> umucollect bbk (from /old.yaml; edit the YAML, not these lines)\n0 */3 * * * old line",
        "# >>> umucollect bbk\nnew",
    )
    # Same block again: same crontab (idempotent).
    block = ["# >>> umucollect bbk", "new", "# <<< umucollect bbk"]
    assert cron.replace_block(updated, "bbk", block) == updated
    # New project: added at the end; removed: only its block goes.
    assert cron.replace_block("", "x", ["# >>> umucollect x", "l", "# <<< umucollect x"]) == (
        "# >>> umucollect x\nl\n# <<< umucollect x\n"
    )
    removed = cron.replace_block(CRONTAB, "bbk", [])
    assert "old line" not in removed and "los40 line" in removed and "/other/job.sh" in removed

    with pytest.raises(cron.CronError, match="without"):
        cron.replace_block("# >>> umucollect bbk\nline\n", "bbk", [])


class FakeCrontab:
    """Fake `crontab -l` / `crontab -` (no real crontab is touched in tests)."""

    def __init__(self, text=None):
        self.text = text

    def __call__(self, args, input=None, capture_output=True, text=True):
        if args == ["crontab", "-l"]:
            if self.text is None:
                return subprocess.CompletedProcess(args, 1, "", "no crontab for user\n")
            return subprocess.CompletedProcess(args, 0, self.text, "")
        assert args == ["crontab", "-"]
        self.text = input
        return subprocess.CompletedProcess(args, 0, "", "")


def test_install_and_remove(tmp_path):
    fake = FakeCrontab()  # user without crontab yet
    project = config(base=str(tmp_path / "base"), **SCHEDULED)

    block = cron.install(project, tmp_path / "bbk.yaml", run=fake)
    assert fake.text == "\n".join(block) + "\n"
    assert (tmp_path / "base" / "logs").is_dir()  # cron writes cron.log there
    cron.install(project, tmp_path / "bbk.yaml", run=fake)
    assert fake.text == "\n".join(block) + "\n"  # installing twice changes nothing

    assert cron.remove(project, run=fake) is True
    assert fake.text == ""
    assert cron.remove(project, run=fake) is False


def test_schedule_errors():
    with pytest.raises(ValueError, match="unknown schedule 'nightly'"):
        config(schedules={"noon": "0 12 * * *"}, schedule="nightly")
    with pytest.raises(ValueError, match="not a cron expression"):
        config(schedules={"noon": "every day at 12"})
    with pytest.raises(ValueError, match="unknown schedule"):
        config(account_defaults={"schedule_by_platform": {"x": "noon"}})
    # A chained source must run with the source it takes its input from.
    with pytest.raises(ValueError, match="differs from"):
        UMUCollectProjectConfig.model_validate(
            {
                "project": {"id": "t"},
                "schedules": {"a": "0 8 * * *", "b": "0 9 * * *"},
                "sources": [
                    {"id": "posts", "platform": "instagram", "schedule": "a"},
                    {
                        "id": "comments",
                        "platform": "instagram",
                        "schedule": "b",
                        "options": {"inputs_from": {"source": "posts", "field": "url"}},
                    },
                ],
            }
        )
    # The old unused form is accepted and ignored.
    old = UMUCollectProjectConfig.model_validate(
        {
            "project": {"id": "t"},
            "sources": [{"id": "s", "platform": "youtube", "schedule": {"type": "manual"}}],
        }
    )
    assert old.sources[0].schedule is None
