OSINT Username Checker
======================

Scan a username across social platforms with colorful, animated output. Configure sites in `sites.json`.

Quick Start
-----------

1) Install with uv (recommended)

```bash
uv sync
```

2) Parallel scan (fast, default)

```bash
uv run main.py <username>
```

3) Sequential animated scan (one-by-one spinner)

```bash
uv run main.py <username> --sequential
```

4) JSON output

```bash
uv run main.py <username> --json
```

Configure Sites
---------------

- Declare platforms in `sites.json` (auto-loaded). You can also pass a different file with `--sites-file custom.json`.

Minimal example entry:

```json
{
  "name": "ExampleNet",
  "url_template": "https://examplenet.com/{username}",
  "detection_mode": "status",
  "negative_keywords": []
}
```

Options
-------

- `--timeout <seconds>`: per-request timeout (default 8.0)
- `--max-concurrency <n>`: parallel scan concurrency (default 20)
- `--json`: print JSON instead of the colored table
- `--sequential`: scan sites one-by-one with an animated spinner
- `--sites-file <path>`: load additional/overriding site rules from file

Notes
-----

- Some sites block bots or require login, which may appear as UNKNOWN or unusual status codes.
- Results are heuristic-based (status codes and optional negative keywords) and can produce false positives/negatives if sites change.
- Only public info is fetched. Respect each site's terms of service.

