# octopai-mcp

A read-only MCP server that lets an AI agent search your organization's data assets and follow their lineage in Octopai (Cloudera Data Lineage).

Unofficial: not made or supported by Cloudera. It uses some undocumented Octopai endpoints, which can change. It has been tested on one tenant.

## Install

You need an Octopai account that can log in with a password.

1. Get the files. Use `git clone https://github.com/arsyakaukabi/octopai-mcp`, or **Code > Download ZIP** on GitHub and extract it. Keep the folder: the server runs from it.
2. Run the installer in that folder:
   - **Windows:** double-click `install-windows.cmd`
   - **macOS or Linux:** `sh install.sh`
3. Answer the questions. The installer tests your login and can add the server to Claude Code. For Claude Desktop, Cursor and others, it prints the settings to copy.

It asks before it installs [uv](https://docs.astral.sh/uv/), which manages Python for this project. Your password is saved as plain text in `.env` in this folder and is sent only to your Octopai address.

To change your details, run the installer again.

<details>
<summary>Install by hand</summary>

1. `uv sync --no-dev`
2. Copy `.env.example` to `.env` and fill it in.
3. `claude mcp add --scope user octopai -- uv run --directory /path/to/octopai-mcp octopai-mcp`

</details>

If the login is rejected, the server does not try again, so that the account is not locked. Run the installer again, then restart your MCP client.

## Tools

| Tool | Answers |
|---|---|
| `search_assets` | Which tables, views, columns, reports or ETL jobs match this name? |
| `get_asset` | What is known about this asset? |
| `get_lineage` | What is directly before or after it? |
| `analyze_impact` | What could be affected if it changes, and which reports? |
| `trace_sources` | Where does its data come from? |
| `list_connections` | Which systems are connected to Octopai? |

Lineage tools need an `asset_key` from `search_assets`, because the same table name exists in many schemas.

## Know the limits

- **Reports can be missing from the impact.** A Tableau report that reads from a database Octopai does not scan is not linked to your scanned tables. "No report found" does not mean that no report is affected. Tables in those databases can still be found: they have kind `unknown`, and their reports are known.
- **Impact is possible impact.** An ETL job links all its inputs to all its outputs.
- **Large graphs are cut.** The result then has `truncated: true` and a reason, and its counts are minimums. When the request limit was the reason, the same call again continues from there.
- **Owner, steward and description** are only as complete as your Octopai catalog.
- **Supported source tools:** Impala, Hive, SQL Server, files, Kafka, Tableau, NiFi, Dataiku, Informatica, AtScale and Cloudera Machine Learning. Assets from other tools appear in results, but you cannot filter by them, and `get_asset` may not find their details.
- **Descriptions of same-name reports and of many columns cannot be matched.** `details_found: false` means unknown, not empty.
- **The Knowledge Hub lookup uses an undocumented ID formula.** If Octopai changes it, `get_asset` reports `details_found: false`. Search and lineage keep working.

## Safety

- The HTTP client sends only the requests listed in `src/octopai_tools/client.py`. All of them read.
- At most two requests per second, one at a time.
- Logs contain the tool name, status, duration and result count. They never contain credentials or asset names.
- **For one user on their own computer only.** Before sharing the server, decide between per-user credentials and a service account with its own access check.

## Test

```
uv run pytest                                  # offline
uv run pytest --live tests/test_live.py -s     # real tenant, about 1 minute
uv run python scripts/run_evals.py             # asks an agent the questions in evals/
```

Write your own questions in `evals/questions.yaml` (fields: `id`, `question`, `must_include`, `must_not_include`). `evals/` and `captures/` hold real asset names, so Git ignores them.
The live test expects a tenant with Impala columns and at least 40 tables with "fact" in their name.

## License

[MIT](LICENSE)
