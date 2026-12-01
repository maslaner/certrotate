# API error codes

Every error response from `/api/*` has the shape

```json
{"detail": "human readable English text", "code": "stable.id", "params": {"optional": "values"}}
```

`code` never changes between releases (new codes are added, existing ones keep their meaning); `detail` is English and may be reworded. The web
interface shows the translated text under the key `errors.<code>` (TR and EN dictionaries) and falls back to `detail`. `params` holds the values a message
interpolates (`{max}`, `{id}`...). Validation failures (HTTP 422, code `validation.failed`) carry FastAPI's field error list in `detail`.
Errors that no handler raised on purpose (unknown path, wrong method, oversized body) are mapped from their HTTP status to a `common.*` code;
unexpected failures return `common.internal_error` with HTTP 500 and no internals.

## List endpoints

List responses carry `X-Total-Count`: the number of rows matching the filters before paging. The server pages `GET /api/certificates` and `/api/findings`
(`limit`, `offset`), `/api/audit` and `/api/requests` (`limit`, `offset`, newest first), and `/api/users`, `/api/users/directory` (`page`, `size`, with `total` in the body).
Any other JSON-array list gets the header from the array length (`paging.TotalCountMiddleware`), so a client may always read it. CORS exposes it (`Access-Control-Expose-Headers`).

## Codes

The `HTTP` column lists the statuses the code is raised with. "no `errors.` message yet" means the frontend dictionaries (frontend/js/i18n) have no `errors.<code>` entry
as of this release and fall back to `detail`. Codes marked new were added in 0.6.1.

| Code | HTTP | Message (English) | Notes |
|---|---|---|---|
| `acme.unknown_challenge` | 404 | unknown challenge |  |
| `annotation.note_empty` | 422 | note text is empty |  |
| `annotation.note_forbidden` | 403 | only the author or an administrator may delete this note |  |
| `annotation.note_invalid` | 422 | invalid note |  |
| `annotation.note_not_found` | 404 | note not found |  |
| `annotation.note_too_long` | 422 | note is too long |  |
| `annotation.notes_full` | 422 | too many notes on this certificate |  |
| `annotation.owner_email_invalid` | 422 | owner e-mail address is invalid |  |
| `annotation.owner_empty` | 422 | owner assignment has no e-mail or team |  |
| `annotation.owner_invalid` | 422 | owner assignment is invalid |  |
| `annotation.owner_team_invalid` | 422 | owner team is invalid |  |
| `annotation.owner_too_many` | 422 | too many owner e-mail addresses |  |
| `annotation.tag_invalid` | 422 | invalid tag |  |
| `annotation.tags_invalid` | 422 | tags must be a list |  |
| `annotation.tags_too_many` | 422 | too many tags |  |
| `auth.csrf_missing` | 403 | missing CSRF header |  |
| `auth.denied` | 401 | sign-in refused (for example, no allowed directory group) |  |
| `auth.directory_unavailable` | 401 | the directory could not be reached or its certificate was rejected; contact your administrator |  |
| `auth.invalid_credentials` | 401 |  |  |
| `auth.legacy_token_rejected` | 401 | this session token predates server-side sessions; sign in again | **new in 0.6.1**; no `errors.` message yet Setting 'reject_legacy_tokens' is on and the JWT has no 'sid'. |
| `auth.mfa_enrollment_required` | 403 | two-factor enrolment is required for administrators before using the application |  |
| `auth.mfa_expired` | 401 | the sign-in took too long; start again |  |
| `auth.otp_invalid` | 401 | invalid or already used code |  |
| `auth.permission_required` | 403 | the {cap} permission is required |  |
| `auth.required` | 401 | authentication required |  |
| `auth.roles_revoked` | 403 | this account no longer holds a role in CertRotate | **new in 0.6.1**; no `errors.` message yet Directory resync removed every role of the signed-in user; their session is still open until the resync revokes it (usually the next response is 401 auth.session_revoked). |
| `auth.session_invalid` | 401 | str(e) |  |
| `auth.session_revoked` | 401 | session ended (signed out, revoked or idle too long) |  |
| `auth.token_expired` | 401 | this token has expired |  |
| `auth.token_invalid` | 401 | invalid token |  |
| `auth.token_ip_denied` | 403 | this token may not be used from this address |  |
| `auth.token_owner_denied` | 403 | the owner of this token is disabled or unknown |  |
| `auth.token_revoked` | 401 | this token was revoked |  |
| `auth.too_many_attempts` | 429 | too many failed attempts; try again later |  |
| `auth.user_disabled` | 403 | this account is disabled |  |
| `bulk.empty` | 422 | select at least one request |  |
| `bulk.reason_required` | 422 | a reason is required |  |
| `bulk.too_many` | 422 | at most {BULK_MAX} requests per call |  |
| `bulk.until_invalid` | 422 | a valid date and time is required |  |
| `bulk.until_past` | 422 | the new time must be in the future |  |
| `calendar.range_invalid` | 422 | from/to are not a valid date range |  |
| `calendar.range_too_long` | 422 | the range is longer than 400 days |  |
| `calendar.tz_invalid` | 422 | unknown time zone |  |
| `certificate.ignored` | 400 | certificate is annotated certrotate.io/ignore=true |  |
| `certificate.not_found` | 404 | certificate not found |  |
| `certificate.readonly` | 400 | certificate is managed by OpenShift or has no private key; it is monitored only |  |
| `certificate.unparsable` | 400 | certificate cannot be parsed |  |
| `channel.not_found` | 404 | channel not found |  |
| `channel.type_invalid` | 422 | type must be slack, teams, webhook or email |  |
| `channel.webhook_https` | 422 | the webhook URL must use https |  |
| `channel.webhook_scheme` | 422 | the webhook URL must start with http:// or https:// |  |
| `classification.invalid` | 422 | str(e) | no `errors.` message yet |
| `cluster.kubeconfig_invalid` | 422 | str(e) | no `errors.` message yet |
| `cluster.kubeconfig_required` | 422 | kubeconfig content is required |  |
| `cluster.mode_invalid` | 422 | mode must be token, kubeconfig or incluster |  |
| `cluster.not_found` | 404 | cluster not found |  |
| `cluster.token_required` | 422 | token is required |  |
| `cluster.unavailable` | 502 | cluster is not available |  |
| `cluster.url_https` | 422 | API server URL must start with https:// |  |
| `common.bad_gateway` | 502 |  | **new in 0.6.1**; no `errors.` message yet |
| `common.bad_request` | 400 | HTTP 400 raised by the framework | **new in 0.6.1**; no `errors.` message yet |
| `common.conflict` | 409 |  | **new in 0.6.1**; no `errors.` message yet |
| `common.error` | any | any other framework HTTP error | **new in 0.6.1**; no `errors.` message yet |
| `common.forbidden` | 403 | HTTP 403 raised by the framework | **new in 0.6.1**; no `errors.` message yet |
| `common.gateway_timeout` | 504 |  | **new in 0.6.1**; no `errors.` message yet |
| `common.internal_error` | 500 | internal error | **new in 0.6.1**; no `errors.` message yet Unexpected failure; details are only in the server log. |
| `common.method_not_allowed` | 405 | method not allowed | **new in 0.6.1**; no `errors.` message yet wrong HTTP method for an existing path |
| `common.missing_fields` | 422 | missing fields: {', '.join(missing)} |  |
| `common.name_required` | 422 | name is required |  |
| `common.not_acceptable` | 406 |  | **new in 0.6.1**; no `errors.` message yet |
| `common.not_found` | 404 | not found |  |
| `common.not_implemented` | 501 |  | **new in 0.6.1**; no `errors.` message yet |
| `common.server_error` | 500 | other 5xx raised by the framework | **new in 0.6.1**; no `errors.` message yet |
| `common.timeout` | 408 |  | **new in 0.6.1**; no `errors.` message yet |
| `common.too_large` | 413 | request body too large | **new in 0.6.1**; no `errors.` message yet |
| `common.too_many_requests` | 429 |  | **new in 0.6.1**; no `errors.` message yet |
| `common.unavailable` | 503 |  | **new in 0.6.1**; no `errors.` message yet |
| `common.unsupported_media_type` | 415 |  | **new in 0.6.1**; no `errors.` message yet |
| `digest.email_required` | 422 | an email channel and recipients are required |  |
| `discovery.failed` | 502 | cluster discovery failed:  |  |
| `export.bad_column` | 422 | unknown column |  |
| `export.bad_format` | 422 | format must be csv, json or xlsx |  |
| `export.format_unavailable` | 422 | XLSX export needs the optional openpyxl package, which is not installed |  |
| `export.no_columns` | 422 | choose at least one column |  |
| `export.s3_bucket_required` | 422 | S3 bucket is required |  |
| `export.syslog_host_required` | 422 | syslog host is required |  |
| `export.webhook_required` | 422 | webhook URL is required |  |
| `findings.bad_severity` | 422 | unknown severity: {', '.join(sorted(bad))} |  |
| `import.invalid` | 422 | the imported certificate is invalid | no `errors.` message yet |
| `import.rejected` | 422 | the imported certificate failed validation |  |
| `issuer.in_use` | 409 | the issuer is used by a policy |  |
| `issuer.manual_protected` | 409 | the manual issuer cannot be removed |  |
| `issuer.not_found` | 404, 422 | issuer {issuer_id} not found |  |
| `issuer.tls_required` | 422 | TLS verification cannot be disabled |  |
| `issuer.type_invalid` | 422 | type must be one of {', '.join(issuers.REGISTRY)} |  |
| `ldap.filter_invalid` | 422 | user filter must contain {username} |  |
| `ldap.url_required` | 422 | LDAP URL and user base are required to enable LDAP |  |
| `oidc.client_auth_invalid` | 422 | client authentication must be basic or post |  |
| `oidc.disabled` | 404 | single sign-on is not enabled |  |
| `oidc.fields_required` | 422 | issuer and client ID are required to enable single sign-on |  |
| `oidc.issuer_https` | 422 | the issuer must be an https:// URL |  |
| `policy.export_format` | 422 | format must be yaml or json |  |
| `policy.import_conflict_mode` | 422 | on_conflict must be skip, update or rename |  |
| `policy.import_empty` | 422 | the file is empty |  |
| `policy.import_format` | 422 | not a CertRotate policy export |  |
| `policy.import_has_errors` | 422 | {summary['invalid']} policies are invalid; nothing was imported |  |
| `policy.import_parse` | 422 | the file is not valid YAML/JSON |  |
| `policy.import_too_large` | 422 | the file is larger than 1 MB |  |
| `policy.import_version` | 422 | unsupported export version |  |
| `policy.invalid` | 422 | str(e) | no `errors.` message yet |
| `policy.issuer_required` | 422 | an issuer is required for Auto and DryRun policies |  |
| `policy.not_found` | 404 | policy not found |  |
| `policy.simulate_days` | 422 | days must be between 1 and 365 |  |
| `request.already_decided` | 409 | you have already decided on this request |  |
| `request.already_open` | 409 | an open renewal request already exists for this certificate |  |
| `request.import_manual_only` | 409 | only manual issuer requests accept an imported certificate |  |
| `request.invalid` | 422 | str(e) | no `errors.` message yet |
| `request.key_missing` | 409 | the generated key for this request is missing |  |
| `request.needs_approval` | 409 | the request still needs approval |  |
| `request.no_csr` | 404 | no CSR for this request |  |
| `request.not_awaiting_approval` | 409 | the request is not waiting for approval |  |
| `request.not_awaiting_certificate` | 409 | the request is not waiting for a certificate |  |
| `request.not_cancellable` | 409 | the request can no longer be cancelled |  |
| `request.not_found` | 404 | request not found |  |
| `request.not_postponable` | 409 | the request cannot be postponed in this state |  |
| `request.not_ready` | 409 | the request is not ready to be applied |  |
| `request.not_retryable` | 409 | only a finished request can be retried |  |
| `request.override_admin_only` | 403 | only an administrator can override the maintenance window |  |
| `request.self_approval` | 403 | the person who requested the renewal cannot approve it |  |
| `rollback.expired` | 410 | the retention window of the previous certificate has passed |  |
| `rollback.no_previous` | 409 | no previous certificate recorded |  |
| `rollback.secret_missing` | 404 | the previous certificate secret was not found |  |
| `rule.events_required` | 422 | select at least one event |  |
| `rule.not_found` | 404 | rule not found |  |
| `scheduler.job_not_found` | 404 | job not found |  |
| `security.idle_invalid` | 422 | idle timeout must be a number of minutes |  |
| `session.not_found` | 404 | session not found |  |
| `settings.channel_unknown` | 422 | unknown channel |  |
| `settings.email_invalid` | 422 | invalid e-mail address: {bad[0][:60]} |  |
| `settings.lang_invalid` | 422 | language must be tr or en |  |
| `settings.owner_channel_invalid` | 422 | the owner e-mail channel must be an existing e-mail channel |  |
| `settings.team_invalid` | 422 | invalid team name: {str(team)[:40]} |  |
| `settings.team_routes_invalid` | 422 | team_routes must be an object |  |
| `system.db_unavailable` | 503 | database unavailable |  |
| `template.bad_channel` | 422 | template channel type is not known |  |
| `template.bad_target` | 422 | unknown channel type, language or event |  |
| `template.brace` | 422 | stray brace in template |  |
| `template.too_long` | 422 | template is too long |  |
| `template.type` | 422 | template value has the wrong type |  |
| `template.unknown_placeholder` | 422 | template uses an unknown placeholder |  |
| `token.cidr_invalid` | 422 | not a valid address range: {e} |  |
| `token.expiry_invalid` | 422 | expiry must be between 1 and {tokens.MAX_DAYS} days |  |
| `token.limit` | 409 | at most {max} active tokens per user |  |
| `token.name_invalid` | 422 | give the token a name of 1 to 80 characters |  |
| `token.not_allowed` | 403 | API tokens cannot manage sign-in credentials, sessions or tokens |  |
| `token.not_found` | 404 | token not found |  |
| `token.not_permitted` | 403 | only administrators and operators can create API tokens |  |
| `token.role_exceeds` | 403 | a token cannot hold more permissions than its owner |  |
| `token.role_invalid` | 422 | unknown role |  |
| `totp.already_enabled` | 409 | two-factor is already enabled; disable it first |  |
| `totp.code_invalid` | 422 | the code is wrong or no enrolment is pending |  |
| `totp.enforced` | 403 | two-factor is required for administrators and cannot be disabled |  |
| `totp.not_available` | 400 | this account signs in through the identity provider; configure two-factor there |  |
| `users.break_glass` | 409 | the local break-glass administrator can never be disabled |  |
| `users.directory_disabled` | 409 | LDAP is not enabled |  |
| `users.directory_unavailable` | 502 | the directory could not be searched; check Settings > LDAP |  |
| `users.filter_invalid` | 422 | unknown source |  |
| `users.last_admin` | 409 | this is the last enabled administrator and cannot be disabled |  |
| `users.not_found` | 404 | user not found |  |
| `users.query_invalid` | 422 | search text must not contain control characters |  |
| `users.query_too_long` | 422 | search text is limited to 100 characters |  |
| `users.resync_aborted` | 409 | none of the known users was found in the directory; check the user filter and base (nothing was changed) | **new in 0.6.1**; no `errors.` message yet POST /api/admin/users/resync. params: checked |
| `users.resync_busy` | 409 | a directory resync is already running | **new in 0.6.1**; no `errors.` message yet POST /api/admin/users/resync |
| `users.stub_invalid` | 422 | only directory (LDAP) users with a login name can be registered |  |
| `validation.failed` | 422 | request validation failed (detail is the list of field errors) | no `errors.` message yet |
| `view.edit_forbidden` | 403 | only the owner or an administrator can change this view |  |
| `view.filter_unknown` | 422 | unknown filter '{str(k)[:30]}' for this page |  |
| `view.filter_value_invalid` | 422 | invalid value for '{k}' |  |
| `view.filters_invalid` | 422 | filters must be an object |  |
| `view.name_invalid` | 422 | a name of 1 to 60 characters is required |  |
| `view.name_taken` | 409 | you already have a view with this name |  |
| `view.not_found` | 404 | view not found |  |
| `view.nothing_to_change` | 422 | nothing to change |  |
| `view.page_invalid` | 422 | unknown page |  |
| `view.share_admin_only` | 403 | only an administrator can share a view with everybody |  |
| `view.too_many` | 422 | at most {MAX_PER_USER} views per user |  |
