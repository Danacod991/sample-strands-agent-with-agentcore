variable "personal_owner_sub" {
  type    = string
  default = ""
}

variable "personal_kb_id" {
  type    = string
  default = ""
  validation {
    condition     = var.personal_kb_id == "" || can(regex("^[A-Za-z0-9]{10}$", var.personal_kb_id))
    error_message = "Use a dedicated 10-character Bedrock knowledge base ID."
  }
}

variable "personal_brief_secret_arn" {
  type    = string
  default = ""
  validation {
    condition     = var.personal_brief_secret_arn == "" || can(regex("^arn:aws:secretsmanager:[a-z0-9-]+:[0-9]{12}:secret:[a-zA-Z0-9/_+=.@-]+$", var.personal_brief_secret_arn))
    error_message = "Supply the exact Secrets Manager ARN for the read-only briefing grant."
  }
}

variable "personal_timezone" {
  type    = string
  default = "America/New_York"
}

locals {
  brief_enabled   = var.personal_owner_sub != "" && var.personal_brief_secret_arn != ""
  brief_name      = "${var.project_name}-${var.environment}-morning"
  brief_parameter = "/consigliere-private/${var.project_name}/${var.environment}/${sha256(var.personal_owner_sub)}/brief"
  brief_arn       = "arn:aws:ssm:${var.aws_region}:${local.account_id}:parameter${local.brief_parameter}"
}

resource "aws_iam_role_policy" "personal_reads" {
  count = var.personal_owner_sub != "" && (local.brief_enabled || var.personal_kb_id != "") ? 1 : 0
  role  = basename(module.runtime_orchestrator.execution_role_arn)
  name  = "consigliere-private-reads"
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = concat(
      var.personal_kb_id == "" ? [] : [{
        Effect = "Allow", Action = "bedrock:Retrieve"
        Resource = "arn:aws:bedrock:${var.aws_region}:${local.account_id}:knowledge-base/${var.personal_kb_id}"
      }],
      local.brief_enabled ? [{ Effect = "Allow", Action = "ssm:GetParameter", Resource = local.brief_arn }] : []
    )
  })
}

data "archive_file" "morning" {
  count       = local.brief_enabled ? 1 : 0
  type        = "zip"
  source_file = "${local.root_dir}/infra/lambda/consigliere-brief/brief.py"
  output_path = "${path.root}/.terraform/consigliere-brief.zip"
}

resource "aws_iam_role" "morning" {
  for_each = local.brief_enabled ? toset(["lambda", "scheduler"]) : toset([])
  name     = "${local.brief_name}-${each.key}"
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect = "Allow", Action = "sts:AssumeRole"
      Principal = { Service = "${each.key}.amazonaws.com" }
    }]
  })
}

resource "aws_iam_role_policy" "morning_collect" {
  count = local.brief_enabled ? 1 : 0
  role  = aws_iam_role.morning["lambda"].id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      { Effect = "Allow", Action = "secretsmanager:GetSecretValue", Resource = var.personal_brief_secret_arn },
      { Effect = "Allow", Action = "ssm:PutParameter", Resource = local.brief_arn }
    ]
  })
}

resource "aws_lambda_function" "morning" {
  count            = local.brief_enabled ? 1 : 0
  function_name    = local.brief_name
  filename         = data.archive_file.morning[0].output_path
  source_code_hash = data.archive_file.morning[0].output_base64sha256
  runtime          = "python3.12"
  handler          = "brief.handler"
  role             = aws_iam_role.morning["lambda"].arn
  timeout          = 60
  environment {
    variables = {
      TIME_ZONE  = var.personal_timezone
      SECRET_ARN = var.personal_brief_secret_arn
      PARAMETER  = local.brief_parameter
    }
  }
}

resource "aws_iam_role_policy" "morning_invoke" {
  count = local.brief_enabled ? 1 : 0
  role  = aws_iam_role.morning["scheduler"].id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect = "Allow", Action = "lambda:InvokeFunction", Resource = aws_lambda_function.morning[0].arn
    }]
  })
}

resource "aws_scheduler_schedule" "morning" {
  count                        = local.brief_enabled ? 1 : 0
  name                         = local.brief_name
  schedule_expression          = "cron(0 7 * * ? *)"
  schedule_expression_timezone = var.personal_timezone
  depends_on                   = [aws_iam_role_policy.morning_invoke, aws_iam_role_policy.morning_collect]
  flexible_time_window {
    mode = "OFF"
  }
  target {
    arn      = aws_lambda_function.morning[0].arn
    role_arn = aws_iam_role.morning["scheduler"].arn
    input    = "{}"
  }
}
