"""Tests run the Lambda code against moto's in-memory DynamoDB. No AWS account is touched.

    uv run --with pytest --with boto3 --with moto pytest cloud/tests
"""

import os
import sys
from pathlib import Path

import boto3
import pytest
from moto import mock_aws

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lambda"))

from blueconnect_cloud import config, notify  # noqa: E402
from blueconnect_cloud.store import Store  # noqa: E402

TABLE = "blueconnect-test"


def create_table(resource, name=TABLE):
    resource.create_table(
        TableName=name,
        BillingMode="PAY_PER_REQUEST",
        KeySchema=[{"AttributeName": "pk", "KeyType": "HASH"}, {"AttributeName": "sk", "KeyType": "RANGE"}],
        AttributeDefinitions=[{"AttributeName": "pk", "AttributeType": "S"},
                              {"AttributeName": "sk", "AttributeType": "S"}],
    )


@pytest.fixture
def store(monkeypatch):
    for name in ("AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY"):
        monkeypatch.setenv(name, "testing")
    monkeypatch.setenv("AWS_DEFAULT_REGION", "ap-southeast-2")
    monkeypatch.delenv("AWS_PROFILE", raising=False)
    with mock_aws():
        resource = boto3.resource("dynamodb")
        create_table(resource)
        yield Store(TABLE, resource)


@pytest.fixture
def settings(monkeypatch):
    for name in list(os.environ):
        if name in ("API_TOKEN", "COGNITO_CLIENT_ID", "NTFY_URL", "NTFY_TOKEN", "POOL_NAME", "POOL_VOLUME_LITRES",
                    "PH_TARGET", "ACID_ML_PER_TENTH_PH", "CHLORINE_PERCENT"):
            monkeypatch.delenv(name)
    monkeypatch.setenv("TABLE_NAME", TABLE)
    monkeypatch.setenv("API_TOKEN", "secret-token")
    monkeypatch.setenv("COGNITO_CLIENT_ID", "dashboard-client")
    monkeypatch.setenv("UTC_OFFSET_HOURS", "10")
    monkeypatch.setenv("WEATHER_LATITUDE", "-33.87")
    monkeypatch.setenv("WEATHER_LONGITUDE", "151.21")
    monkeypatch.setenv("WEATHER_LOCATION", "Testville")
    return config.load()


@pytest.fixture
def sent(monkeypatch):
    """Capture notifications instead of delivering them."""
    captured = []
    monkeypatch.setattr(notify, "send", lambda settings, notification: captured.append(notification) or True)
    return captured
