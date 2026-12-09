# ---------------------------------------------------------------------------
# Teammate IAM (least privilege). Users themselves stay console-created;
# Terraform owns the inline operator policies so grants are reviewable.
# ---------------------------------------------------------------------------

data "aws_iam_user" "renuka" {
  user_name = "homeai-renuka"
}

# Observe + scale + rolling refresh for C3 deploys (API then worker).
# No Destroy*, no IAM admin, no unrestricted EC2 terminate outside ASG refresh.
data "aws_iam_policy_document" "renuka_observe_scale" {
  statement {
    sid = "Observe"
    actions = [
      "cloudwatch:GetMetricData",
      "cloudwatch:GetMetricStatistics",
      "cloudwatch:ListMetrics",
      "logs:Describe*",
      "logs:Get*",
      "logs:FilterLogEvents",
      "ec2:Describe*",
      "autoscaling:Describe*",
      "elasticloadbalancing:Describe*",
      "ecr:GetAuthorizationToken",
      "ecr:BatchGetImage",
      "ecr:GetDownloadUrlForLayer",
      "ecr:Describe*",
      "ecr:ListImages",
      "ecr:BatchCheckLayerAvailability",
    ]
    resources = ["*"]
  }

  statement {
    sid = "ScaleAndRefresh"
    actions = [
      "autoscaling:SetDesiredCapacity",
      "autoscaling:UpdateAutoScalingGroup",
      "autoscaling:StartInstanceRefresh",
      "autoscaling:CancelInstanceRefresh",
      "autoscaling:RollbackInstanceRefresh",
    ]
    resources = [
      "arn:aws:autoscaling:${var.aws_region}:${local.account_id}:autoScalingGroup:*:autoScalingGroupName/homeai-prod-api",
      "arn:aws:autoscaling:${var.aws_region}:${local.account_id}:autoScalingGroup:*:autoScalingGroupName/homeai-prod-worker",
    ]
  }
}

resource "aws_iam_user_policy" "renuka_observe_scale" {
  name   = "homeai-observe-scale"
  user   = data.aws_iam_user.renuka.user_name
  policy = data.aws_iam_policy_document.renuka_observe_scale.json
}
