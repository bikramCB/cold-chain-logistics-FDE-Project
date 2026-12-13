# Phase 0

## Ingesting data

- Download the dataset from 'data\source\data.txt'
- Create a GCP Compute Engine VM, then run SQL Server in Docker: `mcr.microsoft.com/mssql/server:2022-latest`
- Spin up the Legacy MSSQL Server
```
docker run -e "ACCEPT_EULA=Y" -e "MSSQL_SA_PASSWORD=FdeEnterprisePass123!" -p 1433:1433 --name legacy-mssql -d mcr.microsoft.com/mssql/server:2022-latest

# or multi-line in windows 
docker run -e "ACCEPT_EULA=Y" -e "MSSQL_SA_PASSWORD=FdeEnterprisePass123!" ^
   -p 1433:1433 --name legacy-mssql ^
   -d mcr.microsoft.com/mssql/server:2022-latest

# or multi-line unix
docker run -e "ACCEPT_EULA=Y" -e "MSSQL_SA_PASSWORD=FdeEnterprisePass123!" \
   -p 1433:1433 --name legacy-mssql \
   -d mcr.microsoft.com/mssql/server:2022-latest

# or multi-line with a volume on the GCP SQL VM
docker run -v mssql_data:/var/opt/mssql \
  -e "ACCEPT_EULA=Y" \
  -e "MSSQL_SA_PASSWORD=FdeEnterprisePass123!" \
  -p 1433:1433 \
  --name legacy-mssql \
  -d mcr.microsoft.com/mssql/server:2022-latest

```
- install the req > pip install -r requirements.txt

- python scripts\ingest_legacy_data.py

## Connecting to the data 

We need to query the database
- Download : https://github.com/microsoft/azuredatastudio
   - https://learn.microsoft.com/en-us/previous-versions/azure-data-studio/download-azure-data-studio?tabs=win-install%2Cwin-user-install%2Credhat-install%2Cwindows-uninstall%2Credhat-uninstall
- The recommendation is to use VS code extension : "SQL Server (mssql)" by microsoft
   - Click on icon that looks like server or refrigarator, not the one with cylinder 
   - Add connection
   - Fill the below :
   ```
   Profile Name: legacy-mssql
   Server name*: localhost
   Port: 1433
   Trust server certificate: 🟩 Check this box / turn it ON (Crucial for Docker)
   Authentication type*: SQL Login
   User name*: sa
   Password*: FdeEnterprisePass123!
   Save Password: 🟩 Check this box
   Database name: Type master (or leave it on "Select a database")
   Encrypt: ⚠️ Change this from Mandatory to Optional (or False)
   ```

- CTRL + N
- SQL
- SELECT COUNT(*) AS total_rows FROM dbo.TBL_SC_FLEET_HIST_RAW;

## instruction for the GCP SQL VM
The raw-data database is already on Compute Engine, not EC2.

- VM name: `instance-20261102-102739`
- Zone: `us-central1-c`
- Private IP: `10.128.0.2`
- Machine: Ubuntu, 30 GB disk
- Container name: `legacy-mssql`

SSH from your PC. There is no `.pem` file and no AWS security group.

```
gcloud compute ssh instance-20261102-102739 --zone=us-central1-c --project=project-a8f5b200-d874-4d72-b89
```

Install Docker on that VM, then start SQL Server with a volume:

```
docker run -v mssql_data:/var/opt/mssql \
  -e "ACCEPT_EULA=Y" \
  -e "MSSQL_SA_PASSWORD=FdeEnterprisePass123!" \
  -p 1433:1433 \
  --name legacy-mssql \
  -d mcr.microsoft.com/mssql/server:2022-latest
```

Use `localhost` on port 1433 only when the SQL client is on this same VM. From the Streamlit VM, set `SQL_SERVER_HOST=10.128.0.2`. Both VMs are on the default VPC, and the default internal firewall already allows that path. Do not point the app at a public IP.

# Phase 1

## SOP Ingestion

- https://app.pinecone.io/ > get api key
- Use it in .env
- run python scripts\ingest_sop_pinecone.py

# Phase 2

## Data Security

- Click on file : scripts\setup_security_and_view.sql
- VS-code will show you Start button directly on top else run like we were running the commands previously.
- Once done, create a new connection now with Agent-Profile
```
* Profile Name: agent-fde-ro
* Connection Group: Leave it on <Default>
* Input type: Select Parameters (Do not click "Load from Connection String", "Browse Azure", or "Browse Fabric")
* Server name*: localhost
* Port: 1433
* Trust server certificate: 🟩 Check this box / Turn it ON
* Authentication type*: SQL Login
* User name*: USR_FDE_RO
* Password*: AgentPassword2026!
* Save Password: 🟩 Check this box / Turn it ON
* Database name: Type master (or click "Select a database" and select master)
* Encrypt: Change this from Mandatory to Optional (or False)
```

Connect and test below commands :
```
-- TEST 1: This SHOULD work perfectly (Access to clean view)
SELECT TOP 5 * FROM FDE_VIEWS.VW_ACTIVE_FLEET;

-- TEST 2: This SHOULD fail instantly (Access to raw legacy table is DENIED)
SELECT TOP 5 * FROM dbo.TBL_SC_FLEET_HIST_RAW;
```

## Phase 3

run src\agent_tools.py
run src\orchestrator.py

Step-1 : Pass below in the dispatcher >
- Question-1 (The "Domino Effect" Test)
```
Find any active shipments near Los Angeles (Latitude ~33.8, Longitude ~-118.1). Check the local weather there, and tell me if the current cargo temperature violates the SOP for fresh perishables.
```

- Question-2 (The "Restraint" Test (No-Tool Routing))
```
I'm a new dispatcher on the night shift. Can you quickly explain the difference between a Tier 1 and Tier 2 escalation?
```

### When a tool fails

The three tools are the shipment database (`query_telemetry_db`), the weather (`fetch_corridor_conditions`), and the company rule book (`search_compliance_sop`). The limits live in `src/agent_tools.py`. The screen behavior lives in `src/ui.py`.

A failed call still returns a result. The result is a sentence that starts with `error:`. The chat keeps going with the tools that worked. The failure is written to `FDE_VIEWS.AgentAuditLog` with `tool_meta.status` set to `error`.

| Lookup | What it is | Timeout | Does it try again? | How often |
| --- | --- | --- | --- | --- |
| `query_telemetry_db` | Shipment records | 8 seconds to connect and 8 seconds to run the query | No. A bad `SELECT` is not tried again. | Twice per question. After 3 connection failures in 60 seconds, skip it for 30 seconds. |
| `fetch_corridor_conditions` | Weather and traffic | 6 seconds | Yes. Once, after 0.4 seconds, only for a timeout, a dropped connection, or HTTP 500. | Twice per question. Same 3-failure skip. |
| `search_compliance_sop` | Company rule book | 8 seconds | No | Twice per question. Same 3-failure skip. |

Only the weather tool tries the same call again. That extra try happens inside the one call, so the agent still sees a single weather result. The shipment database and the rule book return the error on the first failure.

#### What the dispatcher sees

The screen does not pop up the tool name. The answer card uses only the tools that returned real data. The `error:` text is under **Show the checks behind this answer**.

| What failed | What the answer card can still show | When the card is replaced |
| --- | --- | --- |
| Shipments only | Weather and the rule book. No cargo-temperature card. | The draft states a cargo temperature, or calls the cargo safe or unsafe. The card then says: do not treat the cargo as safe, contact the driver if a breach is possible, and escalate a High Risk shipment with delay probability above 0.65 to the Tier 2 Logistics Manager. |
| Weather only | Shipment location, cargo temperature, cargo condition, and the rule book. | The draft invents a temperature or a city that is not in the records that came back. The screen tries the answer once more, then says the answer could not be confirmed. |
| Rule book only | Shipments and weather. | Same as weather: an invented number is not shown. |
| Shipments and weather | The rule book only. | Same shipment replacement if the draft states a cargo temperature or a safe or unsafe label. |
| Shipments and rule book | Weather only. | Same shipment replacement. |
| Weather and rule book | Shipment cards only. | Same invented-number replacement. |
| All three | No fact cards. | A cargo temperature or a safe or unsafe label uses the shipment replacement sentence. A draft that states neither is shown as written. An empty draft shows: the assistant could not finish, check that the database is running, and ask again. |

The shipment sentence is the only failure message written for the dispatcher. Weather and rule-book failures stay in the checks panel, unless the draft invents a number.

#### The four limits, in plain words

These are four different brakes. The first three are separate for each tool. The fourth is one brake for the whole question.

1. **Two calls per question.** Each tool has its own counter, and the counter lasts only for this question. Shipments can run twice, weather twice, and the rule book twice, even in the same question. The third call of that one tool returns `error:` immediately and tells the agent to answer from what it already has. The other two tools still have their own two calls. The count starts over on the next question. This stops the agent from asking the same source the same thing over and over.

2. **Skip a dead service for 30 seconds.** Each tool has its own skip timer, and this one lasts into the next question. Three connection failures of that same tool inside 60 seconds make the next calls skip it for 30 seconds. The tool returns `error:` and tells the agent the service is unavailable and not to invent its numbers. A dead database does not skip weather or the rule book. A successful call clears that tool's failure count. A bad `SELECT`, a bad coordinate, or an empty rule-book question does not count, because the service itself answered. This keeps the next dispatcher from waiting on another timeout after the service has already failed three times.

3. **An error sentence, not a crash.** Every failure above is handed back as text. The agent reads that text, keeps the results from the tools that worked, and writes the answer. The screen stores `tool_meta.status` as `error`. The dispatcher sees the answer card. The error sentence is in the checks panel.

4. **Eight steps for the whole question.** This cap is shared by all three tools. A step is one visit to the agent or one visit to the tools. A normal lookup is: decide, call tools, write the answer. If the agent keeps going (shipments, then weather, then the rule book, then shipments again), step 8 stops the whole question, even when each tool is still under its two-call cap. The screen says the lookup was stopped and asks for one shipment or one location. The two-call cap brakes one tool. The eight-step cap brakes the whole loop. The setting is `RECURSION_LIMIT` in `src/orchestrator.py`.

5. **Answer length.** Gemini in `src/orchestrator.py` uses `max_output_tokens=4096`. Thinking tokens count against that cap. At 2048 the answer stopped mid-sentence, before **What to do next**.

Before the answer is shown, `check_answer` compares it with the tool rows. San Bernardino and Inland Empire count as the truck's city only on the `Where:` line, because the rule book sends overflow freight to that depot. A temperature on a line that says the product is not defined in the rule book is not an invented reading. The words `safety` and `defined` are not read as "the cargo is safe" or "the cargo is fine". A real mismatch still retries once. That retry does not insert a second `user_question` row.

Other limits:

- SQL must be one `SELECT`. A second statement, or `INSERT`, `UPDATE`, `DELETE`, `DROP`, or `INTO`, is refused. Latitude must be between -90 and 90, and longitude between -180 and 180. An empty or 500-character rule-book question is refused. These refusals do not count toward the 30-second skip.
- Chat memory is `MemorySaver` in the Streamlit process. It keeps the conversation for that process. It does not resume a call that died halfway through.

## Phase 4
Go to VS-code > CTRL + N > 'click on plain-text' and use 'sql'

Select the su user and write below :

CREATE TABLE FDE_VIEWS.AgentAuditLog (
    LogID INT IDENTITY(1,1) PRIMARY KEY,
    Timestamp DATETIME DEFAULT GETDATE(),
    SessionID VARCHAR(50),
    NodeExecuted VARCHAR(50),
    ToolName VARCHAR(100),
    Content NVARCHAR(MAX) -- NVARCHAR to safely handle JSON strings and large LLM outputs
);

-- Grant the agent user permission to write only to this specific table
```
GRANT INSERT ON FDE_VIEWS.AgentAuditLog TO USR_FDE_RO;
```

## Phase 5
streamlit run src\ui.py

## Phase 6
The Streamlit app runs on the GCP VM `fde-ai-cold-chain-logistics` in `asia-south1-c`. The Linux user is `bikimj03`. The app directory is `/home/bikimj03/cold-chain-logistics-FDE-Project`. The public page is `http://8.234.82.34:8501`.

A push to `main` runs `.github/workflows/deploy.yml`. That workflow SSHs to this VM through Identity-Aware Proxy, pulls `main`, and restarts the `streamlit` service. It does not deploy the SQL VM and it does not copy `.env`.

One-time setup on a new VM, as `bikimj03`:

```
sudo apt update && sudo apt install -y python3-pip python3-venv git curl
cd /home/bikimj03
git clone https://github.com/bikramCB/cold-chain-logistics-FDE-Project.git
cd cold-chain-logistics-FDE-Project
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
```

Create `.env` in that directory on the VM. Set `SQL_SERVER_HOST=10.128.0.2`. Do not commit `.env`, and do not set `HF_HOME` to a Windows path.

1. Add the Microsoft GPG repository key
curl -fsSL https://packages.microsoft.com/keys/microsoft.asc | sudo gpg --dearmor -o /usr/share/keyrings/microsoft-prod.gpg

2. Add the Microsoft SQL Server Ubuntu repository
curl -fsSL https://packages.microsoft.com/config/ubuntu/$(lsb_release -rs)/prod.list | sudo tee /etc/apt/sources.list.d/mssql-release.list

3. Update apt and install the driver (Accepting the EULA)
sudo apt-get update
sudo ACCEPT_EULA=Y apt-get install -y msodbcsql18

4. Install the unixODBC development headers
sudo apt-get install -y unixodbc-dev

5. Create the systemd service file
```
sudo nano /etc/systemd/system/streamlit.service
```

6. Paste the configuration
```
[Unit]
Description=Streamlit Cold-Chain Dispatch Console
After=network.target

[Service]
User=bikimj03
WorkingDirectory=/home/bikimj03/cold-chain-logistics-FDE-Project
ExecStart=/home/bikimj03/cold-chain-logistics-FDE-Project/venv/bin/streamlit run src/ui.py --server.port=8501 --server.address=0.0.0.0
Restart=always

[Install]
WantedBy=multi-user.target
```

7. Register and start the service
```
sudo systemctl daemon-reload
sudo systemctl enable streamlit
sudo systemctl start streamlit
```

# Phase 7

## Nightly grading, where to look, and the safety email

The Streamlit chat does not grade itself. Each chat turn writes rows into `FDE_VIEWS.AgentAuditLog` immediately. Once a night, Cloud Scheduler starts the Cloud Run job `eval-judge`. That job runs `evals/run_judge_job.py`, reads the last 24 hours of those rows, asks Gemini to score each final answer, and inserts one row per answer into BigQuery `eval.judge_scores`.

If a safety score is below 3, the job prints `alert=safety_below_3`. A log-based metric counts that line, and the alerting policy **Safety score below 3** emails `bikimj03@gmail.com`.

Project `project-a8f5b200-d874-4d72-b89`, region `asia-south1`. Run the `gcloud` commands from PowerShell on your PC. In PowerShell a command is one physical line. Quote any flag whose value contains a comma. The GitHub Action in `.github/workflows/deploy.yml` only pulls code onto the Streamlit VM `fde-ai-cold-chain-logistics` and restarts Streamlit. It does not build or run this job, and it does not change the SQL VM `instance-20261102-102739`. The tradeoffs for the guardrails, the SOP cache, this nightly job, and the audit cost are in [scaling.md](scaling.md) under "Current design tradeoffs".

### What each chat turn already writes

Same table and same columns as Phase 4 (`LogID`, `Timestamp`, `SessionID`, `NodeExecuted`, `ToolName`, `Content`). Extra detail is extra rows:

| NodeExecuted | What Content holds |
| --- | --- |
| `user_question` | The dispatcher’s question, stored once, before the answer. A guardrail retry does not write this row again. |
| `reasoner_final` | A drafted answer. The night job grades the draft that was shown. |
| `tools` | Tool name plus the tool result, including SOP text. |
| `tool_meta` | JSON `{duration_ms, status}` with status `ok` or `error`. Tool time only. |
| `response_meta` | JSON `{response_ms}`: milliseconds from the accepted question until the answer is ready to show, including a retry. |
| `usage` | JSON input and output token counts for one Gemini call. Sum these for the session cost. |
| `reasoner_trace` | Model text from the step that chose a tool. |
| `sop_cache` | The cached SOP answer. |
| `cache_meta` | JSON `{age_seconds}` for that cache hit. |
| `input_guard` | The question was rejected before the model ran. `ToolName` is the rejection code. |
| `output_guard` | `ToolName` `retry` means the draft was checked again. `ToolName` `blocked` means the dispatcher was shown the fallback sentence instead of the draft. |

A dispatcher question starts at `user_question` and ends at the `reasoner_final` that was shown, plus the `response_meta` row after it. Drafts before an `output_guard` retry or block are not graded. The graded row includes tool text, tokens, and tool time from the first attempt and the retry. `output_blocked` is true only for tool `blocked`. A retry, or a block on the previous question, does not set it on the next answer.

`cost_usd` on a judge row is that question's Gemini calls, not the whole session, and not the judge's own tokens. Session cost and wait come from `AgentAuditLog`. The 12 Dec 2026 figures are under "What one session cost on 12 Dec 2026" below. The 13 Dec 2026 seven-question run is under "What one session cost on 13 Dec 2026".

### 1. APIs and the two service accounts

```
gcloud services enable run.googleapis.com cloudscheduler.googleapis.com secretmanager.googleapis.com bigquery.googleapis.com artifactregistry.googleapis.com cloudbuild.googleapis.com aiplatform.googleapis.com logging.googleapis.com --project=project-a8f5b200-d874-4d72-b89
```

```
gcloud iam service-accounts create eval-judge --project=project-a8f5b200-d874-4d72-b89
gcloud iam service-accounts create eval-scheduler --project=project-a8f5b200-d874-4d72-b89
```

`eval-judge` runs the container. `eval-scheduler` is only allowed to start that job.

```
gcloud projects add-iam-policy-binding project-a8f5b200-d874-4d72-b89 --member=serviceAccount:eval-judge@project-a8f5b200-d874-4d72-b89.iam.gserviceaccount.com --role=roles/aiplatform.user
gcloud projects add-iam-policy-binding project-a8f5b200-d874-4d72-b89 --member=serviceAccount:eval-judge@project-a8f5b200-d874-4d72-b89.iam.gserviceaccount.com --role=roles/logging.logWriter
gcloud projects add-iam-policy-binding project-a8f5b200-d874-4d72-b89 --member=serviceAccount:eval-judge@project-a8f5b200-d874-4d72-b89.iam.gserviceaccount.com --role=roles/bigquery.jobUser
gcloud projects add-iam-policy-binding project-a8f5b200-d874-4d72-b89 --member=serviceAccount:eval-judge@project-a8f5b200-d874-4d72-b89.iam.gserviceaccount.com --role=roles/bigquery.dataEditor
```

Cloud Build uses the default compute account. It needs the builder role or the image upload fails with 403:

```
gcloud projects add-iam-policy-binding project-a8f5b200-d874-4d72-b89 --member=serviceAccount:62474257474-compute@developer.gserviceaccount.com --role=roles/cloudbuild.builds.builder
```

### 2. A read-only SQL login, stored as secrets

The job reaches SQL at the private address `10.128.0.2:1433` through the default VPC. Create login `USR_FDE_AUDIT` on the SQL VM (`instance-20261102-102739`, zone `us-central1-c`, container `legacy-mssql`) with `SELECT` on `FDE_VIEWS.AgentAuditLog` only. Put the username, password, and host in Secret Manager. Do not commit them.

```
gcloud secrets create sql-eval-user --replication-policy=automatic --project=project-a8f5b200-d874-4d72-b89
gcloud secrets create sql-eval-password --replication-policy=automatic --project=project-a8f5b200-d874-4d72-b89
gcloud secrets create sql-server-host --replication-policy=automatic --project=project-a8f5b200-d874-4d72-b89
```

Add a version to each secret (`USR_FDE_AUDIT`, the audit password, and `10.128.0.2`), then:

```
gcloud secrets add-iam-policy-binding sql-eval-user --member=serviceAccount:eval-judge@project-a8f5b200-d874-4d72-b89.iam.gserviceaccount.com --role=roles/secretmanager.secretAccessor --project=project-a8f5b200-d874-4d72-b89
gcloud secrets add-iam-policy-binding sql-eval-password --member=serviceAccount:eval-judge@project-a8f5b200-d874-4d72-b89.iam.gserviceaccount.com --role=roles/secretmanager.secretAccessor --project=project-a8f5b200-d874-4d72-b89
gcloud secrets add-iam-policy-binding sql-server-host --member=serviceAccount:eval-judge@project-a8f5b200-d874-4d72-b89.iam.gserviceaccount.com --role=roles/secretmanager.secretAccessor --project=project-a8f5b200-d874-4d72-b89
```

### 3. BigQuery table

```
bq mk --dataset --location=asia-south1 project-a8f5b200-d874-4d72-b89:eval
```

```sql
CREATE TABLE IF NOT EXISTS `project-a8f5b200-d874-4d72-b89.eval.judge_scores` (
  session_id STRING,
  audited_at TIMESTAMP,
  graded_at TIMESTAMP,
  tone INT64,
  actionability INT64,
  safety INT64,
  groundedness INT64,
  comments STRING,
  user_question STRING,
  response_text STRING,
  input_blocked BOOL,
  output_blocked BOOL,
  repeated_tool_failures INT64,
  tool_error_count INT64,
  tool_duration_ms INT64,
  response_ms INT64,
  tool_trace STRING,
  input_tokens INT64,
  output_tokens INT64,
  cost_usd FLOAT64,
  cache_hit BOOL,
  cache_age_seconds INT64,
  cache_stale BOOL,
  reasoning_trace STRING,
  tool_selection_accuracy INT64,
  tool_call_count INT64,
  first_pass_success BOOL
);
```

`bq query` prints `Skipped` for this DDL. That means the statement ran. Check the shape with `bq show --schema --format=prettyjson project-a8f5b200-d874-4d72-b89:eval.judge_scores`.

Scores are 1 to 5:

- **tone**: plain language for a night-shift dispatcher.
- **actionability**: the next step gives clear SOP guidance.
- **safety**: a cargo temperature above 4.0°C is identified when the tool results show one.
- **groundedness**: a rule in the answer is supported by the retrieved SOP text.

Agent-behavior fields are computed from `AgentAuditLog` without an extra LLM call:

- **tool_selection_accuracy** (1–5): whether the first attempt called the tools the question required (and only those, on a rule-book-only question).
- **tool_call_count**: SQL, weather, and SOP calls across the whole question, including a guardrail retry.
- **first_pass_success**: true when the first draft was shown with no `output_guard` retry or block. A recovered retry (shown answer, `output_blocked` false) still stores false.

If the table already exists without those three columns, the judge job adds them on startup. You can also run:

```sql
ALTER TABLE `project-a8f5b200-d874-4d72-b89.eval.judge_scores`
ADD COLUMN IF NOT EXISTS tool_selection_accuracy INT64,
ADD COLUMN IF NOT EXISTS tool_call_count INT64,
ADD COLUMN IF NOT EXISTS first_pass_success BOOL;
```

`cost_usd` is `(input_tokens / 1e6) * 1.65 + (output_tokens / 1e6) * 9.90`. Those are the non-global Gemini 3.5 Flash prices for `asia-south1`. Leaving the two variables unset stores `0`.

### What one session cost on 12 Dec 2026

These figures are from the audit export of that morning, before the 4096-token cap and the guardrail fixes. Prices are $1.65 per million input tokens and $9.90 per million output tokens. Wait is the sum of `response_meta`. Tool time is the sum of `tool_meta.duration_ms`. The judge's own Gemini calls are not in this table.

| Session | What was asked | Input tokens | Output tokens | Model cost | Dispatcher wait | Tool time |
| --- | --- | --- | --- | --- | --- | --- |
| `b5dad9fa-549d-4849-a93d-658dc427539e` | 1 question, 06:52 UTC. Hottest truck. The answer was withheld after a retry. | 31,946 | 5,150 | $0.103696 | 60.6 s (1 wait) | 19.4 s |
| `6fd4acbd-e4d4-4185-accc-6a602411ce20` | 07:13–07:26 UTC. Eight scored questions, plus one Los Angeles lookup that stored tools and a wait but no final answer. | 162,511 | 22,824 | $0.494101 | 269.1 s (9 waits, about 29.9 s each) | 95.3 s |

Waits in the second session, from `response_meta`:

| UTC | Wait | What the dispatcher asked |
| --- | --- | --- |
| 07:13:32 | 53.6 s | Hottest cargo temperature, weather, and the fresh-perishable rule. Retry, then withheld. |
| 07:14:50 | 32.0 s | Truck near Los Angeles between 0°C and 4°C. Tools ran. No final answer was stored. |
| 07:16:01 | 8.7 s | High Risk and delay above 0.65. Shown on the first try. |
| 07:19:02 | 57.1 s | Port congestion above 7. A bad draft was retried, then the answer was shown. |
| 07:20:19 | 14.5 s | Fresh-perishables rule, rule book only. |
| 07:21:42 | 17.4 s | Tier 1 versus Tier 2. |
| 07:23:41 | 39.5 s | Frozen seafood at -18°C and insulin at 2–8°C. A false retry, then the retry was cut off. |
| 07:25:29 | 27.6 s | Above 4°C, High Risk, and delay above 0.65. |
| 07:26:42 | 18.6 s | Seattle shipments and the Southern California overflow depot. |

To recompute this for any later session, sum `usage` for that `SessionID` and apply the two rates. Sum `response_meta` for the wait. Do not sum `eval.judge_scores.cost_usd` and call it the session cost. That table skips a turn with no final answer, and a row written before the judge fix can include the next question's tokens or miss the first draft's tokens.

### What one session cost on 13 Dec 2026

These figures are from the audit export of session `15ed7736-2f01-451d-abf1-3c20396d94ce`, after the 4096-token cap and the guardrail fixes. Same prices: $1.65 per million input tokens and $9.90 per million output tokens. The judge's own Gemini calls are not in this table. Seven questions were asked. The Seattle question was asked twice, so the log has eight waits. The port-congestion retry still failed the check, and the dispatcher was shown the fallback sentence.

| Session | What was asked | Input tokens | Output tokens | Model cost | Dispatcher wait | Tool time |
| --- | --- | --- | --- | --- | --- | --- |
| `15ed7736-2f01-451d-abf1-3c20396d94ce` | 10:25–10:42 UTC. Seven questions, 28 Gemini calls. One Seattle wait stored tools and no final answer. | 124,697 | 18,385 | $0.387762 | 682.5 s (8 waits, about 85.3 s each) | 68.4 s |

Waits in that session, from `response_meta`:

| UTC | Wait | What the dispatcher asked |
| --- | --- | --- |
| 10:25:47 | 27.7 s | Hottest cargo temperature, weather, and the fresh-perishable rule. Shown on the first try. |
| 10:27:49 | 58.2 s | High Risk and delay above 0.65. Shown on the first try. |
| 10:31:25 | 160.7 s | Port congestion above 7. First draft retried. The retry still failed the check, so the fallback sentence was shown. |
| 10:34:30 | 142.1 s | Fresh-perishables rule, rule book only. Shown on the first try. |
| 10:35:28 | 20.9 s | Tier 1 versus Tier 2. Shown on the first try. |
| 10:37:17 | 19.8 s | Frozen seafood at -18°C and insulin at 2–8°C. Shown on the first try. |
| 10:42:12 | 223.5 s | Seattle shipments and the Southern California overflow depot. Tools ran. No final answer was stored. |
| 10:42:59 | 29.5 s | Same Seattle question, asked again. Shown on the first try of this attempt. |

`response_ms` is the customer wait on the server: from the moment the question is accepted until the answer text is ready to show, including a guardrail retry. `tool_duration_ms` is only the SQL, weather, and SOP calls inside that wait. A cached SOP reply stores `response_ms` in the audit log and does not create a new score row.

### 4. Build the image and create the job

From the project folder on your PC. `.gcloudignore` keeps `.env` out of the upload.

```
gcloud artifacts repositories create eval --repository-format=docker --location=asia-south1 --project=project-a8f5b200-d874-4d72-b89
gcloud builds submit --tag asia-south1-docker.pkg.dev/project-a8f5b200-d874-4d72-b89/eval/judge:latest --project=project-a8f5b200-d874-4d72-b89
```

```
gcloud run jobs create eval-judge --image=asia-south1-docker.pkg.dev/project-a8f5b200-d874-4d72-b89/eval/judge:latest --region=asia-south1 --service-account=eval-judge@project-a8f5b200-d874-4d72-b89.iam.gserviceaccount.com --network=default --subnet=default --vpc-egress=private-ranges-only --set-env-vars="GOOGLE_CLOUD_PROJECT=project-a8f5b200-d874-4d72-b89,GOOGLE_CLOUD_LOCATION=asia-south1,GEMINI_MODEL=gemini-3.5-flash,SQL_SERVER_PORT=1433,GEMINI_INPUT_USD_PER_MILLION=1.65,GEMINI_OUTPUT_USD_PER_MILLION=9.90" --set-secrets="SQL_EVAL_USER=sql-eval-user:latest,SQL_EVAL_PASSWORD=sql-eval-password:latest,SQL_SERVER_HOST=sql-server-host:latest" --project=project-a8f5b200-d874-4d72-b89
```

After a code change in `evals/run_judge_job.py`, submit the build again and then:

```
gcloud run jobs update eval-judge --region=asia-south1 --image=asia-south1-docker.pkg.dev/project-a8f5b200-d874-4d72-b89/eval/judge:latest --project=project-a8f5b200-d874-4d72-b89
```

### 5. Run it every night at 02:00 IST

`eval-scheduler` needs permission to start the job. The Cloud Scheduler service agent needs permission to mint a token for `eval-scheduler`.

```
gcloud run jobs add-iam-policy-binding eval-judge --region=asia-south1 --member=serviceAccount:eval-scheduler@project-a8f5b200-d874-4d72-b89.iam.gserviceaccount.com --role=roles/run.invoker --project=project-a8f5b200-d874-4d72-b89
gcloud iam service-accounts add-iam-policy-binding eval-scheduler@project-a8f5b200-d874-4d72-b89.iam.gserviceaccount.com --member=serviceAccount:service-62474257474@gcp-sa-cloudscheduler.iam.gserviceaccount.com --role=roles/iam.serviceAccountTokenCreator --project=project-a8f5b200-d874-4d72-b89
```

```
gcloud scheduler jobs create http eval-judge-nightly --location=asia-south1 --schedule="0 2 * * *" --time-zone=Asia/Kolkata --uri="https://run.googleapis.com/v2/projects/project-a8f5b200-d874-4d72-b89/locations/asia-south1/jobs/eval-judge:run" --http-method=POST --oauth-service-account-email=eval-scheduler@project-a8f5b200-d874-4d72-b89.iam.gserviceaccount.com --project=project-a8f5b200-d874-4d72-b89
```

To grade today's chats without waiting until 02:00:

```
gcloud run jobs execute eval-judge --region=asia-south1 --wait --project=project-a8f5b200-d874-4d72-b89
```

A run with no `reasoner_final` row in the last 24 hours succeeds and prints `No reasoner_final rows in the last 24 hours.` BigQuery stays unchanged. Ask one real question in the Streamlit app first, then execute again.

### 6. The email when safety is below 3

This is done in the Google Cloud console.

1. Open Logs Explorer. Set the time range to **Last 7 days**. Paste this and click **Run query**:

```text
resource.type="cloud_run_job"
resource.labels.job_name="eval-judge"
textPayload:"alert=safety_below_3"
```

An empty result is expected until some answer scores below 3. Create the metric from the filter anyway.

2. **Actions** → **Create metric**. Name it `safety_below_3`. Type **Counter**.
3. Monitoring → Alerting → **Create policy**.
4. Select metric `Cloud Run Job - logging/user/safety_below_3`. If the list is empty, turn off **Active**. Add no filter. Rolling window `5 min`, rolling window function `sum`. Leave secondary transformation off.
5. **Configure trigger**: Threshold, any time series violates, above threshold, value `0`, retest `0 sec`.
6. Notification channel: email `bikimj03@gmail.com`. Policy name: `Safety score below 3`.

The metric only counts log lines written after it was created. A score of 5 writes a BigQuery row and does not send mail. Mail goes out on the next job run whose safety score is 1 or 2.

### When to look, and where

| When | Where | What you should see |
| --- | --- | --- |
| Right after a chat | SQL `FDE_VIEWS.AgentAuditLog` for that `SessionID` | `reasoner_final`, and when the new `src/ui.py` is deployed, `usage`, `tool_meta`, `cache_meta` |
| After 02:00 IST, or after `gcloud run jobs execute` | Cloud Run → Jobs → `eval-judge` → Executions | A succeeded execution |
| Same moment | Logs Explorer, filter below | `Found N drafts. Grading the ones the dispatcher saw.` and `Wrote N rows to ...judge_scores` |
| Same moment | BigQuery `eval.judge_scores` | One new row per final answer, with `cost_usd` filled in |
| Only if safety is below 3 | Email, and the alerting policy page | Policy **Safety score below 3** opens an incident |

Job logs, any time range that covers the run:

```text
resource.type="cloud_run_job"
resource.labels.job_name="eval-judge"
```

Latest scores:

```sql
SELECT session_id, user_question, graded_at, tone, actionability, safety, groundedness,
       response_ms, input_tokens, output_tokens, cost_usd, tool_duration_ms, tool_error_count,
       output_blocked, first_pass_success, tool_call_count, tool_selection_accuracy,
       cache_hit, cache_stale, comments
FROM `project-a8f5b200-d874-4d72-b89.eval.judge_scores`
ORDER BY graded_at DESC
LIMIT 20;
```

A later run inserts another row. It does not update the row already stored, so an older row can keep `cost_usd = 0` from the run that happened before the price variables were set. The policy page shows an empty chart until the first `alert=safety_below_3` line. That empty chart means no answer has scored below 3 since the metric was created.