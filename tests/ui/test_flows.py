"""Flow tests: broken audit chain, bulk queue actions and the renewal wizard."""
import os
import re
import sqlite3
import urllib.parse

from conftest import SERVER_DB_DIR


def open_candidates(s, n):
    """Renewable, non-critical certificates without an open request (safe for any role to renew)."""
    st, certs = s.api("get", "/api/certificates")
    out = [c for c in certs if c["rotatable"] and not c["readonly"] and not c["ignored"] and not c["request"] and not c["critical"]]
    assert len(out) >= n, "demo data should contain enough renewable certificates"
    return out[:n]


# ---------------------------------------------------------------- (a) audit chain
def test_broken_audit_chain_is_reported_and_recovers(make_session):
    s = make_session("admin")
    db = os.path.join(SERVER_DB_DIR["path"], "certrotate.db")
    con = sqlite3.connect(db, timeout=10)
    seq, actor = con.execute("SELECT seq, actor FROM audit ORDER BY seq LIMIT 1 OFFSET 3").fetchone()
    try:
        con.execute("UPDATE audit SET actor=? WHERE seq=?", (actor + "-tampered", seq))
        con.commit()
        s.goto("audit")
        s.page.get_by_role("button", name="Verify integrity").click()
        s.page.wait_for_selector(".alert-bad")
        box = s.page.inner_text(".alert-bad")
        assert "Audit chain is broken" in box
        assert f"record {seq}" in box and "3 valid records" in box
        assert s.page.locator(".alert-ok").count() == 0
        st, r = s.api("get", "/api/audit/verify")
        assert r["ok"] is False and r["broken_at"] == seq
    finally:
        con.execute("UPDATE audit SET actor=? WHERE seq=?", (actor, seq))
        con.commit()
        con.close()
    # once restored the next check is green again and replaces the red box
    s.page.get_by_role("button", name="Verify integrity").click()
    s.page.wait_for_selector(".alert-ok")
    assert s.page.locator(".alert-bad").count() == 0


# ---------------------------------------------------------------- (b) bulk queue actions
def select_rows(s, keys):
    for k in keys:
        s.page.locator(f'tbody tr[data-key="{k}"] input[type=checkbox]').check()


def test_bulk_start_then_cancel_from_queue(make_session):
    s = make_session("operator")
    cands = open_candidates(s, 2)
    uids = [c["uid"] for c in cands]
    s.goto("renewals")
    assert s.page.locator(".bulkbar").is_hidden()
    select_rows(s, uids)
    bar = s.page.locator(".bulkbar")
    assert bar.is_visible() and "2 selected" in bar.inner_text()
    bar.get_by_role("button", name="Start renewal for selected").click()
    s.page.wait_for_selector(".modal")
    s.page.locator(".modal-foot").get_by_role("button", name="Start renewal").click()
    s.page.wait_for_selector(".toast:has-text('2 renewal requests created')")
    s.page.wait_for_selector(".modal", state="detached")
    st, reqs = s.api("get", "/api/requests?limit=1000")
    created = [r for r in reqs if r["cid"] in {c["id"] for c in cands}]
    assert len(created) == 2
    # the selection is cleared and the new requests live in the "Awaiting CA" queue (manual issuer)
    assert s.page.locator(".bulkbar").is_hidden()
    s.page.get_by_role("tab", name=re.compile("Awaiting CA")).click()
    ids = [r["id"] for r in created]
    select_rows(s, ids)
    s.page.locator(".bulkbar").get_by_role("button", name="Cancel", exact=True).click()
    s.page.wait_for_selector(".modal")
    s.page.locator(".modal-foot").get_by_role("button", name="Cancel").last.click()
    s.page.wait_for_selector(".toast:has-text('2 requests cancelled')")
    for rid in ids:
        st, r = s.api("get", f"/api/requests/{rid}")
        assert r["status"] == "Cancelled", r["status"]
    assert s.page.locator(f'tbody tr[data-key="{ids[0]}"]').count() == 0


def test_bulk_selection_select_all_and_clear(make_session):
    s = make_session("operator")
    s.goto("renewals")
    rows = s.page.locator("#main tbody tr")
    n = rows.count()
    assert n >= 1
    s.page.get_by_label("Select all rows").check()
    assert f"{n} selected" in s.page.inner_text(".bulkbar")
    assert s.page.locator("tbody tr.row-selected").count() == n
    s.page.locator(".bulkbar").get_by_role("button", name="Clear selection").click()
    assert s.page.locator(".bulkbar").is_hidden()
    assert s.page.locator("tbody tr.row-selected").count() == 0


def test_viewer_has_no_bulk_actions(make_session):
    s = make_session("viewer")
    s.goto("renewals")
    assert s.page.locator("tbody input[type=checkbox]").count() == 0
    assert s.page.get_by_role("link", name="Start renewal").count() == 0


# ---------------------------------------------------------------- (c) renewal wizard
def test_wizard_creates_request_from_start_to_confirm(make_session):
    s = make_session("operator")
    c = open_candidates(s, 1)[0]
    s.goto("renewals/new")
    p = s.page
    p.wait_for_selector(".pick-list .pick")
    assert p.locator(".steps li.is-current").inner_text().strip().endswith("Certificate")
    assert p.get_by_role("button", name="Next").is_disabled()
    p.get_by_label("Search", exact=True).fill(c["name"])
    p.locator(".pick", has_text=f"{c['namespace']}/{c['name']}").first.click()
    assert p.get_by_role("button", name="Next").is_enabled()
    p.get_by_role("button", name="Next").click()
    p.wait_for_selector(".segmented, [role=radiogroup]")
    assert p.locator(".steps li.is-current").count() == 1
    p.get_by_role("button", name="Back").click()
    assert p.locator(".pick input:checked").count() == 1, "selection must survive going back"
    p.get_by_role("button", name="Next").click()
    p.get_by_role("button", name="Next").click()
    p.wait_for_selector(".plan-list")
    review = p.inner_text("#main")
    assert f"{c['namespace']}/{c['name']}" in review
    p.get_by_role("button", name="Create request").click()
    p.wait_for_url(re.compile(r"#/renewals/rq-"))
    s.ready()
    rid = urllib.parse.unquote(p.url.split("#/renewals/")[1])
    st, r = s.api("get", f"/api/requests/{rid}")
    assert st == 200 and r["cluster"] == c["cluster"]
    p.wait_for_selector(".toast:has-text('Renewal request created')")
    # the certificate now shows an open request, so the wizard lists it as unavailable
    s.goto("renewals/new")
    p.wait_for_selector(".pick-list .pick")
    assert p.locator(".pick.is-disabled", has_text=c["name"]).count() >= 1


# ---------------------------------------------------------------- (d) bulk approve / postpone with per-item results
class ApprovalSetup:
    """Temporary policy that forces approval, plus requests made by different users. Cleans up after itself."""

    def __init__(self, make_session, n_ops=2, n_approver=1):
        self.admin = make_session("admin")
        self.ops = make_session("operator")
        self.apr = make_session("ayse")  # operator + approver: can request and approve, but never approve her own request
        cands = open_candidates(self.admin, n_ops + n_approver)
        self.namespaces = sorted({c["namespace"] for c in cands})
        st, pol = self.admin.api("post", "/api/policies", {"name": "bulk-test approvals", "mode": "Manual", "issuer_id": "corp-adcs", "priority": 9999, "renew_before_days": 30,
                                                           "selector": {"namespaces": self.namespaces}, "approval": {"required": True, "min_approvals": 1}})
        assert st == 200, pol
        self.policy = pol["id"]
        self.ids = []
        for i, c in enumerate(cands):
            who = self.ops if i < n_ops else self.apr
            st, r = who.api("post", "/api/requests", {"cluster": c["cluster"], "certificate_id": c["id"], "issuer_id": "corp-adcs", "mode": "Manual"})
            assert st == 200 and r["status"] == "AwaitingApproval", (st, r)
            self.ids.append(r["id"])

    def cleanup(self):
        for rid in self.ids:
            self.admin.api("post", f"/api/requests/{rid}/cancel")
        self.admin.api("delete", f"/api/policies/{self.policy}")


def test_bulk_approve_reports_each_item_and_blocks_own_request(make_session):
    setup = ApprovalSetup(make_session)
    try:
        r1, r2, r3 = setup.ids  # r1, r2 requested by "operator"; r3 by "ayse"
        s = setup.apr
        s.goto("renewals?tab=approval")
        for rid in setup.ids:
            s.page.locator(f'tbody tr[data-key="{rid}"] input[type=checkbox]').check()
        s.page.locator(".bulkbar").get_by_role("button", name="Approve selected").click()
        s.page.wait_for_selector(".modal")
        s.page.locator(".modal textarea").fill("bulk ok")
        s.page.locator(".modal-foot").get_by_role("button", name="Approve", exact=True).click()
        dlg = s.page.locator(".modal", has_text="Bulk action result")
        dlg.wait_for()
        text = dlg.inner_text()
        assert "2 of 3 requests done, 1 not done" in text
        assert "cannot approve" in text, "the refused item must say why (separation of duties)"
        assert dlg.locator("tbody tr").count() == 3
        for rid, want in ((r1, "Waiting"), (r2, "Waiting"), (r3, "AwaitingApproval")):
            st, req = s.api("get", f"/api/requests/{rid}")
            assert req["status"] == want, (rid, req["status"])
        # one audit record per item, including the refusal
        st, log = setup.admin.api("get", "/api/audit?action=bulk.approve&limit=50")
        mine = {a["request"]: a["result"] for a in log if a.get("request") in setup.ids}
        assert mine == {r1: "ok", r2: "ok", r3: "refused"}, mine
        # per-item approval records exist as for single approvals
        st, req = s.api("get", f"/api/requests/{r1}")
        assert any(d["by"] == "ayse" and d["comment"] == "bulk ok" for d in req["approval"]["decisions"])
    finally:
        setup.cleanup()


def test_requester_cannot_self_approve_in_bulk(make_session):
    setup = ApprovalSetup(make_session, n_ops=0, n_approver=2)  # both requested by the approving account
    try:
        s = setup.apr
        s.goto("renewals?tab=approval")
        select_rows(s, setup.ids)
        s.page.locator(".bulkbar").get_by_role("button", name="Approve selected").click()
        s.page.wait_for_selector(".modal")
        s.page.locator(".modal-foot").get_by_role("button", name="Approve", exact=True).click()
        dlg = s.page.locator(".modal", has_text="Bulk action result")
        dlg.wait_for()
        assert "0 of 2 requests done, 2 not done" in dlg.inner_text() and "cannot approve" in dlg.inner_text()
        for rid in setup.ids:
            st, req = s.api("get", f"/api/requests/{rid}")
            assert req["status"] == "AwaitingApproval" and not req["approval"]["decisions"]
        # the API refuses the same way for non-approver roles
        st, body = setup.ops.api("post", "/api/bulk/requests/approve", {"ids": setup.ids})
        assert st == 403
    finally:
        setup.cleanup()


def test_bulk_postpone_needs_reason_and_reports_stale_items(make_session):
    setup = ApprovalSetup(make_session, n_ops=2, n_approver=0)
    try:
        r1, r2 = setup.ids
        s = setup.ops
        s.goto("renewals?tab=approval")
        select_rows(s, setup.ids)
        s.page.locator(".bulkbar").get_by_role("button", name="Postpone").click()
        s.page.wait_for_selector(".modal")
        s.page.locator(".modal-foot").get_by_role("button", name="Postpone").click()
        assert s.page.locator(".modal .field-error, .modal .has-error").count() >= 1, "a reason is required"
        s.page.locator(".modal textarea").fill("change freeze until Monday")
        # someone cancels the second request while the dialog is open: it must be reported, not break the rest
        setup.admin.api("post", f"/api/requests/{r2}/cancel")
        s.page.locator(".modal-foot").get_by_role("button", name="Postpone").click()
        dlg = s.page.locator(".modal", has_text="Bulk action result")
        dlg.wait_for()
        assert "1 of 2 requests done, 1 not done" in dlg.inner_text() and "cannot be postponed" in dlg.inner_text()
        st, req = s.api("get", f"/api/requests/{r1}")
        assert req["not_before"], "the first request got its new time"
        st, log = setup.admin.api("get", "/api/audit?action=request.postpone_reason&limit=20")
        assert any(a.get("request") == r1 and a.get("reason") == "change freeze until Monday" for a in log)
    finally:
        setup.cleanup()


def test_viewer_sees_no_bulk_controls_in_approval_queue(make_session):
    setup = ApprovalSetup(make_session, n_ops=1, n_approver=0)
    try:
        v = make_session("viewer")
        v.goto("renewals?tab=approval")
        assert v.page.locator("tbody tr").count() >= 1
        assert v.page.locator("tbody input[type=checkbox]").count() == 0
        assert v.page.get_by_role("button", name="Approve selected").count() == 0
        for path, body in (("approve", {"ids": setup.ids}), ("postpone", {"ids": setup.ids, "until": "2099-01-01T00:00:00Z", "reason": "x"}), ("cancel", {"ids": setup.ids})):
            st, _ = v.api("post", f"/api/bulk/requests/{path}", body)
            assert st == 403, path
        # an operator sees selection but no approve button
        o = setup.ops
        o.goto("renewals?tab=approval")
        o.page.locator("tbody input[type=checkbox]").first.check()
        assert o.page.get_by_role("button", name="Approve selected").count() == 0 and o.page.get_by_role("button", name="Postpone").count() == 1
    finally:
        setup.cleanup()
