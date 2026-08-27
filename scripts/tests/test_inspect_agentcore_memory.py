import hashlib
import json

from scripts.inspect_agentcore_memory import _decode_message


def test_decode_reasoning_record_exposes_structure_without_signature() -> None:
    signature = "opaque-signed-reasoning"
    encoded = json.dumps(
        {
            "message": {
                "role": "assistant",
                "content": [
                    {"reasoningContent": {"reasoningText": {"text": "", "signature": signature}}}
                ],
            }
        }
    )

    decoded = _decode_message({"content": {"text": encoded}})

    assert decoded == {
        "kind": "conversational",
        "role": "assistant",
        "assistantReasoning": {
            "blockCount": 1,
            "blocks": [
                {
                    "textOmitted": False,
                    "textCharacterCount": 0,
                    "signatureCharacterCount": len(signature),
                    "signatureSha256": hashlib.sha256(signature.encode()).hexdigest(),
                }
            ],
        },
    }
