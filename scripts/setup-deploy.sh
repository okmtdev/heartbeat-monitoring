#!/usr/bin/env bash
# GitHub Actions からデプロイできるように、AWS 側の準備を 1 回だけ行う。
# 必要なのは AWS CLI だけなので、ブラウザの AWS CloudShell でも動く。
set -euo pipefail

repository=${1:-}
if [[ ! $repository =~ ^[A-Za-z0-9-]+/[A-Za-z0-9._-]+$ ]]; then
  echo "使い方: scripts/setup-deploy.sh <GitHubのユーザー名>/<リポジトリ名>" >&2
  exit 2
fi

region=${HEARTBEAT_REGION:-ap-northeast-1}
export AWS_REGION=$region AWS_DEFAULT_REGION=$region AWS_PAGER=""
stack=heartbeat-deploy-setup
folder=$(cd "$(dirname "$0")" && pwd)

account=$(aws sts get-caller-identity --query Account --output text)
echo "AWSアカウント $account の $region に、$repository からデプロイするための準備をします。"

stack_status() {
  aws cloudformation describe-stacks --stack-name "$stack" --query 'Stacks[0].StackStatus' --output text 2>/dev/null || true
}

status=$(stack_status)
if [[ $status == ROLLBACK_COMPLETE ]]; then
  echo "前回の準備が途中で失敗しているため、消してからやり直します。"
  aws cloudformation delete-stack --stack-name "$stack"
  aws cloudformation wait stack-delete-complete --stack-name "$stack"
  status=""
fi

parameters=("Repository=$repository")
# GitHub の ID プロバイダーは、アカウントに 1 つしか作れない。ほかの用途ですでにあれば、それを使う。
# 2 回目以降の実行では、前回の指定がそのまま引き継がれる。
if [[ -z $status ]]; then
  providers=$(aws iam list-open-id-connect-providers --query 'OpenIDConnectProviderList[].Arn' --output text)
  if [[ $providers == *oidc-provider/token.actions.githubusercontent.com* ]]; then
    parameters+=("CreateOidcProvider=false")
  fi
fi

aws cloudformation deploy --stack-name "$stack" --template-file "$folder/setup-deploy.yaml" \
  --capabilities CAPABILITY_NAMED_IAM --no-fail-on-empty-changeset --parameter-overrides "${parameters[@]}"

role=$(aws cloudformation describe-stacks --stack-name "$stack" \
  --query "Stacks[0].Outputs[?OutputKey=='RoleArn'].OutputValue" --output text)

cat <<TEXT

AWS側の準備ができました。次に、GitHubで3つの値を設定してください。

シークレット  https://github.com/$repository/settings/secrets/actions
  AWS_ROLE_ARN       $role
  TERRAFORM_TFVARS   terraform/terraform.tfvars.example を書き換えたもの（ファイルの中身をそのまま貼り付け）

変数  https://github.com/$repository/settings/variables/actions
  HEARTBEAT_REGION   $region

設定したら、GitHubの Actions → CI → Run workflow でデプロイが始まります。
次からは、main に変更が入るたびに自動でデプロイされます。
TEXT
