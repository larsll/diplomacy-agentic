"""Expose the deployment's default game config and model catalog to the SPA."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

import boto3

from api.authz import CREATOR, VIEWER, require_role
from api.cors import cors_headers
from config.catalog import enabled_external_providers, provider_statuses

_MODEL_CATALOG_PATH = Path(__file__).parent.parent / "config" / "model-catalog.json"


def lambda_handler(event: dict[str, Any], _context: Any) -> dict[str, Any]:
    """Return the SSM-resolved default config, model catalog, and non-sensitive provider status."""
    if (denied := require_role(event, {CREATOR, VIEWER})) is not None:
        return denied
    default_config = json.loads(
        boto3.client("ssm").get_parameter(Name=os.environ["DEFAULT_GAME_CONFIG_PARAMETER_NAME"])[
            "Parameter"
        ]["Value"]
    )
    with _MODEL_CATALOG_PATH.open(encoding="utf-8") as catalog_file:
        model_catalog = json.load(catalog_file)
    return {
        "statusCode": 200,
        "headers": cors_headers(event),
        "body": json.dumps(
            {
                "defaultConfig": default_config,
                "modelCatalog": model_catalog,
                "providers": provider_statuses(enabled_external_providers()),
            }
        ),
    }
