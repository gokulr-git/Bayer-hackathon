import os
from pathlib import Path
from dotenv import load_dotenv

load_dotenv()

AWS_REGION = os.getenv("AWS_REGION", "ap-south-1")
BEDROCK_REGION = os.getenv("BEDROCK_REGION", "us-east-1")
BEDROCK_MODEL_ID = os.getenv("BEDROCK_MODEL_ID", "amazon.nova-lite-v1:0")
S3_BUCKET = os.getenv("S3_BUCKET", "incident-commander-reports")
SNS_TOPIC_ARN = os.getenv("SNS_TOPIC_ARN", "")
ALERT_EMAIL = os.getenv("ALERT_EMAIL", "")
DATA_SOURCE = os.getenv("DATA_SOURCE", "local")
USE_MOCK_LLM = os.getenv("USE_MOCK_LLM", "false").lower() == "true"
LOCAL_DATA_DIR = Path(__file__).parent / "data"
