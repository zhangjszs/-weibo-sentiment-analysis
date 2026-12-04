"""Keep the environment example aligned with required Compose substitutions."""

import re
from pathlib import Path

import pytest


@pytest.mark.unit
def test_compose_required_variables_have_single_template_assignment():
    root = Path(__file__).resolve().parents[1]
    compose = (root / "docker-compose.yml").read_text(encoding="utf-8")
    template = (root / ".env.example").read_text(encoding="utf-8")
    required = set(re.findall(r"\$\{([A-Z_][A-Z0-9_]*):\?", compose))
    assignments = re.findall(r"^([A-Z_][A-Z0-9_]*)=", template, re.MULTILINE)

    assert "REDIS_PASSWORD" in required
    assert required <= set(assignments)
    assert assignments.count("REDIS_PASSWORD") == 1
    docker_section = template.split("Docker 变量分区说明", 1)[1]
    assert re.search(r"^REDIS_PASSWORD=", docker_section, re.MULTILINE)
