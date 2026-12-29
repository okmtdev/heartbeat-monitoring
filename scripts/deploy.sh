#!/usr/bin/env bash
# setup-deploy.sh が作った S3 に状態を置いて、Terraform を実行する。
# GitHub Actions が使うほか、手元から同じ環境を操作するときにも使える。
set -euo pipefail

command=${1:-apply}
if [[ $command != apply && $command != destroy ]]; then
  echo "使い方: scripts/deploy.sh [apply|destroy]" >&2
  exit 2
fi

region=${HEARTBEAT_REGION:-ap-northeast-1}
export AWS_REGION=$region AWS_DEFAULT_REGION=$region AWS_PAGER="" TF_IN_AUTOMATION=1
cd "$(dirname "$0")/../terraform"

if [[ ! -s terraform.tfvars ]]; then
  echo "エラー: terraform/terraform.tfvars がありません。terraform.tfvars.example をもとに作ってください。" >&2
  exit 1
fi

account=$(aws sts get-caller-identity --query Account --output text)

echo 'terraform {
  backend "s3" {}
}' >backend.tf
backend=(
  -backend-config="bucket=heartbeat-tfstate-$account-$region"
  -backend-config="key=terraform.tfstate"
  -backend-config="region=$region"
  -backend-config="encrypt=true"
  -backend-config="use_lockfile=true"
)
settings=(-var "region=$region" -var "name=heartbeat")

# 手元だけで apply したことがあるなら、その記録を S3 に移してから続ける。
# 移さずに進めると、すでにあるものをもう一度作ろうとして失敗する。
if [[ -s terraform.tfstate ]]; then
  terraform init -migrate-state "${backend[@]}"
else
  terraform init -input=false -reconfigure "${backend[@]}" >/dev/null
fi

if [[ ${GITHUB_ACTIONS:-} != true ]]; then
  exec terraform "$command" "${settings[@]}"
fi

# ---- ここから先は GitHub Actions 用。公開リポジトリのログは誰でも見られるため、
#      設定ファイルに書かれたメールアドレスと URL を伏せ字にし、値を含む詳しい差分は出さない。

[[ $command == apply ]] || { echo "GitHub Actions からは削除できません。手元で実行してください。" >&2; exit 1; }

(grep -oE '"[^"]+"' terraform.tfvars || true) | tr -d '"' | { grep -E '@|://' || true; } | while read -r value; do
  echo "::add-mask::$value"
  echo "::add-mask::$(tr '[:upper:]' '[:lower:]' <<<"$value")"
done

work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT

show_error() {
  echo "::error::Terraformが失敗しました。下のメッセージを確認してください。"
  sed -n '/Error:/,$p' "$1"
  exit 1
}

terraform plan -input=false -no-color "${settings[@]}" -out="$work/plan" >"$work/plan.log" 2>&1 || show_error "$work/plan.log"
grep -E '^  # aws_.+ (will|must) be |^Plan:|^No changes' "$work/plan.log" || true

terraform apply -input=false -no-color "$work/plan" >"$work/apply.log" 2>&1 || show_error "$work/apply.log"
grep -E '^Apply complete' "$work/apply.log"
