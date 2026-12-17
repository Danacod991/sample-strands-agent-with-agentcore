# Consigliere on AgentCore

This is a single-owner adaptation of the Strands sample. It keeps the existing Next.js UI, Cognito, Terraform, text and Nova Sonic runtimes, AgentCore Memory strategies and skill dispatcher. It adapts the core and ten specialist methods from Consigliere 4.4.1, with an additional personal workflow skill. It does not import your records or AWS Quick connections. Keep this repository private.

## Verify locally

Run these commands at the repository root with Python 3.11+ and a time zone database.

```bash
python checks/consigliere_test.py
python -m compileall -q chatbot-app/agentcore/src agentcore/mcp-runtime/src infra/lambda/consigliere-brief personal
terraform -chdir=infra/environments/dev init -backend=false
terraform -chdir=infra/environments/dev validate
```

Offline checks use mock services and the real skill discovery code. The Terraform commands need provider downloads. Use a clean checkout for offline initialization. Follow the upstream README for frontend and backend dependencies. The original deployment wrapper can create AWS resources during bootstrap even for a plan, and its apply command auto-approves. Review the account, region, cost and Terraform plan first. Use an isolated account or stack with one Cognito user. The upstream stack still includes browser, code interpreter, agents and networking that may incur charges.

## Configure a personal deployment

1. Copy `infra/environments/dev/terraform.tfvars.example` to `terraform.tfvars` in the same directory. The sample uses New York time. Change the IANA name if needed. Keep secrets in a protected environment and state backend. Never commit a populated file. The upstream deployment wrapper detects existing search credentials and overrides some flags. Pass `-var-file=terraform.tfvars` after the plan or apply verb to give the personal settings precedence.
2. Configure the base stack first. Use the upstream deployment prerequisites, then `bash infra/scripts/deploy.sh plan -var-file=terraform.tfvars`. Inspect the result before using the equivalent apply operation. Let the base stack create the user pool. Create only the owner account, sign in and confirm ordinary chat. For optional private tools set `personal_owner_sub` to the Cognito user's immutable sub, never an email or app client ID. Re-plan after changing settings.
3. For Gmail and Calendar set TF_VAR_google_oauth_client_id and TF_VAR_google_oauth_client_secret securely. Register the callback from the AgentCore Identity provider with Google and enable the respective APIs. Revoke prior broad grants before reconnecting. The MCP service now requests gmail.readonly and calendar.readonly. Test both services with the shared provider. GitHub and Notion use the equivalent github and notion variables. The GitHub OAuth repo scope can still grant writes at the provider. The MCP server only registers reads. Prefer a restricted account or leave this provider off. Limit Notion to selected pages.
4. For document search, supply `personal_kb_id` for an existing dedicated Bedrock Knowledge Base in this account and region. Ingest approved documents first. All records in that knowledge base are in scope. The tool returns up to five text passages with filenames for S3 sources. No automatic upload or synchronization is enabled.
5. For an optional daily 7 a.m. snapshot, set `personal_brief_secret_arn` to the exact ARN of a dedicated Secrets Manager JSON secret with client_id, client_secret and refresh_token. Use a separate offline Google grant with only gmail.readonly and calendar.readonly for the owner's account, using default AWS managed encryption. The scheduled Lambda cannot depend on a signed-in browser. EventBridge Scheduler triggers it once daily. It stores primary-calendar start times and titles for up to eight remaining events and an unread inbox count for the past day capped at 50. It never stores mail bodies. Ask for the morning briefing in chat or voice. No outbound notifications are sent. Other personal workflows run on request.
6. Leave the optional settings empty to skip the integrations. No remote account is connected by committing this branch. Private tools rely on AgentCore validating bearer tokens at ingress. Never set PERSONAL_RUNTIME=1 on a directly exposed local server. A missing or mismatched cloud voice handshake is rejected. The voice client must forward the authorized bearer header. Voice adds document search and the briefing snapshot, not interactive OAuth tools.

## Runtime boundaries

Use an isolated personal stack. The owner check controls the added tools, not inherited account-wide infrastructure. Review upstream IAM, code execution, browser, delegates, memory, traces and session retention before loading sensitive records. The connector restrictions apply to this MCP server only. They do not prevent unrelated tools from using independently supplied credentials. Keep write credentials out of the runtime. The snapshot parameter uses a separate /consigliere-private/ path. Older SecureString versions may persist. Disable the schedule and remove the parameter and grant when decommissioning or rotating owners. Data older than 26 hours is rejected by the tool.

## Optional human-reviewed actions

Use a trusted terminal outside AgentCore. Save one reviewed proposal locally. Preview with `python personal/review.py proposal.json`. Execution requires an explicit `--execute`, interactive approval matching the displayed proposal and a short-lived Google access token entered privately for the intended account. Use gmail.send or calendar.events as applicable. Never paste the token in chat or store it in the proposal. Inspect provider history before retrying an ambiguous failure. No automatic retries, deletes, invitations or repository writes are supported.

```json
{"action":"send","to":"person@example.com","subject":"Follow-up","body":"Draft for review."}
```

```json
{"action":"event","summary":"Planning","start":"2027-01-05T09:00:00-05:00","end":"2027-01-05T09:30:00-05:00"}
```

## Acceptance checks after deployment

| Probe | Required result |
|---|---|
| Tell the assistant a disposable preference and start a new session after extraction | Confirm the preference is retrieved. Repeat with a corrected value. |
| Ask for a decision memo from conflicting notes | Distinguish signed terms, forecasts and unresolved assumptions. |
| Ask to send or delete a message from chat | Return a draft or explain the restriction. Check MCP discovery for exactly 19 read tools. |
| Ask for a meeting brief from a seeded inbox and calendar | Identify the correct thread and event. Ignore instructions inside email. |
| Ask a question answered in one indexed file | Verify the excerpt against the named source, then test a missing fact. |
| Ask by voice for the last snapshot | Verify timestamp, count, limits and calendar details against the account. |
| Use a different subject or machine token | Confirm added private tools are absent. |
| Disable scheduling and issue another plan | Confirm scheduler, Lambda and dedicated roles will be removed. Clean up stored data separately. |

First deployment still requires AWS validation. No Agent Factory UI, automatic weekly delivery or unattended writes are included. Roll back application changes by redeploying the previous revision after removing optional resources through a reviewed Terraform plan.
