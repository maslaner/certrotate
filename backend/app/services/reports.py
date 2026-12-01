import csv
import io
import os
from datetime import datetime, UTC

LABELS = {
    "tr": {"title": "Sertifika durum raporu", "generated": "Oluşturma zamanı", "kpi": "Özet", "total": "Toplam sertifika", "ok": "Sağlıklı", "expiring": "30 gün içinde dolacak",
           "critical": "7 gün içinde dolacak", "expired": "Süresi dolmuş", "soon": "Önce dolacak sertifikalar", "activity": "Son 30 gün yenileme", "rotated": "Yenilenen", "rolled_back": "Geri alınan",
           "failed": "Başarısız", "cols": ["Küme", "Tür", "Ad", "Kalan gün", "Bitiş", "Sahip", "Durum"], "owner_unknown": "Sahibi bilinmeyen", "managed": "Yenilenebilir", "monitored": "Yalnızca izlenen"},
    "en": {"title": "Certificate status report", "generated": "Generated at", "kpi": "Summary", "total": "Total certificates", "ok": "Healthy", "expiring": "Expiring within 30 days",
           "critical": "Expiring within 7 days", "expired": "Expired", "soon": "Certificates expiring first", "activity": "Renewals in the last 30 days", "rotated": "Renewed", "rolled_back": "Rolled back",
           "failed": "Failed", "cols": ["Cluster", "Kind", "Name", "Days left", "Expires", "Owner", "Status"], "owner_unknown": "Unknown owner", "managed": "Renewable", "monitored": "Monitored only"},
}
INVENTORY_COLUMNS = ["cluster", "kind", "namespace", "name", "status", "days_left", "not_after", "subject", "issuer", "serial", "key_algorithm", "signature_algorithm", "owner", "phase", "hosts", "used_by", "critical", "readonly", "owner_emails", "owner_team", "tags"]


def inventory_csv(records):
    out = io.StringIO()
    w = csv.writer(out)
    w.writerow(INVENTORY_COLUMNS)
    for r in records:
        row = []
        for c in INVENTORY_COLUMNS:
            v = r.get("cluster_name") if c == "cluster" else r.get(c)
            row.append("; ".join(v) if isinstance(v, list) else ("" if v is None else v))
        w.writerow(row)
    return "﻿" + out.getvalue()


def rotations_csv(requests):
    out = io.StringIO()
    w = csv.writer(out)
    w.writerow(["request", "cluster", "certificate", "status", "source", "requested_by", "issuer", "old_serial", "new_serial", "created_at", "updated_at", "approved_by", "error"])
    for q in requests:
        approved = ", ".join(d["by"] for d in (q.get("approval") or {}).get("decisions", []) if d["decision"] == "approve")
        w.writerow([q["id"], q["cluster"], q["cid"], q["status"], q.get("source", ""), q.get("requested_by", ""), q.get("issuer_id", ""), q.get("old_serial", ""), q.get("new_serial", ""),
                    q["created_at"], q["updated_at"], approved, q.get("error", "")])
    return "﻿" + out.getvalue()


def audit_csv(rows):
    out = io.StringIO()
    w = csv.writer(out)
    w.writerow(["seq", "at", "actor", "action", "cluster", "certificate", "details"])
    for r in rows:
        extra = {k: v for k, v in r.items() if k not in ("seq", "at", "actor", "action", "cluster", "certificate")}
        w.writerow([r["seq"], r["at"], r["actor"], r["action"], r["cluster"], r["certificate"], str(extra)])
    return "﻿" + out.getvalue()


def summary_pdf(stats, records, lang="tr"):
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.units import mm
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Table, TableStyle

    fonts = os.path.join(os.path.dirname(os.path.dirname(__file__)), "assets", "fonts")
    pdfmetrics.registerFont(TTFont("Body", os.path.join(fonts, "DejaVuSans.ttf")))
    pdfmetrics.registerFont(TTFont("Body-Bold", os.path.join(fonts, "DejaVuSans-Bold.ttf")))
    L = LABELS.get(lang, LABELS["en"])
    h1 = ParagraphStyle("h1", fontName="Body-Bold", fontSize=16, spaceAfter=4)
    h2 = ParagraphStyle("h2", fontName="Body-Bold", fontSize=11, spaceBefore=12, spaceAfter=6)
    small = ParagraphStyle("s", fontName="Body", fontSize=8, textColor=colors.HexColor("#555555"))
    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=landscape(A4), leftMargin=14 * mm, rightMargin=14 * mm, topMargin=12 * mm, bottomMargin=12 * mm, title=L["title"])
    story = [Paragraph(L["title"], h1), Paragraph(f"{L['generated']}: {datetime.now(UTC).strftime('%Y-%m-%d %H:%M UTC')}", small), Paragraph(L["kpi"], h2)]
    st = stats["status"]
    kp = [[L["total"], stats["total"], L["ok"], st["ok"], L["expiring"], st["expiring"]], [L["critical"], st["critical"], L["expired"], st["expired"], L["owner_unknown"], stats["unknown_owner"]],
          [L["managed"], stats["managed"], L["monitored"], stats["monitored_only"], "", ""]]
    t = Table(kp, colWidths=[55 * mm, 20 * mm] * 3)
    t.setStyle(TableStyle([("FONT", (0, 0), (-1, -1), "Body", 9), ("FONT", (1, 0), (1, -1), "Body-Bold", 9), ("FONT", (3, 0), (3, -1), "Body-Bold", 9), ("FONT", (5, 0), (5, -1), "Body-Bold", 9),
                           ("GRID", (0, 0), (-1, -1), 0.25, colors.HexColor("#cccccc")), ("BACKGROUND", (0, 0), (0, -1), colors.HexColor("#f3f4f6")),
                           ("BACKGROUND", (2, 0), (2, -1), colors.HexColor("#f3f4f6")), ("BACKGROUND", (4, 0), (4, -1), colors.HexColor("#f3f4f6"))]))
    story += [t, Paragraph(L["activity"], h2)]
    a = stats["activity"]
    story.append(Paragraph(f"{L['rotated']}: {a['rotated']}   {L['rolled_back']}: {a['rolled_back']}   {L['failed']}: {a['failed']}", ParagraphStyle("b", fontName="Body", fontSize=9)))
    story.append(Paragraph(L["soon"], h2))
    rows = [L["cols"]]
    for r in sorted([x for x in records if x.get("days_left") is not None], key=lambda x: x["days_left"])[:40]:
        rows.append([r.get("cluster_name", ""), r["kind"], f"{r['namespace']}/{r['name']}"[:48], r["days_left"], (r.get("not_after") or "")[:10], r["owner"][:24], r["status"]])
    tb = Table(rows, repeatRows=1, colWidths=[30 * mm, 24 * mm, 80 * mm, 20 * mm, 24 * mm, 40 * mm, 24 * mm])
    tb.setStyle(TableStyle([("FONT", (0, 0), (-1, 0), "Body-Bold", 8), ("FONT", (0, 1), (-1, -1), "Body", 8), ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#e5e7eb")),
                            ("GRID", (0, 0), (-1, -1), 0.25, colors.HexColor("#cccccc")), ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#fafafa")])]))
    story.append(tb)
    doc.build(story)
    return buf.getvalue()
