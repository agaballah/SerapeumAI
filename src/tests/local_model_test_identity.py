"""Explicit test-only model identities; the installed application default is unchanged."""
import hashlib
import os

MODEL_SHA256 = {
    "gemma4-e4b-qat": "676c35070db6dbe52f93e9c864ee0fba4eddea94b9c875d9cb10daff453fbaee",
    "ministral3-8b": "33e7a72cf5e6e2cfc2f2847075acc013d68bba023e35310cef86b5cf8fdca761",
    "qwen35-4b": "217002fa8008ef4fc6d548353a3aebef055a96e6ff8e0e2c0953ef8254a89c14",
    "qwen35-9b": "cd76ec205963b3b33350093e6904d9de16c4e666fd104e1f632d25c7f15f2a13",
    "qwen25-15b": "6a1a2eb6d15622bf3c96857206351ba97e1af16c30d7a74ee38970e434e9407e",
    "granite42-3b": "e0406663965846ae22a403456eb826ccce5f450840491f71952f18a7cb78e7d5",
    "granite42-8b": "16a9369d0805f80b7377d25d87f937a90c05dc04ad79173a52001e42c9aab311",
}

def assert_pinned_test_model(model):
    identity = os.environ.get("SERAPEUM_TEST_MODEL_ID", "qwen25-15b")
    assert identity in MODEL_SHA256, identity
    with model.open("rb") as handle:
        digest = hashlib.file_digest(handle, "sha256").hexdigest()
    assert digest == MODEL_SHA256[identity], (identity, digest)
    print("Actual pinned model:", identity, digest, flush=True)
