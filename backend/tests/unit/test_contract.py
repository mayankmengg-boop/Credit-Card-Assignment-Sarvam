"""The served API and docs/api/openapi.yaml must list the same operations (no drift either way)."""

from pathlib import Path

import yaml

from app.main import create_app

CONTRACT = Path(__file__).resolve().parents[3] / "docs" / "api" / "openapi.yaml"
METHODS = {"get", "post", "put", "patch", "delete"}


def test_every_contract_operation_is_served_and_vice_versa() -> None:
    served = {(m, p) for p, ops in create_app().openapi()["paths"].items() for m in ops if m in METHODS}
    documented = yaml.safe_load(CONTRACT.read_text())["paths"]
    contract = {(m, p) for p, ops in documented.items() for m in ops if m in METHODS}
    assert contract - served == set(), "in openapi.yaml but not served"
    assert served - contract == set(), "served but missing from openapi.yaml"
