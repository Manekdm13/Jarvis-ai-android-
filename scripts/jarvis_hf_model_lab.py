#!/usr/bin/env python3
"""Discover public Hugging Face model candidates for JARVIS evaluation.

This tool is metadata-only: it never downloads model weights, runs remote code,
uses a token, or changes the active JARVIS provider. Every result is a candidate
for a separate, sandboxed evaluation and human license review.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from typing import Any, Callable
from urllib.parse import urlencode
from urllib.request import Request, urlopen

TASKS = {
    "reasoning": "text-generation",
    "speech_to_text": "automatic-speech-recognition",
    "text_to_speech": "text-to-speech",
    "embeddings": "feature-extraction",
    "classification": "text-classification",
}
MODEL_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*(?:/[A-Za-z0-9][A-Za-z0-9._-]*)?$")
LICENSE_TAG = re.compile(r"^license:(.+)$")


class ModelLabError(RuntimeError):
    """Hugging Face discovery failed or returned an unsafe response."""


def _license(record: dict[str, Any]) -> str | None:
    card = record.get("cardData")
    if isinstance(card, dict) and isinstance(card.get("license"), str):
        return card["license"].strip().lower() or None
    tags = record.get("tags")
    if isinstance(tags, list):
        for tag in tags:
            if isinstance(tag, str):
                match = LICENSE_TAG.fullmatch(tag)
                if match:
                    return match.group(1).strip().lower() or None
    return None


def screen_model_record(record: Any, *, expected_pipeline: str) -> dict[str, Any]:
    """Normalize and conservatively screen one Hub model record."""
    if not isinstance(record, dict):
        raise ModelLabError("Model Hub returned a non-object model record.")
    model_id = record.get("modelId") or record.get("id")
    if not isinstance(model_id, str) or not MODEL_ID.fullmatch(model_id):
        raise ModelLabError("Model Hub returned an invalid model identifier.")
    if record.get("private") is not False:
        status, reason = "rejected", "public visibility could not be confirmed"
    elif record.get("gated") is not False:
        status, reason = "rejected", "model is gated or gating status is unknown"
    elif record.get("pipeline_tag") != expected_pipeline:
        status, reason = "rejected", "pipeline does not match the requested capability"
    else:
        license_id = _license(record)
        if not license_id:
            status, reason = "manual_license_review", "license metadata is missing"
        else:
            status, reason = "candidate_for_sandbox_evaluation", "public metadata passed; license and hardware review still required"
    tags = record.get("tags") if isinstance(record.get("tags"), list) else []
    return {
        "model_id": model_id,
        "pipeline_tag": record.get("pipeline_tag") if isinstance(record.get("pipeline_tag"), str) else None,
        "license": _license(record),
        "downloads": record.get("downloads") if isinstance(record.get("downloads"), int) else None,
        "likes": record.get("likes") if isinstance(record.get("likes"), int) else None,
        "library_name": record.get("library_name") if isinstance(record.get("library_name"), str) else None,
        "safetensors": record.get("safetensors") if isinstance(record.get("safetensors"), dict) else None,
        "tags": [tag for tag in tags if isinstance(tag, str)][:40],
        "status": status,
        "reason": reason,
        "auto_adopted": False,
    }


def discover_models(
    query: str,
    capability: str,
    *,
    limit: int = 10,
    opener: Callable[..., Any] = urlopen,
) -> list[dict[str, Any]]:
    """Query the public Hub API without credentials and return screened metadata."""
    if capability not in TASKS:
        raise ModelLabError("Unsupported capability. Choose one of: " + ", ".join(TASKS))
    if not isinstance(query, str) or not query.strip() or len(query) > 120:
        raise ModelLabError("A non-empty search query of at most 120 characters is required.")
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 25:
        raise ModelLabError("Limit must be an integer from 1 to 25.")
    params = urlencode({
        "search": query.strip(),
        "pipeline_tag": TASKS[capability],
        "sort": "downloads",
        "direction": "-1",
        "limit": limit,
    })
    request = Request(
        "https://huggingface.co/api/models?" + params,
        headers={"Accept": "application/json", "User-Agent": "JARVIS-Model-Lab/1.0"},
        method="GET",
    )
    try:
        with opener(request, timeout=12) as response:
            raw = response.read(2_000_001)
        if len(raw) > 2_000_000:
            raise ModelLabError("Model Hub response exceeded the 2 MB safety limit.")
        payload = json.loads(raw.decode("utf-8"))
    except ModelLabError:
        raise
    except Exception as exc:
        raise ModelLabError("Hugging Face discovery request failed: " + type(exc).__name__) from exc
    if not isinstance(payload, list) or len(payload) > limit:
        raise ModelLabError("Model Hub returned an unexpected model-list response.")
    return [screen_model_record(item, expected_pipeline=TASKS[capability]) for item in payload]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--query", required=True)
    parser.add_argument("--capability", choices=sorted(TASKS), default="reasoning")
    parser.add_argument("--limit", type=int, default=10)
    args = parser.parse_args(argv)
    try:
        result = discover_models(args.query, args.capability, limit=args.limit)
    except ModelLabError as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, indent=2), file=sys.stderr)
        return 2
    print(json.dumps({
        "ok": True,
        "capability": args.capability,
        "models": result,
        "notice": "Metadata discovery only. No model was downloaded, executed, or adopted.",
    }, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
