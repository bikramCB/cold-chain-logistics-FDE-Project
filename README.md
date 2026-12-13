# Cold-chain dispatch console

Streamlit console for cold-chain dispatch. A push to `main` deploys it to one GCP VM. The SQL Server VM and the nightly judge job are not part of this pipeline.

## Pipeline

Workflow: [`.github/workflows/deploy.yml`](.github/workflows/deploy.yml)

| | |
| --- | --- |
| Name | Deploy Streamlit to GCP |
| Runs on | Every push to `main`, or **Actions → Deploy Streamlit to GCP → Run workflow** |
| Target | Compute Engine VM `fde-ai-cold-chain-logistics`, zone `asia-south1-c` |
| Project | `project-a8f5b200-d874-4d72-b89` |
| App path on the VM | `/home/bikimj03/cold-chain-logistics-FDE-Project` |
| Service | systemd unit `streamlit`, port 8501 |

GitHub authenticates to Google with Workload Identity Federation. No SSH private key is stored in GitHub. The job then opens an Identity-Aware Proxy SSH session as `bikimj03` and does four things:

1. Refuses to continue if `.env` or `venv/bin/streamlit` is missing.
2. Fast-forwards `main` from this repository. Local commits on the VM make the job fail.
3. Runs `pip install -r requirements.txt` only when that file changed.
4. Restarts `streamlit` and waits until `http://127.0.0.1:8501/_stcore/health` returns ok.

A second deploy waits until the one already running has finished.

## Repository secrets

Settings → Secrets and variables → Actions → Repository secrets. Environment secrets are not read by this workflow.

| Secret | Purpose |
| --- | --- |
| `GCP_WORKLOAD_IDENTITY_PROVIDER` | Workload Identity provider that accepts tokens from this repo on `main` |
| `GCP_DEPLOY_SERVICE_ACCOUNT` | Service account the job impersonates, `github-deploy@project-a8f5b200-d874-4d72-b89.iam.gserviceaccount.com` |

The provider only accepts tokens whose repository is `bikramCB/cold-chain-logistics-FDE-Project` and whose ref is `refs/heads/main`.

## What the VM must already have

- The repo cloned on `main`, with a clean working tree.
- A virtualenv at `venv/` and the ODBC Driver 18 for SQL Server.
- `.env` in the app directory. It is gitignored. The pipeline never writes it. `SQL_SERVER_HOST` must be an address this VM can reach. The SQL VM's private address is `10.128.0.2`.
- Passwordless `sudo` for `systemctl`, so the job can restart the service.
- The `streamlit` network tag and firewall rule `allow-ssh-iap-streamlit`, which allows TCP 22 only from Google's Identity-Aware Proxy range `35.235.240.0/20`.

## When a tool fails

A failed tool still returns a sentence that starts with `error:`. The chat keeps going. The dispatcher sees an answer card. The error text is under **Show the checks behind this answer**. The plain-language walk-through, including what the screen shows when one tool or a pair of tools is down, is in [docs/instrutions.md](docs/instrutions.md) under Phase 3, "When a tool fails".

- Only weather tries again: once, after 0.4 seconds, and only for a timeout, a dropped connection, or HTTP 500. The shipment database and the rule book do not try again.
- Each tool may run twice per question. The third call of that tool stops. The other tools still have their own two calls.
- Three connection failures of one tool in 60 seconds skip that tool for 30 seconds. A dead database does not skip weather or the rule book.
- The whole question stops after 8 steps, even if each tool is still under its two-call cap.
- If shipment records cannot be read and the draft still states a cargo temperature, the screen does not show that draft. It tells the dispatcher to contact the driver and to escalate a High Risk shipment with delay probability above 0.65.

## What the answer is allowed to say

The Gemini answer budget in `src/orchestrator.py` is `max_output_tokens=4096`. Thinking tokens share that budget. At 2048 the answer was cut off before **What to do next**.

`check_answer` in `src/guardrails.py` compares the draft with the tool rows before the dispatcher sees it. Three checks were matching good answers:

- **San Bernardino** and **Inland Empire** are the overflow depot in the rule book. They count as the truck's location only on the `Where:` line.
- A temperature on a line that says the rule book does not define that product (for example frozen seafood at -18°C) is not treated as an invented reading.
- The words `safety` and `defined` are not read as a claim that the cargo is safe or fine.

A failed check writes one `output_guard` row with tool `retry` and runs the draft again. It does not write a second `user_question` row. If the retry still fails, the row's tool is `blocked` and the dispatcher sees the fallback sentence. Measured session cost and wait for the 12 Dec 2026 chats and the 13 Dec 2026 seven-question run are in [docs/instrutions.md](docs/instrutions.md) under Phase 7.

## What this pipeline does not deploy

- The SQL Server VM `instance-20261102-102739` in `us-central1-c`.
- The Cloud Run job `eval-judge`, Cloud Scheduler, or BigQuery.
- Secrets, `.env`, or the Pinecone index.

## More detail

- Setup of the two VMs, the database, and the nightly judge: [docs/instrutions.md](docs/instrutions.md)
- How to scale past this single VM, and when not to: [docs/scaling.md](docs/scaling.md)
- Situation, task, action, and result for describing this project: [docs/star.md](docs/star.md)
