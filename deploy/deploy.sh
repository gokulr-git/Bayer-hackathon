#!/usr/bin/env bash
#
# Deploy the Autonomous Incident Commander to AWS ECS Fargate.
#
# Prerequisites:
#   - AWS CLI v2 configured with appropriate credentials
#   - Docker installed and running
#
# Usage:
#   chmod +x deploy/deploy.sh
#   ./deploy/deploy.sh
#
set -euo pipefail

# ── Configuration ─────────────────────────────────────────────────────────────
AWS_REGION="${AWS_REGION:-ap-south-1}"
AWS_ACCOUNT_ID=$(aws sts get-caller-identity --query Account --output text)
ECR_REPO="incident-commander"
ECS_CLUSTER="incident-commander-cluster"
ECS_SERVICE="incident-commander-svc"
ECS_TASK_FAMILY="incident-commander-task"
IMAGE_TAG="latest"
CONTAINER_PORT=8000
VPC_CIDR="10.0.0.0/16"

echo "=== Autonomous Incident Commander — AWS Deployment ==="
echo "Region:  $AWS_REGION"
echo "Account: $AWS_ACCOUNT_ID"
echo ""

# ── Step 1: Create ECR Repository ─────────────────────────────────────────────
echo "[1/7] Creating ECR repository..."
aws ecr describe-repositories --repository-names "$ECR_REPO" --region "$AWS_REGION" 2>/dev/null || \
  aws ecr create-repository --repository-name "$ECR_REPO" --region "$AWS_REGION" --image-scanning-configuration scanOnPush=true

ECR_URI="$AWS_ACCOUNT_ID.dkr.ecr.$AWS_REGION.amazonaws.com/$ECR_REPO"

# ── Step 2: Build & Push Docker Image ─────────────────────────────────────────
echo "[2/7] Building Docker image..."
docker build -t "$ECR_REPO:$IMAGE_TAG" .

echo "Logging into ECR..."
aws ecr get-login-password --region "$AWS_REGION" | \
  docker login --username AWS --password-stdin "$ECR_URI"

echo "Pushing image..."
docker tag "$ECR_REPO:$IMAGE_TAG" "$ECR_URI:$IMAGE_TAG"
docker push "$ECR_URI:$IMAGE_TAG"

# ── Step 3: Create IAM Execution Role ─────────────────────────────────────────
echo "[3/7] Setting up IAM roles..."

EXEC_ROLE_NAME="ecsIncidentCommanderExecRole"
TASK_ROLE_NAME="ecsIncidentCommanderTaskRole"

# Execution role (for ECS to pull images / write logs)
aws iam get-role --role-name "$EXEC_ROLE_NAME" 2>/dev/null || \
aws iam create-role \
  --role-name "$EXEC_ROLE_NAME" \
  --assume-role-policy-document '{
    "Version": "2012-10-17",
    "Statement": [{ "Effect": "Allow", "Principal": {"Service": "ecs-tasks.amazonaws.com"}, "Action": "sts:AssumeRole" }]
  }'
aws iam attach-role-policy --role-name "$EXEC_ROLE_NAME" \
  --policy-arn arn:aws:iam::aws:policy/service-role/AmazonECSTaskExecutionRolePolicy 2>/dev/null || true

# Task role (for application to call Bedrock, S3, etc.)
aws iam get-role --role-name "$TASK_ROLE_NAME" 2>/dev/null || \
aws iam create-role \
  --role-name "$TASK_ROLE_NAME" \
  --assume-role-policy-document '{
    "Version": "2012-10-17",
    "Statement": [{ "Effect": "Allow", "Principal": {"Service": "ecs-tasks.amazonaws.com"}, "Action": "sts:AssumeRole" }]
  }'

# Grant Bedrock + S3 + CloudWatch + SNS access
aws iam put-role-policy --role-name "$TASK_ROLE_NAME" \
  --policy-name IncidentCommanderAccess \
  --policy-document '{
    "Version": "2012-10-17",
    "Statement": [
      { "Effect": "Allow", "Action": ["bedrock:InvokeModel", "bedrock:InvokeModelWithResponseStream", "bedrock:Converse"], "Resource": "*" },
      { "Effect": "Allow", "Action": ["s3:GetObject", "s3:PutObject", "s3:ListBucket", "s3:CreateBucket", "s3:HeadBucket"], "Resource": "*" },
      { "Effect": "Allow", "Action": ["sns:CreateTopic", "sns:Subscribe", "sns:Publish"], "Resource": "*" },
      { "Effect": "Allow", "Action": ["logs:CreateLogGroup", "logs:CreateLogStream", "logs:PutLogEvents"], "Resource": "*" }
    ]
  }'

EXEC_ROLE_ARN="arn:aws:iam::${AWS_ACCOUNT_ID}:role/$EXEC_ROLE_NAME"
TASK_ROLE_ARN="arn:aws:iam::${AWS_ACCOUNT_ID}:role/$TASK_ROLE_NAME"

# ── Step 4: Create CloudWatch Log Group ───────────────────────────────────────
echo "[4/7] Creating CloudWatch log group..."
aws logs create-log-group --log-group-name "/ecs/$ECS_TASK_FAMILY" --region "$AWS_REGION" 2>/dev/null || true

# ── Step 5: Register ECS Task Definition ──────────────────────────────────────
echo "[5/7] Registering ECS task definition..."

cat > /tmp/task-def.json <<TASKDEF
{
  "family": "$ECS_TASK_FAMILY",
  "networkMode": "awsvpc",
  "requiresCompatibilities": ["FARGATE"],
  "cpu": "512",
  "memory": "1024",
  "executionRoleArn": "$EXEC_ROLE_ARN",
  "taskRoleArn": "$TASK_ROLE_ARN",
  "containerDefinitions": [
    {
      "name": "incident-commander",
      "image": "$ECR_URI:$IMAGE_TAG",
      "portMappings": [{ "containerPort": $CONTAINER_PORT, "protocol": "tcp" }],
      "environment": [
        { "name": "AWS_REGION", "value": "$AWS_REGION" },
        { "name": "BEDROCK_REGION", "value": "us-east-1" },
        { "name": "BEDROCK_MODEL_ID", "value": "amazon.nova-lite-v1:0" },
        { "name": "S3_BUCKET", "value": "incident-commander-reports" },
        { "name": "ALERT_EMAIL", "value": "gokulramasubbu7@gmail.com" },
        { "name": "DATA_SOURCE", "value": "local" },
        { "name": "USE_MOCK_LLM", "value": "false" }
      ],
      "logConfiguration": {
        "logDriver": "awslogs",
        "options": {
          "awslogs-group": "/ecs/$ECS_TASK_FAMILY",
          "awslogs-region": "$AWS_REGION",
          "awslogs-stream-prefix": "ecs"
        }
      },
      "healthCheck": {
        "command": ["CMD-SHELL", "python -c \"import urllib.request; urllib.request.urlopen('http://localhost:8000/health')\" || exit 1"],
        "interval": 30,
        "timeout": 5,
        "retries": 3,
        "startPeriod": 15
      }
    }
  ]
}
TASKDEF

aws ecs register-task-definition --cli-input-json file:///tmp/task-def.json --region "$AWS_REGION"

# ── Step 6: Create ECS Cluster ────────────────────────────────────────────────
echo "[6/7] Creating ECS cluster..."
aws ecs describe-clusters --clusters "$ECS_CLUSTER" --region "$AWS_REGION" \
  --query 'clusters[?status==`ACTIVE`].clusterName' --output text | grep -q "$ECS_CLUSTER" || \
  aws ecs create-cluster --cluster-name "$ECS_CLUSTER" --region "$AWS_REGION"

# ── Step 7: Create / Update ECS Service ───────────────────────────────────────
echo "[7/7] Deploying ECS service..."

# Get default VPC and subnets
DEFAULT_VPC=$(aws ec2 describe-vpcs --filters "Name=isDefault,Values=true" --query 'Vpcs[0].VpcId' --output text --region "$AWS_REGION")
SUBNETS=$(aws ec2 describe-subnets --filters "Name=vpc-id,Values=$DEFAULT_VPC" --query 'Subnets[*].SubnetId' --output text --region "$AWS_REGION" | tr '\t' ',')

# Create security group allowing port 8000
SG_NAME="incident-commander-sg"
SG_ID=$(aws ec2 describe-security-groups --filters "Name=group-name,Values=$SG_NAME" "Name=vpc-id,Values=$DEFAULT_VPC" \
  --query 'SecurityGroups[0].GroupId' --output text --region "$AWS_REGION" 2>/dev/null)

if [ "$SG_ID" = "None" ] || [ -z "$SG_ID" ]; then
  SG_ID=$(aws ec2 create-security-group --group-name "$SG_NAME" --description "Incident Commander" \
    --vpc-id "$DEFAULT_VPC" --query 'GroupId' --output text --region "$AWS_REGION")
  aws ec2 authorize-security-group-ingress --group-id "$SG_ID" --protocol tcp --port $CONTAINER_PORT --cidr 0.0.0.0/0 --region "$AWS_REGION"
fi

# Create or update service
SERVICE_EXISTS=$(aws ecs describe-services --cluster "$ECS_CLUSTER" --services "$ECS_SERVICE" \
  --query 'services[?status==`ACTIVE`].serviceName' --output text --region "$AWS_REGION" 2>/dev/null)

if [ -n "$SERVICE_EXISTS" ] && [ "$SERVICE_EXISTS" != "None" ]; then
  echo "Updating existing service..."
  aws ecs update-service \
    --cluster "$ECS_CLUSTER" \
    --service "$ECS_SERVICE" \
    --task-definition "$ECS_TASK_FAMILY" \
    --force-new-deployment \
    --region "$AWS_REGION"
else
  echo "Creating new service..."
  aws ecs create-service \
    --cluster "$ECS_CLUSTER" \
    --service-name "$ECS_SERVICE" \
    --task-definition "$ECS_TASK_FAMILY" \
    --desired-count 1 \
    --launch-type FARGATE \
    --network-configuration "awsvpcConfiguration={subnets=[$SUBNETS],securityGroups=[$SG_ID],assignPublicIp=ENABLED}" \
    --region "$AWS_REGION"
fi

echo ""
echo "=== Deployment Complete ==="
echo ""
echo "Service: $ECS_SERVICE"
echo "Cluster: $ECS_CLUSTER"
echo "Image:   $ECR_URI:$IMAGE_TAG"
echo ""
echo "To find the public IP:"
echo "  TASK_ARN=\$(aws ecs list-tasks --cluster $ECS_CLUSTER --service-name $ECS_SERVICE --query 'taskArns[0]' --output text --region $AWS_REGION)"
echo "  ENI=\$(aws ecs describe-tasks --cluster $ECS_CLUSTER --tasks \$TASK_ARN --query 'tasks[0].attachments[0].details[?name==\`networkInterfaceId\`].value' --output text --region $AWS_REGION)"
echo "  aws ec2 describe-network-interfaces --network-interface-ids \$ENI --query 'NetworkInterfaces[0].Association.PublicIp' --output text --region $AWS_REGION"
echo ""
echo "Then test:"
echo "  curl http://<PUBLIC_IP>:8000/health"
echo "  curl -X POST http://<PUBLIC_IP>:8000/incident -H 'Content-Type: application/json' -d '{}'"
