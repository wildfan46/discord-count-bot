"""Shared test setup.

app.py and config.py talk to AWS as soon as they are imported: config.py
creates an SSM client and app.py reads the Discord public key from SSM and
creates a DynamoDB resource. Here boto3 is swapped for mocks while app is
imported, so the tests run without AWS credentials or network access.
"""
import os
import sys
import time
from unittest import mock

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ed25519

REPO_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC_DIR = os.path.join(REPO_DIR, "src")
REFRESHER_DIR = os.path.join(REPO_DIR, "quip_refresher")
sys.path.insert(0, SRC_DIR)
sys.path.insert(0, REFRESHER_DIR)

# Match the Lambda environment set in template.yaml.
os.environ["TZ"] = "America/Chicago"
time.tzset()
os.environ.setdefault("DISCORD_KEY_PARAM", "/discord-count-bot/test/DISCORD_KEY")

# A throwaway key pair stands in for the Discord application key.
SIGNING_KEY = ed25519.Ed25519PrivateKey.generate()
PUBLIC_KEY_HEX = SIGNING_KEY.public_key().public_bytes(
    encoding=serialization.Encoding.Raw,
    format=serialization.PublicFormat.Raw,
).hex()

fake_ssm = mock.MagicMock(name="ssm")
fake_ssm.get_parameter.return_value = {"Parameter": {"Value": PUBLIC_KEY_HEX}}

with mock.patch("boto3.client", return_value=fake_ssm), \
        mock.patch("boto3.resource", return_value=mock.MagicMock(name="dynamodb")):
    import app  # noqa: E402,F401


@pytest.fixture
def table(monkeypatch):
    """A fresh mock DynamoDB table for each test."""
    fake_table = mock.MagicMock(name="table")
    fake_table.query.return_value = {"Items": []}
    monkeypatch.setattr(app, "table", fake_table)
    return fake_table


@pytest.fixture
def signed_event():
    """Build an API Gateway event signed the way Discord signs requests."""
    def build(body, timestamp="1700000000"):
        signature = SIGNING_KEY.sign(f"{timestamp}{body}".encode()).hex()
        return {
            "headers": {
                "x-signature-ed25519": signature,
                "x-signature-timestamp": timestamp,
            },
            "body": body,
        }
    return build
