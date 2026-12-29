# Deploying SmartDesk AI to AWS

This guide has two parts:

1. **[Demo deployment](#part-1--demo-deployment-ec2--docker-compose):** a runbook for hosting the demo on
   one EC2 instance with the existing [`docker-compose.yml`](../docker-compose.yml). It costs a few
   dollars and takes about an hour to set up.
2. **[Production target](#part-2--production-target-architecture):** the architecture to use if
   SmartDesk ran for real users, and what would have to change in the code first.

Part 1 is a deliberate shortcut. It keeps the parts that matter for security: secrets in SSM, a
least-privilege instance role, no SSH, and only one port open to known IPs. It skips the parts that
matter for scale and repeatability. [Where the demo cuts corners](#where-the-demo-cuts-corners) lists
each shortcut and what replaces it in Part 2.

---

## Part 1 — Demo deployment (EC2 + Docker Compose)

### What you end up with

```
 you / instructor ──► :8501 (security group: your IPs only)
                          │
                   ┌──────┴───────────────── EC2 t3.medium (Ubuntu 24.04) ─┐
                   │  ui  (Streamlit)  ──http──►  api (FastAPI, :8000      │
                   │                               bound to 127.0.0.1)     │
                   │                     volume smartdesk-data:            │
                   │                       /data/chroma, /data/tickets.db  │
                   │  .env  (chmod 600, generated from SSM at boot)        │
                   └───────────────────────────────────────────────────────┘
                         │                 │                    │
                   SSM Parameter Store   OpenAI API        Jira Cloud
                   (/smartdesk/*)
```

### Before you start

- An AWS account, and the AWS CLI configured on your laptop (or use the console for every step).
- Pick one region and use it throughout (the examples use `us-east-1`).
- **Create credentials just for the demo**, so you can revoke them afterwards without touching your
  dev setup:
  - an OpenAI API key with a monthly spending limit on its project;
  - a Jira API token for the account that creates tickets (see
    [ADR 0001](adr/0001-jira-service-account-reporter-label.md)).
- **Real tickets:** with `TICKETING_BACKEND=jira`, every *Create ticket* in the demo creates a real
  issue in your Jira project. Use a demo project, and delete rehearsal tickets before the demo.

### Step 1 — Store the secrets in SSM Parameter Store

Store each value as a `SecureString` under `/smartdesk/`. The parameter name, after the prefix,
becomes the variable name in `.env`.

| Parameter | Type | Example value |
|---|---|---|
| `/smartdesk/OPENAI_API_KEY` | SecureString | `sk-...` |
| `/smartdesk/JIRA_API_TOKEN` | SecureString | `ATATT...` |
| `/smartdesk/JIRA_EMAIL` | SecureString | the Jira account's email |
| `/smartdesk/JIRA_BASE_URL` | String | `https://your-site.atlassian.net` |
| `/smartdesk/JIRA_PROJECT_KEY` | String | `SD` |
| `/smartdesk/TICKETING_BACKEND` | String | `jira` |

The console (*Systems Manager → Parameter Store → Create parameter*) is the safest way to enter
the secrets, since nothing lands in your shell history. From the CLI, read the value without
echoing it:

```bash
read -rs VALUE && aws ssm put-parameter --region us-east-1 \
  --name /smartdesk/OPENAI_API_KEY --type SecureString --value "$VALUE" && unset VALUE
```

Standard-tier parameters are free. The default `aws/ssm` KMS key encrypts them.

> **Never** commit `.env`, paste secrets into user data, or bake them into the image. `.env` is in
> both [`.gitignore`](../.gitignore) and [`.dockerignore`](../.dockerignore).

### Step 2 — Create the instance role

Create an IAM role for EC2 named `smartdesk-demo-ec2`. Attach:

1. the AWS managed policy **`AmazonSSMManagedInstanceCore`**, which lets you open a shell through
   Session Manager, so there is no SSH key and no port 22;
2. this inline policy, which lets the instance read **only** `/smartdesk/*` and write its own logs
   (replace `ACCOUNT_ID` and the region):

```json
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Sid": "ReadSmartDeskParameters",
      "Effect": "Allow",
      "Action": ["ssm:GetParametersByPath", "ssm:GetParameters", "ssm:GetParameter"],
      "Resource": [
        "arn:aws:ssm:us-east-1:ACCOUNT_ID:parameter/smartdesk",
        "arn:aws:ssm:us-east-1:ACCOUNT_ID:parameter/smartdesk/*"
      ]
    },
    {
      "Sid": "ShipContainerLogs",
      "Effect": "Allow",
      "Action": ["logs:CreateLogGroup", "logs:CreateLogStream", "logs:PutLogEvents"],
      "Resource": "arn:aws:logs:us-east-1:ACCOUNT_ID:log-group:/smartdesk/*"
    }
  ]
}
```

No `kms:Decrypt` statement is needed while the parameters use the AWS managed `aws/ssm` key. If
you switch to a customer-managed key, add `kms:Decrypt` on that key.

### Step 3 — Create the security group

Create a security group named `smartdesk-demo-sg`:

- **Inbound:** TCP **8501** from *your* IP (`x.x.x.x/32`), plus the instructor's IP if you know it.
  If you add Caddy ([Step 7](#step-7--optional-https-and-a-password-with-caddy)), open 80 and 443
  instead and close 8501.
- **No** inbound 22 (Session Manager doesn't need it) and **no** 8000. The API is reachable only
  from the UI container.
- **Outbound:** allow all (OpenAI, Jira, SSM, package mirrors).

### Step 4 — Launch the instance

- **AMI:** Ubuntu Server 24.04 LTS. Its packages include Docker and Compose v2.24 or newer,
  and the SSM agent is preinstalled.
- **Type:** `t3.medium` (2 vCPU, 4 GB). ChromaDB and Streamlit together are tight on 2 GB.
- **Storage:** 30 GB gp3, **encrypted**. The image is about 1.7 GB, and Docker needs room to build.
  Encryption protects `.env` and the ticket map at rest. Turn on *EC2 → Settings → EBS encryption
  by default* once, and every new volume is encrypted.
- **IAM instance profile:** `smartdesk-demo-ec2`. **Security group:** `smartdesk-demo-sg`.
  **Key pair:** none.
- **Metadata:** require IMDSv2 (the default for new instances).
- **Elastic IP:** allocate one and associate it, so the URL stays the same between the rehearsal
  and the demo.

**User data** (optional; it installs the tools on first boot, so you can skip Step 5's first block):

```bash
#!/bin/bash
set -euxo pipefail
apt-get update
apt-get install -y docker.io docker-compose-v2 git jq
snap install aws-cli --classic
usermod -aG docker ubuntu
systemctl enable --now docker
```

### Step 5 — Install the app and generate `.env`

Connect with *EC2 → Connect → Session Manager*, then:

```bash
sudo -iu ubuntu

# Skip if you used the user data above
sudo apt-get update && sudo apt-get install -y docker.io docker-compose-v2 git jq
sudo snap install aws-cli --classic
sudo usermod -aG docker ubuntu && exit   # log out and back in so the docker group applies

git clone https://github.com/vikramchinnam/smart-desk-ai.git
cd smart-desk-ai
git checkout master
```

Save this script as `~/smart-desk-ai/write-env.sh`. It turns every `/smartdesk/*` parameter into a
line of `.env`:

```bash
#!/bin/bash
# Write .env from SSM Parameter Store: /smartdesk/NAME -> NAME=value. Owner-readable only.
set -euo pipefail
REGION="${AWS_REGION:-us-east-1}"
umask 077
aws ssm get-parameters-by-path --region "$REGION" --path /smartdesk \
    --with-decryption --output json \
  | jq -r '.Parameters[] | "\(.Name | ltrimstr("/smartdesk/"))=\(.Value)"' > .env.tmp
mv .env.tmp .env
echo "wrote $(wc -l < .env) variables to .env (values not shown)"
```

```bash
chmod +x write-env.sh && ./write-env.sh
ls -l .env            # expect -rw------- ubuntu ubuntu
```

Rerun `./write-env.sh` and restart (`docker compose up -d`) whenever you rotate a secret.

### Step 6 — Add the AWS override and start

Create `~/smart-desk-ai/docker-compose.aws.yml`. It changes the base compose file in two ways: it
binds the API to localhost only, it restarts both containers when the instance boots, and it sends
both containers' logs to CloudWatch, so you can read them from the console if something breaks
mid-demo.

```yaml
# AWS demo overrides: the API is reachable only on the host; logs go to CloudWatch;
# both containers come back by themselves when the instance is started again.
services:
  api:
    restart: unless-stopped
    ports: !override
      - "127.0.0.1:8000:8000"
    logging:
      driver: awslogs
      options:
        awslogs-region: us-east-1
        awslogs-group: /smartdesk/demo
        awslogs-create-group: "true"
        tag: api
  ui:
    restart: unless-stopped
    logging:
      driver: awslogs
      options:
        awslogs-region: us-east-1
        awslogs-group: /smartdesk/demo
        awslogs-create-group: "true"
        tag: ui
```

Start the stack and check it:

```bash
docker compose -f docker-compose.yml -f docker-compose.aws.yml up -d --build
docker compose ps                                  # api becomes "healthy" after first-boot ingest
curl -s localhost:8000/health                      # from the instance itself
docker compose exec api smartdesk check            # expect: OK — configuration valid (..., ticketing=jira)
```

The first boot takes a minute or two: the entrypoint builds the Chroma index from `kb/` into the
`smartdesk-data` volume, which needs the OpenAI key. Later boots reuse the index.

Open **`http://<elastic-ip>:8501`** from your laptop.

> Tip: to save typing, add `COMPOSE_FILE=docker-compose.yml:docker-compose.aws.yml` to your shell
> profile on the instance. Don't put it in `.env`, because `write-env.sh` overwrites that file.

### Step 7 — (Optional) HTTPS and a password with Caddy

The UI has **no sign-in**. Anyone who can reach it can spend your OpenAI credits and create Jira
tickets. The IP allowlist from Step 3 is enough for a demo with known attendees. If you need to
share a link more widely, put [Caddy](https://caddyserver.com) in front. It gets a certificate
automatically (you need a domain or subdomain with an A record pointing at the Elastic IP), adds
basic auth, and proxies Streamlit's websockets without extra configuration.

1. Generate a password hash:
   `docker run --rm caddy:2 caddy hash-password --plaintext 'choose-a-password'`.
2. Create `Caddyfile`:

   ```
   demo.example.com {
       basic_auth {
           demo <paste-the-hash>
       }
       reverse_proxy ui:8501
   }
   ```

3. Add a `caddy` service to `docker-compose.aws.yml`, and bind the UI to localhost:

   ```yaml
     ui:
       ports: !override
         - "127.0.0.1:8501:8501"
     caddy:
       image: caddy:2
       ports: ["80:80", "443:443"]
       volumes:
         - ./Caddyfile:/etc/caddy/Caddyfile:ro
         - caddy-data:/data
       depends_on: [ui]
   volumes:
     caddy-data:
   ```

4. In the security group, open 80 and 443 (80 is used for the certificate challenge) and close 8501.

### Step 8 — Rehearse, then stop

The day before the demo:

1. Run [`docs/DEMO_VIDEO_SCRIPT.md`](DEMO_VIDEO_SCRIPT.md) end to end against the AWS URL: KB
   answer with a citation, refusal → ticket form → *Create ticket* in Jira, ticket status card,
   adding a comment.
2. Check CloudWatch → Log groups → `/smartdesk/demo` for errors.
3. Delete the rehearsal tickets in Jira.
4. **Stop** the instance (don't terminate it). The volume, index, `.env` and Elastic IP survive,
   and you pay only for storage while it's stopped.

### Step 9 — On demo day

1. Start the instance **about 15 minutes early**. The `restart: unless-stopped` policy brings both
   containers back when Docker starts; the index is reused, so the API is healthy within seconds.
2. Check `curl -s localhost:8000/health` on the instance, and load the UI from your laptop.
3. Start a **fresh chat** right before you present. Sessions expire after `SESSION_TTL_SECONDS`
   (default 3600), and an expired session in an old tab looks like a bug.
4. Have the fallback ready:
   [`demo-video/smartdesk-demo-captioned.mp4`](../demo-video/smartdesk-demo-captioned.mp4).

### Step 10 — Tear down

- Terminate the instance and **release the Elastic IP**. AWS bills every public IPv4 address you
  hold, attached or not.
- Delete the `/smartdesk/demo` log group and the `/smartdesk/*` parameters.
- **Revoke** the demo OpenAI key and Jira API token.
- Delete the IAM role and the security group if you won't reuse them.

### Cost

| Item | Rate | Rehearsal plus demo (about 10 hours running) |
|---|---|---|
| t3.medium | about $0.042 per hour | about $0.42 |
| 30 GB gp3 | about $2.40 per month, prorated | under $1 for a week |
| Elastic IP | about $0.005 per hour, attached or not | about $1 for a week |
| SSM standard parameters, CloudWatch Logs | free tier / pennies | about $0 |
| OpenAI (gpt-4o-mini, embeddings) | per request | well under $1 |

Prices are approximate us-east-1 on-demand rates. Check the AWS pricing pages for your region.

### Troubleshooting

| Symptom | Likely cause | Fix |
|---|---|---|
| `api` never becomes healthy | Ingest failed: missing or invalid OpenAI key | `docker compose logs api`, check `.env` has `OPENAI_API_KEY`, rerun `write-env.sh` |
| `write-env.sh` fails with `AccessDenied` | Role or region mismatch | Check the instance profile is attached and the ARNs in the policy match the region |
| Browser can't connect | Security group or IP changed | Check your current public IP is in the inbound rule for 8501 |
| UI loads but every answer errors | API unreachable from the UI | `docker compose ps`; the UI uses `SMARTDESK_API_URL=http://api:8000` on the compose network |
| Tickets go to the fake backend | `TICKETING_BACKEND` not set | Add `/smartdesk/TICKETING_BACKEND=jira`, rerun `write-env.sh`, `docker compose up -d` |
| `ports: !override` rejected | Compose older than v2.24.4 | `docker compose version`; upgrade, or edit the ports in `docker-compose.yml` on the instance |

---

## Part 2 — Production target architecture

This is the shape SmartDesk would take if it served real employees. It isn't built. It records
the design choices and the code changes they depend on.

### Architecture

```
 employees ──► Route 53 ──► ALB (HTTPS, ACM cert)
                             │  listener rule: authenticate-oidc (Cognito / company SSO)
                             ▼
              ┌──────── ECS Fargate (private subnets, 2+ AZs) ─────────┐
              │   ui service (Streamlit)   ──►   api service (FastAPI)  │
              └───────────────────────────────────┬─────────────────────┘
                     │ secrets injected at start  │ state
                     ▼                            ▼
              Secrets Manager / SSM      vector store (pgvector on RDS / OpenSearch)
                                         ticket map + sessions (RDS Postgres / DynamoDB)
                                         answer cache (ElastiCache Redis)
                     │ egress via NAT gateway
                     ▼
              OpenAI API, Jira Cloud

 GitHub Actions ──(OIDC, no stored AWS keys)──► ECR image ──► ECS rolling deploy
 Terraform / CDK defines all of the above.  CloudWatch logs, metrics and alarms.
```

### Design choices

| Concern | Choice | Why |
|---|---|---|
| Compute | **ECS Fargate**, one service per role, from the same image | No servers to patch; health-checked restarts; scale per role |
| Image | Built once in CI and pushed to **ECR** with image scanning | The image you tested is the image you run; nothing is built on a server |
| Secrets | **Secrets Manager** (or SSM) referenced in the task definition's `secrets` | Injected as environment variables when the container starts; never on disk or in the image; rotation without a redeploy of config |
| Ingress | **ALB** with an **ACM** certificate; HTTP redirects to HTTPS | Managed TLS; the ALB supports websockets, which Streamlit needs |
| Sign-in | ALB `authenticate-oidc` with **Cognito** or the company IdP | Only employees reach the UI. It also gives a verified identity that could replace the typed email (see below) |
| Network | Tasks in **private subnets**; NAT gateway for egress; the API reachable only from the UI's security group | Nothing but the ALB is public |
| Vector store | **pgvector on RDS** or **OpenSearch**, ingested by a one-off ECS task | Local Chroma files can't be shared by several tasks |
| Ticket map, sessions | **RDS Postgres** or **DynamoDB** | Shared, durable state; SQLite on shared file storage locks badly |
| Answer cache | **ElastiCache (Redis)** | One cache for all API tasks instead of one per process |
| Infrastructure | **Terraform** or **CDK** in the repo | Reviewable, repeatable, and easy to tear down |
| CI/CD | **GitHub Actions** assuming an AWS role via **OIDC** | No long-lived AWS keys in GitHub; deploy on merge to `master` |
| Observability | CloudWatch Logs and Container Insights; alarms on 5xx rate, latency, OpenAI and Jira failure rates | The existing trace events (counts and ids, never message text) can become metrics directly |
| Cost control | OpenAI project budget; AWS Budgets alert; Fargate scale-to-minimum out of hours | An LLM app's main cost risk is usage, not compute |

### Code changes needed first

The architecture above runs **more than one API task**. Today the backend assumes **one process**
(see the README's note on the session registry and spec §3):

1. **Sessions are in-process.** Each `Conversation` lives in the API process's memory, keyed by
   session id. With two tasks, a request that lands on the other task loses the in-flight ticket
   draft. Short-term fix: ALB **sticky sessions** on the API target group, which only works if the
   API is behind the ALB. The real fix: serialise session state to a shared store (Redis or
   DynamoDB) with the same TTL and cap.
2. **The answer cache is in-process.** Move it to Redis, or accept one cache per task.
3. **The ticket map is SQLite** (`TICKET_MAP_PATH`). Move it to Postgres or DynamoDB behind the
   existing store interface.
4. **Chroma runs embedded** (`CHROMA_PATH`). Move to a shared vector store behind the existing
   retriever interface, and run ingest as a separate job instead of in the entrypoint.
5. **Identity is a typed email.** With SSO in front, take the reporter's email from the verified
   OIDC claims the ALB forwards (`x-amzn-oidc-data`) instead of asking for it. That closes the gap
   where anyone can check anyone's tickets by typing their email.
6. **PII sent to the LLM.** The planned Presidio redaction layer should ship before real employee
   data flows through OpenAI.

### Where the demo cuts corners

| Demo (Part 1) | Production (Part 2) | Risk accepted for the demo |
|---|---|---|
| `.env` file on disk, generated from SSM | Secrets injected at container start | Plaintext on an encrypted, single-user volume for a few days |
| Image built on the instance | Image built in CI, pulled from ECR | The build could differ from what you tested locally |
| Console or CLI steps | Terraform or CDK | Setup isn't reproducible by someone else |
| IP allowlist, optional basic auth | ALB + ACM + SSO | Anyone at an allowed IP can use it |
| One instance, one process | Fargate across 2+ AZs | Downtime if the instance fails; mitigated by the recorded video |
| Chroma + SQLite on a local volume | Managed vector store and database | Data is rebuilt from `kb/`; tickets live in Jira anyway |
| `awslogs` only, no alarms | CloudWatch metrics and alarms | You're watching the demo live |
