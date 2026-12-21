# OpenAPI Delta

**Catch the request changes that make yesterday’s client stop working.**

A dependency-free Python CLI and installable Codex skill for a small, explicit slice of OpenAPI compatibility. It reads two local JSON files, never calls an API, and distinguishes confirmed declaration changes from things it could not compare.

## Try it

Requires Python 3.10+.

```sh
python3 openapi_delta.py before.json after.json
```

The included synthetic fixtures produce:

```text
BREAK parameter-now-required "GET /items": query parameter "region"
BREAK operation-removed "GET /reports": operation is missing from candidate
BREAK request-body-now-required "POST /stock/refresh": candidate requires a request body
3 breaking change(s), 0 uncomparable declaration(s) in checked scope.
```

For your own specs, put the **published or base-branch contract first** and the proposed contract second. Pass `--json` for machine-readable output with a versioned schema and stable finding codes.

| Exit | Meaning |
| --- | --- |
| 0 | No finding in the supported checks |
| 1 | At least one confirmed declaration break; review gaps may also be present |
| 2 | Invalid input or usage |
| 3 | No confirmed break, but at least one supported comparison was inconclusive |

A CI gate can treat 1 as a regression and route 3 to manual review; neither 0 nor 3 is a general compatibility verdict.

## What it checks

- A baseline HTTP operation is no longer declared at the same path. A likely path-template rename (same literal shape, different placeholder) is emitted as **REVIEW** instead of asserting an operation disappeared.
- An existing operation gains a required query, header, path or cookie parameter, or an optional parameter becomes required. Operation parameters override the same path-level identity. Header names are case-insensitive; `Accept`, `Content-Type` and `Authorization` header parameter declarations are ignored as specified by OpenAPI.
- A request body on **POST, PUT or PATCH** is newly required. A declared body on another method is marked **REVIEW** rather than assuming consistent consumer semantics.

Same-document references to `#/components/parameters/…` and `#/components/requestBodies/…` are followed, including reference chains. Path item references, missing or cyclic references, and external references in checked fields are marked **REVIEW** and never fetched. An uncomparable facet does not suppress confirmed changes in other facets.

## What it does not check

This is not an OpenAPI validator or a complete API diff. Pass JSON OpenAPI 3.0.x or 3.1.x documents containing a `paths` object (an empty object is valid input). YAML, request schema/content changes, response schemas and status codes, security settings, server URLs, callbacks and webhooks are out of scope. Findings reflect contract declarations, not deployed behavior. Required inputs and operation availability can behave differently behind proxies, SDKs or custom server defaults.

See the [OpenAPI operation and parameter definitions](https://spec.openapis.org/oas/v3.1.1.html#operation-object) for contract semantics.

## Use it as a Codex skill

Copy this repository into your project's `.agents/skills/openapi-delta/` (or `~/.agents/skills/openapi-delta/` for user-level use). Start a new Codex session and ask:

> Use $openapi-delta to compare the published JSON contract with this branch’s export. Summarize the client impact.

The CLI needs no AI service or API key. The skill is optional.

## Test

```sh
python3 -m unittest -v
```

MIT licensed. The bundled documents are synthetic and contain no real endpoints.
