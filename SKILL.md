---
name: openapi-delta
description: Compare a baseline and candidate OpenAPI 3.0/3.1 JSON contract for removed operations and newly mandatory request inputs. Use for API compatibility reviews; not for general schema validation or testing a live endpoint.
---

# OpenAPI Delta

Use the caller's baseline (published or base branch) and candidate JSON contracts. Do not silently use two generated artifacts from the same revision. If YAML is the project's source, use the project's existing trusted JSON export rather than adding an unrequested dependency.

Run `python3 <skill-directory>/openapi_delta.py BASELINE.json CANDIDATE.json --json`. Exit 1 means at least one concrete break; exit 3 means at least one comparison needs review with no concrete break; exit 2 means input or usage error. Exit 0 means the narrow check found no break, not that the API is backward-compatible.

Report each meaningful finding by HTTP method, path and impact on an existing client. Preserve any REVIEW findings alongside breaks: an opaque path item, unresolvable parameter list or renamed path template is uncertainty, not a confirmed removal. The helper does not compare response contracts, security settings or schema constraints. Do not fetch references, call endpoints, or patch the app merely because the user requested a review.
