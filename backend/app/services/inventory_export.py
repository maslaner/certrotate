"""Inventory export (CSV / JSON / optional XLSX). Rows are produced lazily so large inventories stream."""
import csv
import importlib.util
import io
import json

COLUMNS = {
    "cluster": lambda r: r.get("cluster_name") or r.get("cluster"),
    "kind": lambda r: r.get("kind"),
    "namespace": lambda r: r.get("namespace"),
    "name": lambda r: r.get("name"),
    "status": lambda r: r.get("status"),
    "days_left": lambda r: r.get("days_left"),
    "not_before": lambda r: r.get("not_before"),
    "not_after": lambda r: r.get("not_after"),
    "subject": lambda r: r.get("subject"),
    "sans": lambda r: r.get("sans"),
    "issuer": lambda r: r.get("issuer"),
    "serial": lambda r: r.get("serial"),
    "fingerprint": lambda r: r.get("fingerprint"),
    "key_algorithm": lambda r: r.get("key_algorithm"),
    "key_size": lambda r: r.get("key_size"),
    "signature_algorithm": lambda r: r.get("signature_algorithm"),
    "owner": lambda r: r.get("owner"),
    "owner_team": lambda r: r.get("owner_team"),
    "owner_emails": lambda r: r.get("owner_emails"),
    "phase": lambda r: r.get("phase"),
    "hosts": lambda r: r.get("hosts"),
    "used_by": lambda r: r.get("used_by"),
    "critical": lambda r: r.get("critical"),
    "readonly": lambda r: r.get("readonly"),
    "ignored": lambda r: r.get("ignored"),
    "chain_valid": lambda r: r.get("chain_valid"),
    "self_signed": lambda r: r.get("self_signed"),
    "findings": lambda r: [f["code"] for f in r.get("findings") or []],
    "tags": lambda r: r.get("tags"),
    "uid": lambda r: r.get("uid"),
}
DEFAULT_COLUMNS = ["cluster", "kind", "namespace", "name", "status", "days_left", "not_after", "subject", "issuer", "serial", "key_algorithm", "signature_algorithm", "owner", "phase", "hosts", "used_by", "critical", "readonly"]
FORMATS = ("csv", "json", "xlsx")
DANGEROUS = ("=", "+", "-", "@", "\t", "\r")
CHUNK = 200


class ExportError(ValueError):
    def __init__(self, message, code):
        super().__init__(message)
        self.code = code


def xlsx_available():
    return importlib.util.find_spec("openpyxl") is not None


def available_formats():
    return [f for f in FORMATS if f != "xlsx" or xlsx_available()]


def resolve_columns(spec):
    if not spec:
        return list(DEFAULT_COLUMNS)
    cols = [c.strip() for c in (spec if isinstance(spec, list) else spec.split(",")) if c.strip()]
    bad = [c for c in cols if c not in COLUMNS]
    if bad:
        raise ExportError(f"unknown column: {', '.join(bad[:5])}", "export.bad_column")
    if not cols:
        raise ExportError("choose at least one column", "export.no_columns")
    seen = []
    for c in cols:
        if c not in seen:
            seen.append(c)
    return seen


def safe_cell(value):
    """Neutralise spreadsheet formulas: text that starts with = + - @ (or tab / CR) gets a leading quote."""
    if isinstance(value, str) and value[:1] in DANGEROUS:
        return "'" + value
    return value


def flat(value):
    if value is None:
        return ""
    if isinstance(value, (list, tuple)):
        return "; ".join(str(v) for v in value)
    if isinstance(value, bool):
        return "true" if value else "false"
    return value


def table_row(rec, cols):
    return [safe_cell(flat(COLUMNS[c](rec))) for c in cols]


def stream_csv(records, cols, bom=False):
    if bom:
        yield b"\xef\xbb\xbf"
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(cols)
    n = 0
    for rec in records:
        w.writerow(table_row(rec, cols))
        n += 1
        if n % CHUNK == 0:
            yield buf.getvalue().encode("utf-8")
            buf.seek(0)
            buf.truncate()
    yield buf.getvalue().encode("utf-8")


def stream_json(records, cols):
    yield b"[\n"
    first = True
    for rec in records:
        row = {c: COLUMNS[c](rec) for c in cols}
        yield (("" if first else ",\n") + json.dumps(row, ensure_ascii=False)).encode("utf-8")
        first = False
    yield b"\n]\n"


XLSX_MAX_CELL = 32000   # Excel's hard limit is 32767 characters per cell


def xlsx_text(value):
    """Cell text for XLSX: characters the format cannot carry are dropped, very long text is cut."""
    from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
    return ILLEGAL_CHARACTERS_RE.sub("", value)[:XLSX_MAX_CELL]


def build_xlsx(records, cols):
    """One worksheet, header row plus one row per certificate. Text is always stored as a string cell (never as a formula) and
    carries Excel's quote-prefix flag, so a value like `=HYPERLINK(...)` is shown literally and stays text when the cell is edited.
    Unlike CSV there is no leading apostrophe in the data; numbers stay numbers."""
    from openpyxl import Workbook
    from openpyxl.cell import WriteOnlyCell
    from openpyxl.styles import Font
    wb = Workbook(write_only=True)
    ws = wb.create_sheet("inventory")
    ws.freeze_panes = "A2"
    bold = Font(bold=True)
    head = []
    for c in cols:
        cell = WriteOnlyCell(ws, value=c)
        cell.font = bold
        head.append(cell)
    ws.append(head)
    for rec in records:
        cells = []
        for c in cols:
            v = flat(COLUMNS[c](rec))
            if isinstance(v, str):
                cell = WriteOnlyCell(ws, value=xlsx_text(v))
                cell.data_type = "s"
                if v[:1] in DANGEROUS:
                    cell.quotePrefix = True
            else:
                cell = WriteOnlyCell(ws, value=v)
            cells.append(cell)
        ws.append(cells)
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


def text_match(rec, q):
    """Free-text search over everything the certificates page searches (a superset of the API's `q`)."""
    if not q:
        return True
    parts = [rec.get(k) for k in ("name", "namespace", "cluster_name", "subject", "issuer", "serial", "owner", "owner_team")]
    for k in ("owner_emails", "hosts", "used_by", "sans", "tags"):
        parts += rec.get(k) or []
    return q.strip().lower() in " ".join(str(p or "") for p in parts).lower()


def extra_filter(rec, phase=None, renewable=False, critical=False, expiring=None, subset=None, finding=None, q=None):
    """UI-only filters of the certificates page, so an export matches what the user sees."""
    if not text_match(rec, q):
        return False
    if finding and not any(f.get("severity") == finding for f in rec.get("findings") or []):
        return False
    if phase and rec.get("phase") != phase:
        return False
    if renewable and not (rec.get("rotatable") and not rec.get("readonly") and not rec.get("ignored")):
        return False
    if critical and not rec.get("critical"):
        return False
    dl = rec.get("days_left")
    if expiring and not (dl is not None and 0 <= dl <= expiring):
        return False
    if subset == "readonly" and not rec.get("readonly"):
        return False
    if subset == "ignored" and not rec.get("ignored"):
        return False
    if subset == "weak":
        sig = (rec.get("signature_algorithm") or "").lower()
        if not ((str(rec.get("key_algorithm") or "").startswith("RSA") and (rec.get("key_size") or 4096) < 2048) or "sha1" in sig or "md5" in sig):
            return False
    if subset == "attention" and not (rec.get("status") in ("expired", "critical") or rec.get("phase") in ("Failed", "RolledBack")):
        return False
    return True
