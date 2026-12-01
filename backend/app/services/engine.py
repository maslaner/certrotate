import logging
import threading
import uuid
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, UTC

from ..adapters import issuers
from ..adapters.issuers import IssuerError
from ..adapters.targets import target_for
from ..domain import certs
from ..domain import policy as P
from ..infra.http import is_connect_failure, is_transient_error
from . import annotations
from .applier import Applier

log = logging.getLogger("certrotate.engine")

OPEN = ("Requested", "PendingCA", "Issued", "AwaitingApproval", "Waiting", "Applying", "Verifying")
PHASE_OF = {"Requested": "PendingCA", "PendingCA": "PendingCA", "Issued": "Issued", "AwaitingApproval": "AwaitingApproval", "Waiting": "Waiting", "Applying": "Applying",
            "Verifying": "Verifying", "Active": "Active", "Failed": "Failed", "RolledBack": "RolledBack", "Cancelled": "", "DryRunComplete": ""}
RETRY_BACKOFF = timedelta(hours=6)
# Verification details (infra/verify.py, Applier.verify) that have a translated timeline text.
VERIFY_NOTES = {"serial matched": ("timeline.verified", None), "no verification endpoint; skipped": ("timeline.verify_skipped", None)}


class EngineError(Exception):
    """`code` is the HTTP status; `key` the stable machine-readable error id."""

    def __init__(self, message, code=400, key="request.invalid", **params):
        super().__init__(message)
        self.code = code
        self.key = key
        self.params = params


def pending_name(rid):
    return "certrotate-pending-" + rid


SUBMIT_ATTEMPTS = 3  # consecutive engine ticks a transient CA failure may last before the request is failed
POLL_ATTEMPTS = 5
REQUEST_LEASE_TTL = 600  # seconds; a crashed replica's request is picked up after this


class LeaseLost(Exception):
    """This replica can no longer prove it owns the request (lease expired or taken over): stop without side effects."""


class _Lease:
    """A request lease that is renewed while the handler runs and can be checked before every side effect.

    `held()` is conservative and uses only local time: the lease counts as held until `ttl` after the start of
    the last *successful* renewal. If the database is unreachable (partition, `docker pause`) renewals fail, the
    lease runs out locally at the same moment it expires in the database, and the handler stops before its next
    write instead of racing a replica that has taken the request over."""

    def __init__(self, db, name, holder, ttl):
        self.db, self.name, self.holder, self.ttl = db, name, holder, ttl
        self.held_until, self.lost = 0.0, False
        self.stop = threading.Event()

    def acquire(self):
        t = time.time()
        if not self.db.lease_acquire(self.name, self.holder, self.ttl):
            return False
        self.held_until = t + self.ttl
        threading.Thread(target=self._renew, name="lease-" + self.name, daemon=True).start()
        return True

    def _renew(self):
        while not self.stop.wait(self.ttl / 3):
            t = time.time()
            try:
                if self.db.lease_acquire(self.name, self.holder, self.ttl):
                    self.held_until = t + self.ttl
                else:
                    self.lost = True  # another replica owns it now
                    return
            except Exception as e:
                log.warning("renewing lease %s failed: %s", self.name, e)

    def held(self):
        return not self.lost and time.time() < self.held_until

    def release(self):
        self.stop.set()
        if not self.lost:
            try:
                self.db.lease_release(self.name, self.holder)
            except Exception:
                pass


class Engine:
    def __init__(self, repo, manager, settings, notifier=None, counters=None, sleep=time.sleep, fetch=None, http=None, workers=4):
        self.repo, self.manager, self.settings, self.notifier, self.counters = repo, manager, settings, notifier, counters
        self.sleep = sleep
        self.applier = Applier(settings, sleep, fetch)
        self.http = http
        self.pool = ThreadPoolExecutor(max_workers=workers, thread_name_prefix="engine")
        self.inflight = set()
        self.lock = threading.Lock()
        self.rid_locks = {}
        self.write_lock = threading.RLock()
        self.instance = uuid.uuid4().hex[:12]
        self.lease_ttl = REQUEST_LEASE_TTL
        self._tls = threading.local()
        self.last_tick = None
        self.last_error = None
        self.ensure_manual_issuer()

    def ensure_manual_issuer(self):
        if not self.repo.entity_get("issuer", "manual"):
            self.repo.entity_save("issuer", {"id": "manual", "name": "Manual", "type": "manual"})

    def issuer(self, issuer_id):
        ent = self.repo.entity_get("issuer", issuer_id)
        if not ent:
            raise EngineError(f"issuer {issuer_id} not found", 404, "issuer.not_found", id=issuer_id)
        ctx = issuers.Context(self.repo, self.settings.data_dir, self.http, timeout=self.settings.issuer_timeout, sleep=self.sleep)
        return issuers.build(ent, ctx), ent

    def policies(self):
        return [P.normalize(p) for p in self.repo.entity_list("policy")]

    def _cluster(self, req):
        c = self.manager.get(req["cluster"])
        if not c or not c.discovery:
            raise EngineError("cluster is not available", 502, "cluster.unavailable")
        return c

    def _emit(self, event, req, rec, **extra):
        if not self.notifier:
            return
        c = self.manager.get(req["cluster"])
        if rec:
            rec = annotations.overlay(rec, annotations.get(self.repo, req["cluster"], req["cid"]))
        ctx = {"cluster": c.name if c else req["cluster"], "cluster_id": req["cluster"], "kind": (rec or {}).get("kind", ""), "ns": (rec or {}).get("namespace", ""),
               "name": (rec or {}).get("name", ""), "owner": (rec or {}).get("owner", ""), "owner_emails": (rec or {}).get("owner_emails") or [], "owner_team": (rec or {}).get("owner_team") or "", "request": req["id"], **extra}
        base = (self.settings.public_url or "").rstrip("/")
        try:
            self.notifier.emit(event, ctx, link=f"{base}/#/renewals/{req['id']}" if base else None)
        except Exception as e:
            log.warning("notification failed: %s", e)

    def _k_event(self, req, rec, reason, message, etype="Normal"):
        c = self.manager.get(req["cluster"])
        if not c or not c.kube or not rec or rec["kind"] not in ("Route", "Secret"):
            return
        involved = {"kind": rec["kind"], "name": rec["name"], "namespace": rec["namespace"], "api_version": "route.openshift.io/v1" if rec["kind"] == "Route" else "v1"}
        try:
            c.kube.create_event(rec["namespace"], involved, reason, message, etype)
        except Exception:
            pass

    def _set(self, req, status, note="", actor="system", code=None, params=None, tl=None, **fields):
        # `tl` = (code, params) for the timeline; failures reuse their error code.
        tl_code, tl_params = tl if tl else (code, params)
        updated = self.repo.req_update(req["id"], status=status, note=note, note_code=tl_code, note_params=tl_params, **fields)
        c = self.manager.get(req["cluster"])
        if c and c.discovery and status in PHASE_OF:
            self.repo.state_update(req["cluster"], req["cid"], phase=PHASE_OF[status], error=fields.get("error"))
        if status != req["status"]:
            extra = {"code": tl_code, "params": tl_params} if tl_code else {}
            self.repo.audit(actor, f"request.{status.lower()}", req["cluster"], req["cid"], request=req["id"], note=note[:300], **extra)
        return updated

    def _fail(self, req, message, status="Failed", code="request.failed", **params):
        c = self.manager.get(req["cluster"])
        rec = c.discovery.get(req["cid"]) if c and c.discovery else None
        self._set(req, status, note=message, error=message, code=code, params=params or None, error_code=code, error_params=params)
        self._cleanup_pending(req)
        if self.counters:
            self.counters.rotation(req["cluster"], "failed")
        self._emit("rotation_failed", req, rec, detail=message)
        self._k_event(req, rec, "RotationFailed", message, "Warning")

    def _cleanup_pending(self, req):
        c = self.manager.get(req["cluster"])
        if c and c.kube:
            try:
                c.kube.delete_secret(self.settings.namespace, pending_name(req["id"]))
            except Exception:
                pass

    def create_request(self, cluster_id, cid, actor, issuer_id=None, policy_id=None, source="manual", key_algorithm=None, mode=None, note=""):
        with self.write_lock, self.repo.db.cross_lock("engine-write"):
            return self._create_request(cluster_id, cid, actor, issuer_id, policy_id, source, key_algorithm, mode, note)

    def _create_request(self, cluster_id, cid, actor, issuer_id, policy_id, source, key_algorithm, mode, note):
        c = self.manager.get(cluster_id)
        if not c or not c.discovery:
            raise EngineError("cluster not found", 404, "cluster.not_found")
        rec = c.discovery.get(cid)
        if not rec:
            raise EngineError("certificate not found", 404, "certificate.not_found")
        if rec.get("ignored"):
            raise EngineError("certificate is annotated certrotate.io/ignore=true", 400, "certificate.ignored")
        if rec.get("readonly") or not rec.get("rotatable", True):
            raise EngineError("certificate is managed by OpenShift or has no private key; it is monitored only", 400, "certificate.readonly")
        if rec.get("status") == "invalid":
            raise EngineError("certificate cannot be parsed", 400, "certificate.unparsable")
        if self.repo.req_list(cluster=cluster_id, cid=cid, statuses=OPEN, limit=1):
            raise EngineError("an open renewal request already exists for this certificate", 409, "request.already_open")
        pols = self.policies()
        pol = next((p for p in pols if p["id"] == policy_id), None) if policy_id else P.best_policy(pols, rec, cluster_id)
        if policy_id and not pol:
            raise EngineError("policy not found", 404, "policy.not_found")
        issuer_id = issuer_id or (pol or {}).get("issuer_id") or "manual"
        self.issuer(issuer_id)
        req = self.repo.req_create(cluster_id, cid, "Requested", source=source, requested_by=actor, issuer_id=issuer_id, policy=pol, policy_id=(pol or {}).get("id"),
                                   key_algorithm=key_algorithm or (pol or {}).get("key_algorithm") or self.settings.key_algorithm, mode=mode or (pol or {}).get("mode") or "Manual",
                                   old_serial=rec["serial"], subject=rec["subject"], sans=rec["sans"], kind=rec["kind"], namespace=rec["namespace"], cert_name=rec["name"], note=note)
        self.repo.state_update(cluster_id, cid, phase="PendingCA", error=None)
        self.repo.audit(actor, "request.created", cluster_id, cid, request=req["id"], issuer=issuer_id, policy=(pol or {}).get("name"), source=source)
        return req

    def h_requested(self, req):
        c = self._cluster(req)
        rec = c.discovery.get(req["cid"])
        if not rec:
            return self._fail(req, "certificate no longer exists", code="certificate.gone")
        adapter, ent = self.issuer(req["issuer_id"])
        if req.get("submit_started") and not req.get("issuer_request_id") and ent["type"] != "manual":
            return self._fail(req, "an earlier attempt to submit this request was interrupted and the CA may already have it; check the CA for a pending request, then retry",
                              code="issuer.submit_unknown")
        key = certs.generate_key(req["key_algorithm"])
        csr = certs.build_csr(key, rec["subject"], rec["sans"])
        c.kube.ensure_namespace(self.settings.namespace)
        c.kube.apply_secret(self.settings.namespace, pending_name(req["id"]), {"key": certs.b64e(certs.key_pem(key)), "csr": certs.b64e(csr)},
                            annotations={"certrotate.io/certificate": req["cid"], "certrotate.io/request": req["id"], "certrotate.io/sans": ",".join(rec["sans"])}, labels={"app": "certrotate"})
        cn = next((s[4:] for s in rec["sans"] if s.startswith("DNS:")), rec["subject"])
        hint = {"common_name": cn, "sans": rec["sans"], "username": f"certrotate-{req['id']}"}
        external = ent["type"] != "manual"
        if external:
            # Write-ahead marker: if we die between the CA call and recording its answer we must not ask the CA again blindly.
            self.repo.req_update(req["id"], submit_started=datetime.now(UTC).isoformat())
        self._fence()
        try:
            rid = adapter.submit(csr, hint)
        except Exception as e:
            reached = not (getattr(e, "transient", False) or (not isinstance(e, IssuerError) and is_connect_failure(e)))
            if isinstance(e, IssuerError) and not getattr(e, "transient", False):
                return self._fail(req, f"issuer refused the request: {e}", code="issuer.refused", detail=str(e))
            if not isinstance(e, IssuerError) and not is_transient_error(e):
                raise
            if reached:
                # Read timeout / connection dropped mid-request: the CA may have accepted it. Do not submit twice.
                return self._fail(req, f"the CA did not answer in time and may have received the request: {e}", code="issuer.no_answer", detail=str(e))
            # The CA was down or refused to take the request (the HTTP layer already retried): nothing was processed.
            # Keep the request in Requested and try again on the next ticks, but give up after SUBMIT_ATTEMPTS.
            n = req.get("submit_errors", 0) + 1
            if n >= SUBMIT_ATTEMPTS:
                return self._fail(req, f"issuer is unreachable: {e}", code="issuer.unreachable", detail=str(e))
            self.repo.req_update(req["id"], submit_errors=n, submit_started=None)
            return
        timeout = int(ent.get("timeout_minutes") or (20160 if ent["type"] == "manual" else 120))
        # The CA has answered: this is the one write that must not be lost to a short database outage.
        self._persist(lambda: self._set(req, "PendingCA", note=f"submitted to {ent['name']}", tl=("timeline.submitted", {"issuer": ent["name"]}), csr=csr, issuer_request_id=rid,
                                        poll_errors=0, submit_started=None, deadline=(datetime.now(UTC) + timedelta(minutes=timeout)).isoformat()))

    def _check(self, req, leaf, rest, key, rec):
        errors = []
        if certs.public_der(key) != certs.public_der(leaf):
            errors.append("certificate public key does not match the generated private key")
        want = set(req.get("sans") or [])
        if set(certs.sans(leaf)) != want:
            errors.append(f"SAN mismatch: expected {sorted(want)}, got {certs.sans(leaf)}")
        now = datetime.now(UTC)
        renew = (req.get("policy") or {}).get("renew_before_days", self.settings.renew_before_days)
        if certs.not_after(leaf) <= now:
            errors.append("certificate is already expired")
        elif (certs.not_after(leaf) - now).days <= renew:
            errors.append("certificate validity is not longer than the renew window")
        if certs.not_before(leaf) > now + timedelta(minutes=5):
            errors.append("certificate is not yet valid")
        if not certs.chain_ok(leaf, rest, self._cluster(req).discovery.roots()):
            errors.append("certificate chain does not verify")
        return errors

    def _pending_key(self, req):
        c = self._cluster(req)
        sec = c.kube.get_secret(self.settings.namespace, pending_name(req["id"]))
        if not sec:
            raise EngineError("the generated key for this request is missing", 409, "request.key_missing")
        text = certs.b64d(sec["data"]["key"]).decode()
        return certs.load_key(text), text

    def h_pendingca(self, req):
        adapter, ent = self.issuer(req["issuer_id"])
        try:
            res = adapter.poll(req["issuer_request_id"])
        except IssuerError as e:
            n = req.get("poll_errors", 0) + 1
            if n >= POLL_ATTEMPTS:
                return self._fail(req, f"issuer polling failed: {e}", code="issuer.poll_failed", detail=str(e))
            self.repo.req_update(req["id"], poll_errors=n)
            return
        except Exception as e:
            n = req.get("poll_errors", 0) + 1
            if n >= POLL_ATTEMPTS:
                return self._fail(req, f"issuer is unreachable: {e}", code="issuer.unreachable", detail=str(e))
            self.repo.req_update(req["id"], poll_errors=n)
            return
        if res.status == "rejected":
            return self._fail(req, res.detail or "the CA rejected the request", code="issuer.rejected", detail=res.detail or "")
        if req.get("poll_errors"):
            # Failures must be consecutive to count: a flapping CA that answers in between keeps the request alive.
            self.repo.req_update(req["id"], poll_errors=0)
        if res.status == "pending":
            if req.get("deadline") and datetime.fromisoformat(req["deadline"]) < datetime.now(UTC):
                return self._fail(req, "the CA did not answer within the allowed time", code="issuer.timeout")
            return
        c = self._cluster(req)
        rec = c.discovery.get(req["cid"]) or {}
        try:
            leaf, rest, info = certs.parse_bundle(res.chain_pem, None, c.discovery.roots())
            key, _ = self._pending_key(req)
        except (certs.CertError, EngineError) as e:
            return self._fail(req, str(e), code="certificate.invalid_issued", detail=str(e))
        errors = self._check(req, leaf, rest, key, rec)
        if errors:
            return self._fail(req, "; ".join(errors), code="certificate.check_failed", errors="; ".join(errors))
        self._set(req, "Issued", note=f"certificate issued, serial {info['serial']}", tl=("timeline.issued", {"serial": info["serial"]}), chain_pem=res.chain_pem, new_serial=info["serial"], new_not_after=info["not_after"], chain_valid=info["chain_valid"], poll_errors=0)

    def _plan(self, req, rec, c):
        plan = {"target": f"{rec['kind']} {rec['namespace']}/{rec['name']}", "action": "patch spec.tls" if rec["kind"] == "Route" else "update tls.crt and tls.key",
                "old_serial": rec["serial"], "new_serial": req.get("new_serial"), "new_not_after": req.get("new_not_after"), "chain_valid": req.get("chain_valid"),
                "verify_endpoint": rec.get("verify"), "operators": rec.get("operators", []), "restart_consumers": []}
        if rec["kind"] == "Secret" and (req.get("policy") or {}).get("post_apply", {}).get("restart_consumers", True):
            try:
                plan["restart_consumers"] = [f"{k}/{n}" for k, n in c.kube.consumers_of_secret(rec["namespace"], rec["name"])]
            except Exception:
                pass
        return plan

    def h_issued(self, req):
        c = self._cluster(req)
        rec = c.discovery.get(req["cid"])
        if not rec:
            return self._fail(req, "certificate no longer exists", code="certificate.gone")
        plan = self._plan(req, rec, c)
        if req["mode"] == "DryRun":
            self._set(req, "DryRunComplete", note="dry run finished; nothing was changed", tl=("timeline.dry_run", None), plan=plan)
            self._cleanup_pending(req)
            self.repo.audit(req["requested_by"], "request.dry_run", req["cluster"], req["cid"], request=req["id"], plan=plan)
            return
        pol = req.get("policy") or {}
        required = bool((pol.get("approval") or {}).get("required")) or bool(rec.get("critical"))
        if not required:
            return self._set(req, "Waiting", note="no approval required", tl=("timeline.no_approval", None), plan=plan, approval={"required": False, "state": "not_required", "decisions": []})
        ap = pol.get("approval") or {}
        approval = {"required": True, "state": "pending", "needed": ap.get("min_approvals", 1), "decisions": [],
                    "expires_at": (datetime.now(UTC) + timedelta(hours=ap.get("expires_hours", 72))).isoformat(), "reason": "critical" if rec.get("critical") else "policy"}
        self._set(req, "AwaitingApproval", note="waiting for approval", tl=("timeline.awaiting_approval", None), plan=plan, approval=approval)
        self._emit("approval_requested", req, rec)

    def h_awaiting(self, req):
        ap = req["approval"]
        if ap["state"] == "approved":
            return self._set(req, "Waiting", note="approved", tl=("timeline.approved", None))
        if ap["state"] == "rejected":
            self._cleanup_pending(req)
            return self._set(req, "Cancelled", note="rejected", code="approval.rejected")
        if datetime.fromisoformat(ap["expires_at"]) < datetime.now(UTC):
            self._cleanup_pending(req)
            self._set(req, "Cancelled", note="approval expired", error="approval expired", code="approval.expired", error_code="approval.expired")

    def decide(self, rid, actor, decision, comment=""):
        with self.write_lock, self.repo.db.cross_lock("engine-write"):
            return self._decide(rid, actor, decision, comment)

    def _decide(self, rid, actor, decision, comment):
        req = self.repo.req_get(rid)
        if not req:
            raise EngineError("request not found", 404, "request.not_found")
        if req["status"] != "AwaitingApproval":
            raise EngineError("the request is not waiting for approval", 409, "request.not_awaiting_approval")
        if actor == req["requested_by"] and not self.settings.allow_self_approval:
            raise EngineError("the person who requested the renewal cannot approve it", 403, "request.self_approval")
        ap = req["approval"]
        if any(d["by"] == actor for d in ap["decisions"]):
            raise EngineError("you have already decided on this request", 409, "request.already_decided")
        ap["decisions"].append({"by": actor, "decision": decision, "at": datetime.now(UTC).isoformat(), "comment": comment})
        if decision == "reject":
            ap["state"] = "rejected"
        elif sum(1 for d in ap["decisions"] if d["decision"] == "approve") >= ap["needed"]:
            ap["state"] = "approved"
        self.repo.req_update(rid, approval=ap, note=f"{actor}: {decision}", note_code=f"timeline.decision_{decision}", note_params={"actor": actor})
        self.repo.audit(actor, f"approval.{decision}", req["cluster"], req["cid"], request=rid, comment=comment[:300])
        rec = self.manager.get(req["cluster"]).discovery.get(req["cid"]) if self.manager.get(req["cluster"]) else None
        self._emit("approval_decided", req, rec, decision="approved" if decision == "approve" else "rejected", actor=actor)
        self.advance(rid)
        return self.repo.req_get(rid)

    def h_waiting(self, req):
        now = datetime.now(UTC)
        if req.get("not_before") and datetime.fromisoformat(req["not_before"]) > now:
            return
        if req["mode"] == "Manual" and not req.get("apply_now"):
            return
        window = (req.get("policy") or {}).get("window") or {}
        if not req.get("override_window") and not P.window_open(window, now):
            nxt = P.next_open(window, now)
            if nxt and req.get("scheduled_for") != nxt.isoformat():
                self.repo.req_update(req["id"], scheduled_for=nxt.isoformat())
            return
        self._set(req, "Applying", note="starting apply", tl=("timeline.apply_start", None))

    def h_apply(self, req):
        c = self._cluster(req)
        rec = c.discovery.get(req["cid"])
        if not rec:
            return self._fail(req, "certificate no longer exists", code="certificate.gone")
        pol = req.get("policy") or {}
        post = pol.get("post_apply") or {}
        retries = int(post.get("verify_retries", self.settings.verify_retries))
        vtimeout = int(post.get("verify_timeout", self.settings.verify_timeout))
        try:
            leaf, rest, _ = certs.parse_bundle(req["chain_pem"])
            key, key_text = self._pending_key(req)
        except Exception as e:
            return self._fail(req, f"cannot prepare the new bundle: {e}", code="apply.prepare_failed", detail=str(e))
        bundle = {"cert": certs.pem(leaf), "key": key_text, "ca": "".join(certs.pem(x) for x in rest)}
        target = target_for(rec)
        try:
            current = target.read(c.kube, rec)
        except Exception as e:
            return self._fail(req, f"cannot read the current certificate: {e}", code="apply.read_failed", detail=str(e))
        try:
            cur_serial = certs.load_chain(current["cert"])[0].serial_number if current["cert"] else None
        except Exception:
            cur_serial = None
        already = cur_serial == leaf.serial_number
        if not already:
            if not req.get("previous"):
                previous = self.applier.save_previous(c.kube, c.id, rec, current, self.settings.namespace)
                self.repo.req_update(req["id"], previous=previous)
                self.repo.state_update(req["cluster"], req["cid"], previous=previous)
                req["previous"] = previous
            self._fence()
            self.repo.audit(req["requested_by"], "apply.started", req["cluster"], req["cid"], request=req["id"], old_serial=rec["serial"], new_serial=req["new_serial"])
            self._k_event(req, rec, "RotationStarted", f"applying certificate {req['new_serial']}")
            try:
                self.applier.write(c.kube, rec, bundle)
            except Exception as e:
                self.repo.audit("system", "apply.failed", req["cluster"], req["cid"], request=req["id"], error=str(e)[:300])
                return self._fail(req, f"apply failed: {e}", code="apply.failed", detail=str(e))
        restarted = req.get("restarted", [])
        if not already and rec["kind"] == "Secret" and post.get("restart_consumers", True):
            restarted = self.applier.restart_consumers(c.kube, rec)
        self._set(req, "Verifying", note="verifying", tl=("timeline.verifying", None), restarted=restarted)
        op_ok, op_detail = self.applier._wait(c.kube, rec)
        verified, detail = (None, "skipped because the cluster operators are not healthy") if not op_ok else self.applier.verify(rec, leaf.serial_number, retries, vtimeout, 3)
        if not op_ok or verified is False:
            reason = op_detail if not op_ok else detail
            return self._rollback_request(req, c, rec, target, reason)
        now = datetime.now(UTC).isoformat()
        last = {"at": now, "by": req["requested_by"], "approved_by": [d["by"] for d in (req.get("approval") or {}).get("decisions", []) if d["decision"] == "approve"],
                "old_serial": req["old_serial"], "new_serial": req["new_serial"], "verified": verified, "detail": detail, "restarted": restarted, "request": req["id"], "issuer": req["issuer_id"]}
        self._set(req, "Active", note=detail, tl=VERIFY_NOTES.get(detail), verified=verified, result=last)
        self.repo.state_update(req["cluster"], req["cid"], phase="Active", serial=req["new_serial"], lastRotation=last, error=None, previous=req.get("previous"))
        self._cleanup_pending(req)
        self.repo.audit(req["requested_by"], "rotated", req["cluster"], req["cid"], request=req["id"], old_serial=req["old_serial"], new_serial=req["new_serial"], verified=verified,
                        approved_by=last["approved_by"], issuer=req["issuer_id"], restarted=restarted)
        if self.counters:
            self.counters.rotation(req["cluster"], "success")
        self._emit("rotation_succeeded", req, rec, serial=req["new_serial"])
        self._k_event(req, rec, "RotationSucceeded", f"certificate renewed, serial {req['new_serial']}")
        self.manager.refresh_one(c)

    def _rollback_request(self, req, c, rec, target, reason):
        prev = req.get("previous")
        sec = c.kube.get_secret(self.settings.namespace, prev["secret"]) if prev else None
        if not sec:
            return self._fail(req, f"verification failed ({reason}) and no previous certificate is available to restore", code="rollback.unavailable", reason=reason)
        old = {k: certs.b64d(sec["data"].get(k)).decode() for k in ("cert", "key", "ca")}
        self._fence()
        try:
            self.applier.write(c.kube, rec, old)
            self.applier._wait(c.kube, rec)
        except Exception as e:
            self.repo.audit("system", "rollback.failed", req["cluster"], req["cid"], request=req["id"], error=str(e)[:300], code="rollback.failed", params={"detail": str(e)[:300]})
            return self._fail(req, f"verification failed ({reason}) and the rollback also failed: {e}", code="rollback.failed", reason=reason, detail=str(e))
        self._set(req, "RolledBack", note=reason, error=reason, code="request.rolled_back", params={"reason": reason}, error_code="request.rolled_back", error_params={"reason": reason})
        self.repo.audit("system", "rolled_back", req["cluster"], req["cid"], request=req["id"], reason=reason[:300], code="request.rolled_back", params={"reason": reason[:300]})
        self._cleanup_pending(req)
        if self.counters:
            self.counters.rotation(req["cluster"], "rolled_back")
        self._emit("rotation_rolled_back", req, rec, detail=reason)
        self._k_event(req, rec, "RotationRolledBack", reason, "Warning")

    HANDLERS = {"Requested": "h_requested", "PendingCA": "h_pendingca", "Issued": "h_issued", "AwaitingApproval": "h_awaiting", "Waiting": "h_waiting", "Applying": "h_apply", "Verifying": "h_apply"}

    def _rid_lock(self, rid):
        with self.lock:
            return self.rid_locks.setdefault(rid, threading.Lock())

    def advance(self, rid):
        lk = self._rid_lock(rid)
        if not lk.acquire(blocking=False):
            return self.repo.req_get(rid)
        db = self.repo.db
        try:
            # On a shared database another replica may be driving the same request: take a lease row too,
            # renew it while we work and check it before every side effect (see _Lease / _fence).
            if not db.shared:
                return self._advance(rid)
            held = _Lease(db, f"request:{rid}", self.instance, self.lease_ttl)
            if not held.acquire():
                return self.repo.req_get(rid)
            self._tls.lease = held
            try:
                return self._advance(rid)
            finally:
                self._tls.lease = None
                held.release()
        finally:
            lk.release()

    def _persist(self, fn):
        """Run a state write that must not be lost, retrying while the database is unreachable and the lease is still ours."""
        give_up = time.monotonic() + max(60, self.lease_ttl)
        while True:
            try:
                return fn()
            except Exception as e:
                self._fence()  # lease gone: stop retrying (LeaseLost)
                if time.monotonic() > give_up:
                    raise
                log.warning("state write failed, retrying: %s", e)
                time.sleep(1)

    def _fence(self):
        """Raise LeaseLost unless this thread still owns its request (no-op on SQLite). Call before external side effects."""
        held = getattr(self._tls, "lease", None)
        if held is not None and not held.held():
            raise LeaseLost()

    def _advance(self, rid):
        for _ in range(12):
            req = self.repo.req_get(rid)
            if not req or req["status"] not in self.HANDLERS:
                return req
            before = req["status"]
            try:
                self._fence()
                getattr(self, self.HANDLERS[before])(req)
            except LeaseLost:
                log.warning("request %s: lease lost in %s, leaving it to the replica that owns it", rid, before)
                return self.repo.req_get(rid)
            except EngineError as e:
                self._fail(req, str(e), code=e.key, **e.params)
            except IssuerError as e:
                self._fail(req, f"issuer error: {e}", code="issuer.error", detail=str(e))
            except Exception as e:
                log.exception("request %s failed in %s", rid, before)
                self._fail(req, f"unexpected error: {e}", code="request.unexpected", detail=str(e))
            after = self.repo.req_get(rid)
            if after["status"] == before:
                return after
        return self.repo.req_get(rid)

    def _run(self, rid):
        try:
            self.advance(rid)
        finally:
            with self.lock:
                self.inflight.discard(rid)

    def dispatch(self, rid):
        with self.lock:
            if rid in self.inflight:
                return False
            self.inflight.add(rid)
        self.pool.submit(self._run, rid)
        return True

    def import_certificate(self, rid, actor, cert_pem, chain_pem=None):
        req = self.repo.req_get(rid)
        if not req:
            raise EngineError("request not found", 404, "request.not_found")
        if req["status"] != "PendingCA":
            raise EngineError("the request is not waiting for a certificate", 409, "request.not_awaiting_certificate")
        adapter, ent = self.issuer(req["issuer_id"])
        if ent["type"] != "manual":
            raise EngineError("only manual issuer requests accept an imported certificate", 409, "request.import_manual_only")
        c = self._cluster(req)
        pem = (cert_pem.strip() + "\n" + (chain_pem or "").strip()).strip() + "\n"
        try:
            leaf, rest, info = certs.parse_bundle(pem, None, c.discovery.roots())
        except certs.CertError as e:
            raise EngineError(str(e), 422, "import.invalid")
        key, _ = self._pending_key(req)
        errors = self._check(req, leaf, rest, key, c.discovery.get(req["cid"]) or {})
        if errors:
            self.repo.audit(actor, "import.rejected", req["cluster"], req["cid"], request=rid, errors=errors)
            raise EngineError("; ".join(errors), 422, "import.rejected", errors="; ".join(errors))
        adapter.provide(req["issuer_request_id"], pem)
        self.repo.audit(actor, "import.accepted", req["cluster"], req["cid"], request=rid, serial=info["serial"])
        return self.advance(rid)

    def start_apply(self, rid, actor, override_window=False):
        req = self.repo.req_get(rid)
        if not req:
            raise EngineError("request not found", 404, "request.not_found")
        if req["status"] not in ("Issued", "AwaitingApproval", "Waiting"):
            raise EngineError("the request is not ready to be applied", 409, "request.not_ready")
        if req["status"] == "AwaitingApproval":
            raise EngineError("the request still needs approval", 409, "request.needs_approval")
        self.repo.req_update(rid, apply_now=True, override_window=bool(override_window), note=f"apply requested by {actor}", note_code="timeline.apply_requested", note_params={"actor": actor})
        self.repo.audit(actor, "request.apply_requested", req["cluster"], req["cid"], request=rid, override_window=bool(override_window))
        return self.advance(rid)

    def cancel(self, rid, actor):
        req = self.repo.req_get(rid)
        if not req:
            raise EngineError("request not found", 404, "request.not_found")
        if req["status"] in ("Applying", "Verifying") or req["status"] not in OPEN:
            raise EngineError("the request can no longer be cancelled", 409, "request.not_cancellable")
        self._cleanup_pending(req)
        self._set(req, "Cancelled", note=f"cancelled by {actor}", tl=("timeline.cancelled", {"actor": actor}), actor=actor)
        return self.repo.req_get(rid)

    def postpone(self, rid, actor, until_iso):
        req = self.repo.req_get(rid)
        if not req or req["status"] not in ("Issued", "AwaitingApproval", "Waiting"):
            raise EngineError("the request cannot be postponed in this state", 409, "request.not_postponable")
        datetime.fromisoformat(until_iso)
        self.repo.req_update(rid, not_before=until_iso, note=f"postponed by {actor} until {until_iso}", note_code="timeline.postponed", note_params={"actor": actor, "until": until_iso})
        self.repo.audit(actor, "request.postponed", req["cluster"], req["cid"], request=rid, until=until_iso)
        return self.repo.req_get(rid)

    def retry(self, rid, actor):
        req = self.repo.req_get(rid)
        if not req or req["status"] not in ("Failed", "RolledBack", "Cancelled"):
            raise EngineError("only a finished request can be retried", 409, "request.not_retryable")
        return self.create_request(req["cluster"], req["cid"], actor, req["issuer_id"], req.get("policy_id"), "manual", req["key_algorithm"], req["mode"])

    def rollback(self, cluster_id, cid, actor):
        c = self.manager.get(cluster_id)
        if not c or not c.discovery:
            raise EngineError("cluster not found", 404, "cluster.not_found")
        rec = c.discovery.get(cid)
        prev = self.repo.state_get(cluster_id, cid).get("previous")
        if not rec or not prev:
            raise EngineError("no previous certificate recorded", 409, "rollback.no_previous")
        if datetime.fromisoformat(prev["keep_until"]) < datetime.now(UTC):
            raise EngineError("the retention window of the previous certificate has passed", 410, "rollback.expired")
        sec = c.kube.get_secret(self.settings.namespace, prev["secret"])
        if not sec:
            raise EngineError("the previous certificate secret was not found", 404, "rollback.secret_missing")
        bundle = {k: certs.b64d(sec["data"].get(k)).decode() for k in ("cert", "key", "ca")}
        self.applier.write(c.kube, rec, bundle)
        self.repo.state_update(cluster_id, cid, phase="RolledBack", serial=prev["serial"])
        self.repo.audit(actor, "rolled_back.manual", cluster_id, cid, restored_serial=prev["serial"])
        return {"phase": "RolledBack", "restored_serial": prev["serial"]}

    def auto_create(self, limit=20):
        pols = [p for p in self.policies() if p["enabled"] and p["mode"] in ("Auto", "DryRun")]
        if not pols:
            return 0
        made = 0
        now = datetime.now(UTC)
        for c in self.manager.active():
            for rec in c.discovery.list():
                if made >= limit:
                    return made
                if rec.get("ignored") or rec.get("readonly") or not rec.get("rotatable", True) or rec.get("status") == "invalid":
                    continue
                pol = P.best_policy(pols, rec, c.id)
                if not pol or not P.due(rec, pol, now):
                    continue
                recent = self.repo.req_list(cluster=c.id, cid=rec["id"], limit=1)
                if recent:
                    last = recent[0]
                    if last["status"] in OPEN:
                        continue
                    if last["status"] == "DryRunComplete" and last.get("old_serial") == rec["serial"]:
                        continue
                    if last["status"] == "Active" and last.get("old_serial") == rec["serial"] and datetime.fromisoformat(last["updated_at"]) > now - timedelta(hours=1):
                        continue
                    if last["status"] in ("Failed", "RolledBack") and datetime.fromisoformat(last["updated_at"]) > now - RETRY_BACKOFF:
                        continue
                try:
                    self.create_request(c.id, rec["id"], f"policy:{pol['name']}", pol["issuer_id"], pol["id"], "policy")
                    made += 1
                except EngineError as e:
                    log.info("auto request skipped for %s: %s", rec["id"], e)
        return made

    def reap_stuck(self, now=None):
        """Fail requests that cannot make progress, so none stays in PendingCA/Applying forever.

        Normal recovery needs no reaper: after a crash `tick` re-dispatches every open request and each
        handler is idempotent (Applying compares the served serial first). The reaper covers what that
        cannot: a worker hung inside a call, or a handler that keeps failing without changing state."""
        now = now or datetime.now(UTC)
        limit = timedelta(minutes=self.settings.stuck_minutes)
        failed = 0
        for req in self.repo.req_list(statuses=("Requested", "PendingCA", "Issued", "Applying", "Verifying"), limit=500):
            entered = next((datetime.fromisoformat(e["at"]) for e in reversed(req.get("timeline") or []) if e.get("phase") == req["status"]), None) or datetime.fromisoformat(req["created_at"])
            if req["status"] == "PendingCA":
                # The CA deadline normally fails it; this is the backstop when polling itself never returns.
                dl = datetime.fromisoformat(req["deadline"]) if req.get("deadline") else None
                if not dl or now < dl + limit:
                    continue
                code, msg = "issuer.timeout", "the CA did not answer within the allowed time"
            else:
                last = datetime.fromisoformat(req["updated_at"])
                if now - max(entered, last) < limit:
                    continue
                code, msg = "request.stuck", f"the request made no progress in {req['status']} for {self.settings.stuck_minutes} minutes"
            log.warning("request %s failed by the reaper: %s", req["id"], msg)
            self._fail(req, msg, code=code, minutes=self.settings.stuck_minutes)
            failed += 1
        return failed

    def tick(self):
        self.last_tick = datetime.now(UTC).isoformat()
        try:
            self.reap_stuck()
            self.auto_create()
            for req in self.repo.req_list(statuses=OPEN, limit=500):
                self.dispatch(req["id"])
            self.cleanup_previous()
            self.last_error = None
        except Exception as e:
            self.last_error = str(e)
            log.exception("engine tick failed")

    def cleanup_previous(self):
        now = datetime.now(UTC)
        for c in self.manager.active():
            for cid, st in self.repo.state_all(c.id).items():
                prev = st.get("previous")
                if prev and datetime.fromisoformat(prev["keep_until"]) < now:
                    try:
                        c.kube.delete_secret(self.settings.namespace, prev["secret"])
                    except Exception:
                        continue
                    self.repo.state_update(c.id, cid, previous=None)
                    self.repo.audit("system", "previous.expired", c.id, cid)
