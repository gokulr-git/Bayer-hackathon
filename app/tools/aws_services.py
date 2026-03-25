"""
AWS service integrations: SNS alerts and S3 report storage.
"""

import json
import logging
from datetime import datetime, timezone

import boto3
from app.config import AWS_REGION, S3_BUCKET, SNS_TOPIC_ARN, ALERT_EMAIL

logger = logging.getLogger(__name__)

_sns = None
_s3 = None


def _get_sns():
    global _sns
    if _sns is None:
        _sns = boto3.client("sns", region_name=AWS_REGION)
    return _sns


def _get_s3():
    global _s3
    if _s3 is None:
        _s3 = boto3.client("s3", region_name=AWS_REGION)
    return _s3


def ensure_sns_topic() -> str:
    """Create SNS topic and subscribe the alert email if not already done."""
    if SNS_TOPIC_ARN:
        return SNS_TOPIC_ARN

    sns = _get_sns()
    resp = sns.create_topic(Name="incident-commander-alerts")
    topic_arn = resp["TopicArn"]
    logger.info(f"Created SNS topic: {topic_arn}")

    if ALERT_EMAIL:
        sns.subscribe(
            TopicArn=topic_arn,
            Protocol="email",
            Endpoint=ALERT_EMAIL,
        )
        logger.info(f"Subscribed {ALERT_EMAIL} to SNS topic (confirmation email sent)")

    return topic_arn


def send_sns_alert(incident_id: str, rca_report: str, decision: dict, topic_arn: str = ""):
    """Send RCA summary as an SNS email alert."""
    try:
        arn = topic_arn or ensure_sns_topic()
        sns = _get_sns()

        subject = f"INCIDENT {incident_id} — {decision.get('decision', 'ALERT')}"
        if len(subject) > 100:
            subject = subject[:97] + "..."

        report_url = ""
        if S3_BUCKET:
            report_url = f"\n\nFull report: https://s3.{AWS_REGION}.amazonaws.com/{S3_BUCKET}/reports/{incident_id}.md"

        message = (
            f"Autonomous Incident Commander — Alert\n"
            f"{'=' * 50}\n\n"
            f"Incident: {incident_id}\n"
            f"Decision: {decision.get('decision', 'N/A')}\n"
            f"Urgency: {decision.get('urgency', 'N/A')}\n"
            f"Recovery: {decision.get('estimated_recovery', 'N/A')}\n"
            f"{report_url}\n\n"
            f"{'=' * 50}\n"
            f"RCA REPORT\n"
            f"{'=' * 50}\n\n"
            f"{rca_report}\n"
        )

        sns.publish(TopicArn=arn, Subject=subject, Message=message)
        logger.info(f"[{incident_id}] SNS alert sent to topic {arn}")
        return True
    except Exception as e:
        logger.error(f"[{incident_id}] Failed to send SNS alert: {e}")
        return False


def ensure_s3_bucket():
    """Create the S3 bucket if it doesn't exist."""
    try:
        s3 = _get_s3()
        s3.head_bucket(Bucket=S3_BUCKET)
    except Exception:
        try:
            s3 = _get_s3()
            if AWS_REGION == "us-east-1":
                s3.create_bucket(Bucket=S3_BUCKET)
            else:
                s3.create_bucket(
                    Bucket=S3_BUCKET,
                    CreateBucketConfiguration={"LocationConstraint": AWS_REGION},
                )
            logger.info(f"Created S3 bucket: {S3_BUCKET}")
        except Exception as e:
            logger.error(f"Failed to create S3 bucket: {e}")


def store_report_s3(incident_id: str, report: str, full_state: dict):
    """Store the RCA report and full investigation state in S3."""
    if not S3_BUCKET:
        logger.warning("S3_BUCKET not configured, skipping report storage")
        return None

    try:
        s3 = _get_s3()
        ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")

        report_key = f"reports/{incident_id}.md"
        s3.put_object(
            Bucket=S3_BUCKET,
            Key=report_key,
            Body=report.encode("utf-8"),
            ContentType="text/markdown",
        )

        state_key = f"reports/{incident_id}-state.json"
        serializable = {k: v for k, v in full_state.items() if k != "rca_report"}
        s3.put_object(
            Bucket=S3_BUCKET,
            Key=state_key,
            Body=json.dumps(serializable, indent=2, default=str).encode("utf-8"),
            ContentType="application/json",
        )

        logger.info(f"[{incident_id}] Report stored in S3: s3://{S3_BUCKET}/{report_key}")
        return f"s3://{S3_BUCKET}/{report_key}"
    except Exception as e:
        logger.error(f"[{incident_id}] Failed to store report in S3: {e}")
        return None
