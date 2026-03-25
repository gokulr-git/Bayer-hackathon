#!/usr/bin/env bash
#
# Sets up the CloudWatch Logs → Lambda → Incident Commander trigger pipeline.
#
# Prerequisites:
#   - AWS CLI configured
#   - The Incident Commander ECS service is running
#
# Usage:
#   chmod +x deploy/setup_cloudwatch_trigger.sh
#   export INCIDENT_API_URL=http://<ECS_PUBLIC_IP>:8000
#   ./deploy/setup_cloudwatch_trigger.sh
#
set -euo pipefail

AWS_REGION="${AWS_REGION:-ap-south-1}"
LAMBDA_NAME="incident-commander-trigger"
LAMBDA_ROLE_NAME="incident-commander-lambda-role"
LOG_GROUP_NAME="${LOG_GROUP_NAME:-/ecs/checkout-service}"
FILTER_NAME="incident-error-filter"
INCIDENT_API_URL="${INCIDENT_API_URL:-http://localhost:8000}"

echo "=== CloudWatch Trigger Setup ==="
echo "Region:     $AWS_REGION"
echo "Log Group:  $LOG_GROUP_NAME"
echo "API URL:    $INCIDENT_API_URL"
echo ""

# ── Step 1: Create IAM Role for Lambda ────────────────────────────────────────
echo "[1/4] Creating Lambda IAM role..."
aws iam get-role --role-name "$LAMBDA_ROLE_NAME" 2>/dev/null || \
aws iam create-role \
  --role-name "$LAMBDA_ROLE_NAME" \
  --assume-role-policy-document '{
    "Version": "2012-10-17",
    "Statement": [{
      "Effect": "Allow",
      "Principal": {"Service": "lambda.amazonaws.com"},
      "Action": "sts:AssumeRole"
    }]
  }'

aws iam attach-role-policy --role-name "$LAMBDA_ROLE_NAME" \
  --policy-arn arn:aws:iam::aws:policy/service-role/AWSLambdaBasicExecutionRole 2>/dev/null || true

# Grant Bedrock access so the Lambda can parse logs with LLM
aws iam put-role-policy --role-name "$LAMBDA_ROLE_NAME" \
  --policy-name BedrockAccess \
  --policy-document '{
    "Version": "2012-10-17",
    "Statement": [{
      "Effect": "Allow",
      "Action": ["bedrock:InvokeModel","bedrock:Converse"],
      "Resource": "*"
    }]
  }'

LAMBDA_ROLE_ARN=$(aws iam get-role --role-name "$LAMBDA_ROLE_NAME" --query 'Role.Arn' --output text)
echo "  Role ARN: $LAMBDA_ROLE_ARN"

# Wait for role propagation
sleep 10

# ── Step 2: Package and create Lambda ─────────────────────────────────────────
echo "[2/4] Deploying Lambda function..."

cd lambda
zip -j /tmp/lambda-trigger.zip cloudwatch_trigger.py
cd ..

LAMBDA_EXISTS=$(aws lambda get-function --function-name "$LAMBDA_NAME" --region "$AWS_REGION" 2>/dev/null && echo "yes" || echo "no")

LAMBDA_ENV="Variables={INCIDENT_API_URL=$INCIDENT_API_URL,BEDROCK_REGION=us-east-1,BEDROCK_MODEL_ID=amazon.nova-lite-v1:0}"

if [ "$LAMBDA_EXISTS" = "yes" ]; then
  aws lambda update-function-code \
    --function-name "$LAMBDA_NAME" \
    --zip-file fileb:///tmp/lambda-trigger.zip \
    --region "$AWS_REGION"
  sleep 5
  aws lambda update-function-configuration \
    --function-name "$LAMBDA_NAME" \
    --environment "$LAMBDA_ENV" \
    --timeout 120 \
    --memory-size 256 \
    --region "$AWS_REGION"
else
  aws lambda create-function \
    --function-name "$LAMBDA_NAME" \
    --runtime python3.12 \
    --handler cloudwatch_trigger.lambda_handler \
    --role "$LAMBDA_ROLE_ARN" \
    --zip-file fileb:///tmp/lambda-trigger.zip \
    --timeout 120 \
    --memory-size 256 \
    --environment "$LAMBDA_ENV" \
    --region "$AWS_REGION"
fi

LAMBDA_ARN=$(aws lambda get-function --function-name "$LAMBDA_NAME" --region "$AWS_REGION" \
  --query 'Configuration.FunctionArn' --output text)
echo "  Lambda ARN: $LAMBDA_ARN"

# ── Step 3: Create CloudWatch Log Group (if needed) ───────────────────────────
echo "[3/4] Setting up CloudWatch log group..."
aws logs create-log-group --log-group-name "$LOG_GROUP_NAME" --region "$AWS_REGION" 2>/dev/null || true

# Grant CloudWatch Logs permission to invoke the Lambda
aws lambda add-permission \
  --function-name "$LAMBDA_NAME" \
  --statement-id "cloudwatch-logs-invoke" \
  --action "lambda:InvokeFunction" \
  --principal "logs.$AWS_REGION.amazonaws.com" \
  --source-arn "arn:aws:logs:${AWS_REGION}:$(aws sts get-caller-identity --query Account --output text):log-group:${LOG_GROUP_NAME}:*" \
  --region "$AWS_REGION" 2>/dev/null || true

# ── Step 4: Create Subscription Filter ────────────────────────────────────────
echo "[4/4] Creating CloudWatch subscription filter..."
aws logs put-subscription-filter \
  --log-group-name "$LOG_GROUP_NAME" \
  --filter-name "$FILTER_NAME" \
  --filter-pattern "?ERROR ?CRITICAL ?FATAL ?ALERT ?timeout ?latency" \
  --destination-arn "$LAMBDA_ARN" \
  --region "$AWS_REGION"

echo ""
echo "=== Setup Complete ==="
echo ""
echo "Pipeline: CloudWatch ($LOG_GROUP_NAME) → Lambda ($LAMBDA_NAME) → API ($INCIDENT_API_URL)"
echo ""
echo "To test, inject a log event:"
echo "  aws logs put-log-events \\"
echo "    --log-group-name $LOG_GROUP_NAME \\"
echo "    --log-stream-name test-stream \\"
echo "    --log-events '[{\"timestamp\":'"\$(date +%s000)"',\"message\":\"ERROR: p99 latency 2100ms exceeds 500ms threshold\"}]' \\"
echo "    --region $AWS_REGION"
