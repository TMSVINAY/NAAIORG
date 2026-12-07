"""Milestone 2 tests: generated OpenCode agent definition files."""

from __future__ import annotations

import re
from pathlib import Path

from app.agents.generate import (
    AGENTS_DIR,
    MANAGED_MARKER,
    _yaml_scalar,
    config_hash,
    generate_all,
    render_agent_file,
    render_system_prompt,
)
from app.org.catalog import AGENTS, MODEL_TIERS, permission_rules


def _split_frontmatter(text: str) -> tuple[dict, str]:
    assert text.startswith("---\n"), "agent file must start with frontmatter"
    end = text.index("\n---\n", 3)
    header = text[4:end]
    body = text[end + 5 :]
    fields: dict = {}
    current_key: str | None = None
    for raw in header.splitlines():
        if not raw.strip():
            continue
        indent = len(raw) - len(raw.lstrip())
        line = raw.strip()
        if line.startswith("- "):
            fields.setdefault(current_key, [])
            fields[current_key].append(line[2:])
            continue
        m = re.match(r"^([a-z_]+):\s*(.*)$", line)
        if not m:
            continue
        key, value = m.group(1), m.group(2)
        if indent == 0:
            if value == "":
                fields[key] = []
                current_key = key
            else:
                fields[key] = value
                current_key = None
        elif current_key and fields.get(current_key):
            # nested key inside the current list item: flatten as key:value pairs
            fields[current_key][-1] += "|" + line
        else:
            fields[key] = value
    return fields, body


def test_generate_writes_all_agent_files():
    result = generate_all()
    assert result["count"] == 49
    assert AGENTS_DIR.exists()
    for agent in AGENTS:
        path = AGENTS_DIR / f"{agent.key}.md"
        assert path.exists(), f"missing agent file {path}"
        assert path.read_text(encoding="utf-8").startswith("---")


def test_agent_files_have_valid_frontmatter():
    generate_all()
    for agent in AGENTS:
        text = (AGENTS_DIR / f"{agent.key}.md").read_text(encoding="utf-8")
        fields, body = _split_frontmatter(text)
        assert fields["mode"] == "all", f"{agent.key} must be selectable as a session agent"
        assert fields["model"] in MODEL_TIERS.values()
        assert int(fields["steps"]) > 0
        assert "permissions" in fields and len(fields["permissions"]) > 10
        assert fields["description"]
        assert body.strip(), f"{agent.key} has no system prompt"


def test_agent_files_declare_identity_and_boundaries():
    generate_all()
    for agent in AGENTS:
        text = (AGENTS_DIR / f"{agent.key}.md").read_text(encoding="utf-8")
        _, body = _split_frontmatter(text)
        assert agent.name in body, f"{agent.key} prompt must name the agent"
        assert f"`{agent.key}`" in body, f"{agent.key} prompt must include its id"
        assert "## Out of scope" in body
        assert "## Responsibilities" in body
        assert "=== TASK REPORT ===" in body, f"{agent.key} must use the shared report contract"
        assert MANAGED_MARKER in body
        # every responsibility from the catalog appears in the prompt
        for responsibility in agent.responsibilities:
            assert responsibility in body, f"{agent.key} missing responsibility: {responsibility}"


def test_system_prompt_lists_prohibited_work():
    for agent in AGENTS:
        prompt = render_system_prompt(agent)
        for item in agent.prohibited:
            assert item in prompt, f"{agent.key} missing prohibited item: {item}"


def test_permission_file_matches_catalog():
    generate_all()
    for agent in AGENTS:
        text = (AGENTS_DIR / f"{agent.key}.md").read_text(encoding="utf-8")
        fields, _ = _split_frontmatter(text)
        expected = [
            f"action: {_yaml_scalar(r['action'])}"
            f"|resource: {_yaml_scalar(r['resource'])}"
            f"|effect: {r['effect']}"
            for r in permission_rules(agent)
        ]
        actual = fields["permissions"]
        assert actual, f"{agent.key} has no rendered permissions"
        assert actual == expected, f"{agent.key} permission file drifted from the catalog"


def test_config_hash_is_stable_and_sensitive():
    a = AGENTS[0]
    h1 = config_hash(a)
    h2 = config_hash(a)
    assert h1 == h2
    assert config_hash(a, steps=a.steps + 1) != h1


def test_generated_file_changes_when_settings_change(tmp_path: Path):
    spec = next(a for a in AGENTS if a.key == "backend-developer")
    default_text = render_agent_file(spec)
    changed_text = render_agent_file(spec, model_id="opencode/beam-free", steps=7)
    assert "model: opencode/deepseek-v4.1-flash-free" in default_text
    assert "model: opencode/beam-free" in changed_text
    assert "steps: 7" in changed_text
    (tmp_path / "backend-developer.md").write_text(changed_text, encoding="utf-8")
    assert (tmp_path / "backend-developer.md").read_text(encoding="utf-8") == changed_text


def test_project_opencode_config_written():
    result = generate_all()
    from app.config import REPO_ROOT

    cfg = REPO_ROOT / "opencode.jsonc"
    assert cfg.exists()
    text = cfg.read_text(encoding="utf-8")
    assert "$schema" in text
    assert "git push" in text
    assert result["config"] == str(cfg)
