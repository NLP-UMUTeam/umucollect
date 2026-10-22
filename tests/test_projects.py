"""BBK Live and LOS40 must collect exactly the same: only the account, its handles, the subtitle
languages (BBK Live adds Basque) and the cron time (5 minutes apart) may differ.

The project YAMLs live in projects/ (not in git): without them, the test is skipped.
"""

import json
import re
from pathlib import Path

import pytest

from umucollect.config.loader import load_project_config

PROJECTS = Path(__file__).resolve().parents[1] / "projects"
EVENTS = {
    "bbklive": (
        "bbk",
        [
            "https://www.youtube.com/user/BilbaoBBKLiveOficial",
            "bilbaobbkliveoficial",
            "bilbaobbklive",
        ],
    ),
    "los40": (
        "los40",
        ["https://www.youtube.com/channel/UCDwjiSF4qEb3aeT3ZLkPc_Q", "los40spain", "los40"],
    ),
}


def generated_sources(name):
    """Sources of a project with its account id and handles replaced by placeholders."""
    account, handles = EVENTS[name]
    config = load_project_config(PROJECTS / f"{name}.yaml")
    sources = {}
    for source in config.sources:
        text = json.dumps(source.model_dump(exclude_defaults=True), sort_keys=True)
        text = text.replace(f'"{account}_', '"ACCOUNT_').replace(f'"{account}"', '"ACCOUNT"')
        for handle in handles:
            text = re.sub(re.escape(handle), "HANDLE", text, flags=re.IGNORECASE)
        data = json.loads(text)
        sources[data.pop("id")] = data
    return config, sources


@pytest.mark.skipif(
    not all((PROJECTS / f"{name}.yaml").exists() for name in EVENTS),
    reason="projects/bbklive.yaml and projects/los40.yaml are not here",
)
def test_bbklive_and_los40_collect_the_same():
    bbk_config, bbk = generated_sources("bbklive")
    los40_config, los40 = generated_sources("los40")

    assert bbk == los40
    assert bbk_config.account_defaults == los40_config.account_defaults
    assert bbk_config.normalization == los40_config.normalization
    assert bbk_config.pipeline == los40_config.pipeline
    # Allowed differences.
    bbk_media, los40_media = bbk_config.media.model_dump(), los40_config.media.model_dump()
    assert bbk_media["ytdlp"].pop("subtitle_langs") == ["es", "eu", "en", ".*-orig"]
    los40_media["ytdlp"].pop("subtitle_langs")
    assert bbk_media == los40_media
    assert bbk_config.schedules == {"twice_daily": "0 8,20 * * *"}
    assert los40_config.schedules == {"twice_daily": "5 8,20 * * *"}
