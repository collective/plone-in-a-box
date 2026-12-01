#!/bin/bash
# One-time setup, in AWS CloudShell (Plone Foundation account, us-east-1), so the
# daily usage counts can count Launch Stack uses:
#
#   1. a private bucket, plone-in-a-box-template-logs, that keeps S3's access logs
#      of the template bucket for 60 days;
#   2. access logging on plone-in-a-box-templates, into that bucket, by day;
#   3. a role, piab-usage-logs, that only tkimnguyen/plone-in-a-box's jobs on main
#      can use (GitHub's OpenID Connect token, no AWS keys), and that can only read
#      those logs.
#
# Run it again any time: each step leaves what's already right as it is. It prints
# the role's ARN at the end, for the repository variable AWS_USAGE_LOGS_ROLE_ARN.
#
# The logs hold the IP addresses of whoever fetched a template; the counts job
# keeps only counts per day, and the logs are deleted after 60 days.
set -euo pipefail
REGION=us-east-1
TEMPLATES=plone-in-a-box-templates
LOGS=plone-in-a-box-template-logs
PREFIX=template-access/
ROLE=piab-usage-logs
REPO=tkimnguyen/plone-in-a-box
OIDC=token.actions.githubusercontent.com

ACCOUNT=$(aws sts get-caller-identity --query Account --output text)
echo "Account $ACCOUNT, region $REGION"

# 1. The logs bucket: private, owned by the account, logs deleted after 60 days.
if aws s3api head-bucket --bucket "$LOGS" 2>/dev/null; then
  echo "Bucket $LOGS is there"
else
  aws s3api create-bucket --bucket "$LOGS" --region "$REGION" >/dev/null
  echo "Created bucket $LOGS"
fi
aws s3api put-public-access-block --bucket "$LOGS" --public-access-block-configuration \
  BlockPublicAcls=true,IgnorePublicAcls=true,BlockPublicPolicy=true,RestrictPublicBuckets=true
aws s3api put-bucket-ownership-controls --bucket "$LOGS" \
  --ownership-controls 'Rules=[{ObjectOwnership=BucketOwnerEnforced}]'
aws s3api put-bucket-lifecycle-configuration --bucket "$LOGS" --lifecycle-configuration '{
  "Rules": [{"ID": "delete-after-60-days", "Status": "Enabled", "Filter": {"Prefix": ""},
             "Expiration": {"Days": 60}}]}'
aws s3api put-bucket-policy --bucket "$LOGS" --policy "{
  \"Version\": \"2012-10-17\",
  \"Statement\": [{
    \"Sid\": \"S3ServerAccessLogs\",
    \"Effect\": \"Allow\",
    \"Principal\": {\"Service\": \"logging.s3.amazonaws.com\"},
    \"Action\": \"s3:PutObject\",
    \"Resource\": \"arn:aws:s3:::$LOGS/$PREFIX*\",
    \"Condition\": {
      \"ArnLike\": {\"aws:SourceArn\": \"arn:aws:s3:::$TEMPLATES\"},
      \"StringEquals\": {\"aws:SourceAccount\": \"$ACCOUNT\"}
    }
  }]
}"
echo "Bucket $LOGS: private, logs deleted after 60 days, S3 may write the template bucket's logs"

# 2. Access logging on the template bucket, in folders by day.
aws s3api put-bucket-logging --bucket "$TEMPLATES" --bucket-logging-status "{
  \"LoggingEnabled\": {
    \"TargetBucket\": \"$LOGS\",
    \"TargetPrefix\": \"$PREFIX\",
    \"TargetObjectKeyFormat\": {\"PartitionedPrefix\": {\"PartitionDateSource\": \"EventTime\"}}
  }
}"
echo "Access logging is on for $TEMPLATES (the first logs arrive within a few hours)"

# 3. The role for the counts job.
if ! aws iam list-open-id-connect-providers --query 'OpenIDConnectProviderList[].Arn' --output text | grep -q "$OIDC"; then
  echo "GitHub's identity provider ($OIDC) isn't set up in this account: see RELEASING.md, \"One-time setup of the template upload\", step 1" >&2
  exit 1
fi
TRUST="{
  \"Version\": \"2012-10-17\",
  \"Statement\": [{
    \"Effect\": \"Allow\",
    \"Principal\": {\"Federated\": \"arn:aws:iam::$ACCOUNT:oidc-provider/$OIDC\"},
    \"Action\": \"sts:AssumeRoleWithWebIdentity\",
    \"Condition\": {
      \"StringEquals\": {\"$OIDC:aud\": \"sts.amazonaws.com\", \"$OIDC:sub\": \"repo:$REPO:ref:refs/heads/main\"}
    }
  }]
}"
if aws iam get-role --role-name "$ROLE" >/dev/null 2>&1; then
  aws iam update-assume-role-policy --role-name "$ROLE" --policy-document "$TRUST"
  echo "Role $ROLE is there"
else
  aws iam create-role --role-name "$ROLE" --assume-role-policy-document "$TRUST" \
    --description "Plone in a Box usage counts: read the template bucket's access logs" >/dev/null
  echo "Created role $ROLE"
fi
aws iam put-role-policy --role-name "$ROLE" --policy-name read-template-logs --policy-document "{
  \"Version\": \"2012-10-17\",
  \"Statement\": [
    {\"Effect\": \"Allow\", \"Action\": \"s3:ListBucket\", \"Resource\": \"arn:aws:s3:::$LOGS\",
     \"Condition\": {\"StringLike\": {\"s3:prefix\": \"$PREFIX*\"}}},
    {\"Effect\": \"Allow\", \"Action\": \"s3:GetObject\", \"Resource\": \"arn:aws:s3:::$LOGS/$PREFIX*\"}
  ]
}"
echo
echo "Done. The role's ARN, for the repository variable AWS_USAGE_LOGS_ROLE_ARN:"
aws iam get-role --role-name "$ROLE" --query Role.Arn --output text
