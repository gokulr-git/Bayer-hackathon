"""
Data loader that reads mock incident data from local files or S3.
Controlled by DATA_SOURCE env var: "local" (default) or "s3".
"""

import json
import logging
import boto3
from app.config import DATA_SOURCE, LOCAL_DATA_DIR, S3_BUCKET, AWS_REGION

logger = logging.getLogger(__name__)

_s3 = None


def _get_s3():
    global _s3
    if _s3 is None:
        _s3 = boto3.client("s3", region_name=AWS_REGION)
    return _s3


def _load_local(filename: str) -> dict:
    path = LOCAL_DATA_DIR / filename
    with open(path) as f:
        return json.load(f)


def _load_s3(key: str) -> dict:
    client = _get_s3()
    resp = client.get_object(Bucket=S3_BUCKET, Key=key)
    return json.loads(resp["Body"].read())


def _load(filename: str, s3_key: str | None = None) -> dict:
    if DATA_SOURCE == "s3":
        return _load_s3(s3_key or filename)
    return _load_local(filename)


def load_logs() -> dict:
    logger.info("Loading application logs")
    return _load("logs.json", "data/logs.json")


def load_metrics() -> dict:
    logger.info("Loading performance metrics")
    return _load("metrics.json", "data/metrics.json")


def load_deployments() -> dict:
    logger.info("Loading deployment history")
    return _load("deploy.json", "data/deploy.json")
