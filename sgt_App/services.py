import csv
import io
import os
import threading
import uuid
from datetime import date, timedelta
from decimal import Decimal

import xlwt
from django.conf import settings
from django.db import close_old_connections
from django.db.models import Count, Q, Sum
from django.db.models.functions import TruncMonth
from django.template.loader import get_template
from django.utils import timezone
from xhtml2pdf import pisa

from sgt_App.models import CashHistory, DieselHistory, Entries, Firm, ReportJob, RtgsHistory

SORT_MAP = {
    "date_desc": ("-date", "-id"),
    "date_asc": ("date", "id"),
    "lr_desc": ("-lr_no", "-id"),
    "lr_asc": ("lr_no", "id"),
    "amount_desc": ("-amount", "-id"),
    "amount_asc": ("amount", "id"),
    "balance_desc": ("-total_balance", "-id"),
    "balance_asc": ("total_balance", "id"),
    "status_asc": ("status", "-date", "-id"),
    "status_desc": ("-status", "-date", "-id"),
    "vehicle_asc": ("vehicle_no", "-date"),
}


def filter_entries(params, default_firm_id=None):
    """
    Unified, safe ORM filtering and sorting for Entries.
    Returns (queryset, filter_meta_dict).
    """
    qs = Entries.objects.select_related("firm_name").all()

    raw_firm = params.get("firm") or params.get("firm_id") or params.get("id") or ""
    if raw_firm == "" and default_firm_id:
        raw_firm = str(default_firm_id)

    firm_obj = None
    firm_id = ""
    if str(raw_firm).isdigit():
        firm_id = str(raw_firm)
        firm_obj = Firm.objects.filter(id=int(firm_id)).first()
        if firm_obj:
            qs = qs.filter(firm_name_id=firm_obj.id)
        else:
            firm_id = ""

    # Preserve base queryset for status chip counts (filtered by firm/date/search, NOT status)
    q = (params.get("q") or params.get("search") or "").strip()
    if q:
        search_q = (
            Q(vehicle_no__icontains=q)
            | Q(location__icontains=q)
            | Q(party_name__icontains=q)
            | Q(driver_name__icontains=q)
            | Q(status__iexact=q)
            | Q(notes__icontains=q)
        )
        if q.isdigit():
            search_q |= Q(lr_no=int(q))
        qs = qs.filter(search_q)

    # Date presets
    date_preset = (params.get("preset") or "").strip().lower()
    from_date = (params.get("from_date") or params.get("fromdate") or "").strip()
    to_date = (params.get("to_date") or params.get("todate") or "").strip()
    today = timezone.localdate()

    if date_preset == "today":
        from_date = today.isoformat()
        to_date = today.isoformat()
    elif date_preset == "week":
        from_date = (today - timedelta(days=6)).isoformat()
        to_date = today.isoformat()
    elif date_preset == "month":
        from_date = today.replace(day=1).isoformat()
        to_date = today.isoformat()
    elif date_preset == "year":
        from_date = today.replace(month=1, day=1).isoformat()
        to_date = today.isoformat()
    elif date_preset == "all":
        from_date = ""
        to_date = ""

    if from_date:
        try:
            date.fromisoformat(from_date)
            qs = qs.filter(date__gte=from_date)
        except ValueError:
            from_date = ""
    if to_date:
        try:
            date.fromisoformat(to_date)
            qs = qs.filter(date__lte=to_date)
        except ValueError:
            to_date = ""

    # Vehicle exact/partial filter
    vehicle = (params.get("vehicle") or "").strip()
    if vehicle:
        qs = qs.filter(vehicle_no__icontains=vehicle)

    # Location exact/partial filter
    location = (params.get("location") or "").strip()
    if location:
        qs = qs.filter(location__icontains=location)

    # Due balance only toggle
    due_only = str(params.get("due_only") or "").lower() in ("1", "true", "on", "yes")
    if due_only:
        qs = qs.filter(total_balance__gt=0)

    # Specific selected IDs (for bulk export)
    selected_ids_raw = params.get("ids") or ""
    if isinstance(selected_ids_raw, (list, tuple)):
        selected_ids = [int(i) for i in selected_ids_raw if str(i).isdigit()]
    else:
        selected_ids = [int(i) for i in str(selected_ids_raw).split(",") if i.strip().isdigit()]
    if selected_ids:
        qs = qs.filter(id__in=selected_ids)

    # Compute status counts before status filter
    status_counts_raw = qs.values("status").annotate(c=Count("id"))
    status_counts = {"all": qs.count(), "pending": 0, "done": 0, "cancel": 0}
    for item in status_counts_raw:
        if item["status"] in status_counts:
            status_counts[item["status"]] = item["c"]

    status = (params.get("status") or "").strip().lower()
    if status in ("pending", "done", "cancel"):
        qs = qs.filter(status=status)
    else:
        status = ""

    sort = (params.get("sort") or "date_desc").strip()
    order_fields = SORT_MAP.get(sort, SORT_MAP["date_desc"])
    qs = qs.order_by(*order_fields)

    # Build human-readable summary string for ReportJob
    parts = []
    if firm_obj:
        parts.append(f"Firm: {firm_obj.firm_name}")
    else:
        parts.append("All Firms")
    if status:
        parts.append(f"Status: {status.title()}")
    if q:
        parts.append(f"Search: {q}")
    if vehicle:
        parts.append(f"Vehicle: {vehicle.upper()}")
    if location:
        parts.append(f"Route: {location}")
    if from_date and to_date:
        parts.append(f"Dates: {from_date} to {to_date}")
    elif from_date:
        parts.append(f"From: {from_date}")
    elif to_date:
        parts.append(f"Until: {to_date}")
    if due_only:
        parts.append("Balance Due > 0")
    if selected_ids:
        parts.append(f"Selected: {len(selected_ids)} entries")

    meta = {
        "firm_id": firm_id,
        "firm_obj": firm_obj,
        "q": q,
        "status": status,
        "date_preset": date_preset,
        "from_date": from_date,
        "to_date": to_date,
        "vehicle": vehicle,
        "location": location,
        "due_only": due_only,
        "sort": sort,
        "status_counts": status_counts,
        "summary": " • ".join(parts),
    }
    return qs, meta


def compute_summary_kpis(qs):
    agg = qs.aggregate(
        total_amount=Sum("amount"),
        total_cash=Sum("cash"),
        total_diesel=Sum("diesel"),
        total_rtgs=Sum("rtgs"),
        total_commission=Sum("commission"),
        total_company_freight=Sum("company_frade"),
        total_balance=Sum("total_balance"),
        total_count=Count("id"),
        pending_count=Count("id", filter=Q(status="pending")),
        done_count=Count("id", filter=Q(status="done")),
        cancel_count=Count("id", filter=Q(status="cancel")),
    )
    amount = agg["total_amount"] or Decimal("0.00")
    cash = agg["total_cash"] or Decimal("0.00")
    diesel = agg["total_diesel"] or Decimal("0.00")
    rtgs = agg["total_rtgs"] or Decimal("0.00")
    commission = agg["total_commission"] or Decimal("0.00")
    company_freight = agg["total_company_freight"] or Decimal("0.00")
    balance = agg["total_balance"] or Decimal("0.00")
    received = cash + diesel + rtgs
    collection_rate = 0
    if amount > 0:
        collection_rate = min(100, round(float((received + commission) / amount * 100), 1))

    return {
        "total_amount": amount,
        "total_cash": cash,
        "total_diesel": diesel,
        "total_rtgs": rtgs,
        "total_received": received,
        "total_commission": commission,
        "total_company_freight": company_freight,
        "total_balance": balance,
        "total_count": agg["total_count"] or 0,
        "pending_count": agg["pending_count"] or 0,
        "done_count": agg["done_count"] or 0,
        "cancel_count": agg["cancel_count"] or 0,
        "collection_rate": collection_rate,
    }


def compute_dashboard_charts(qs):
    # Monthly Freight vs Payments (last 6-12 months that have data)
    monthly_qs = (
        qs.annotate(month=TruncMonth("date"))
        .values("month")
        .annotate(
            freight=Sum("amount"),
            cash=Sum("cash"),
            diesel=Sum("diesel"),
            rtgs=Sum("rtgs"),
            balance=Sum("total_balance"),
            trips=Count("id"),
        )
        .order_by("month")
    )
    monthly_labels = []
    monthly_freight = []
    monthly_received = []
    monthly_balance = []
    for row in monthly_qs:
        if row["month"]:
            monthly_labels.append(row["month"].strftime("%b %Y"))
            f = float(row["freight"] or 0)
            r = float((row["cash"] or 0) + (row["diesel"] or 0) + (row["rtgs"] or 0))
            b = float(row["balance"] or 0)
            monthly_freight.append(round(f, 2))
            monthly_received.append(round(r, 2))
            monthly_balance.append(round(b, 2))

    kpis = compute_summary_kpis(qs)

    # Top 6 vehicles by freight
    top_vehicles = list(
        qs.values("vehicle_no")
        .annotate(
            trips=Count("id"),
            freight=Sum("amount"),
            balance=Sum("total_balance"),
        )
        .order_by("-freight")[:6]
    )

    # Top 6 routes by trips/freight
    top_routes = list(
        qs.values("location")
        .annotate(
            trips=Count("id"),
            freight=Sum("amount"),
            balance=Sum("total_balance"),
        )
        .order_by("-freight")[:6]
    )

    return {
        "monthly_labels": monthly_labels,
        "monthly_freight": monthly_freight,
        "monthly_received": monthly_received,
        "monthly_balance": monthly_balance,
        "payment_modes": {
            "labels": ["Cash", "Diesel", "RTGS"],
            "values": [
                float(kpis["total_cash"]),
                float(kpis["total_diesel"]),
                float(kpis["total_rtgs"]),
            ],
        },
        "status_split": {
            "labels": ["Pending", "Done", "Cancelled"],
            "values": [
                kpis["pending_count"],
                kpis["done_count"],
                kpis["cancel_count"],
            ],
        },
        "top_vehicles_labels": [v["vehicle_no"].upper() for v in top_vehicles],
        "top_vehicles_freight": [float(v["freight"] or 0) for v in top_vehicles],
        "top_vehicles_balance": [float(v["balance"] or 0) for v in top_vehicles],
        "top_routes": top_routes,
    }


def _build_excel_bytes(entries_qs, kpis, summary_text):
    wb = xlwt.Workbook(encoding="utf-8")
    ws = wb.add_sheet("Entries Ledger")

    # Styles (Unicode-friendly font for Hindi / Devanagari + English text)
    title_style = xlwt.easyxf(
        "font: name Arial Unicode MS, bold on, height 280, colour white; "
        "pattern: pattern solid, fore_colour dark_blue; "
        "align: vert centre, horiz left;"
    )
    subtitle_style = xlwt.easyxf(
        "font: name Arial Unicode MS, italic on, height 200, colour gray80; "
        "pattern: pattern solid, fore_colour ice_blue; "
        "align: vert centre, horiz left;"
    )
    header_style = xlwt.easyxf(
        "font: name Arial Unicode MS, bold on, colour white, height 200; "
        "pattern: pattern solid, fore_colour ocean_blue; "
        "align: vert centre, horiz centre, wrap on; "
        "borders: left thin, right thin, top thin, bottom thin;"
    )
    cell_style = xlwt.easyxf(
        "font: name Arial Unicode MS, height 190; "
        "align: vert centre; "
        "borders: left thin, right thin, top thin, bottom thin;"
    )
    num_style = xlwt.easyxf(
        "font: name Arial Unicode MS, height 190; "
        "align: vert centre, horiz right; "
        "borders: left thin, right thin, top thin, bottom thin;",
        num_format_str="#,##0.00",
    )
    total_style = xlwt.easyxf(
        "font: name Arial Unicode MS, bold on, height 200; "
        "pattern: pattern solid, fore_colour gray25; "
        "align: vert centre, horiz right; "
        "borders: left thin, right thin, top medium, bottom double;",
        num_format_str="#,##0.00",
    )
    total_label_style = xlwt.easyxf(
        "font: name Arial Unicode MS, bold on, height 200; "
        "pattern: pattern solid, fore_colour gray25; "
        "align: vert centre, horiz left; "
        "borders: left thin, right thin, top medium, bottom double;"
    )

    columns = [
        ("S.No", 8),
        ("Date", 13),
        ("Firm Name", 24),
        ("LR No.", 11),
        ("Vehicle No.", 17),
        ("Route / Location", 24),
        ("Party Name", 20),
        ("Driver", 16),
        ("Freight Amount", 16),
        ("Cash", 14),
        ("Diesel", 14),
        ("RTGS", 14),
        ("Commission", 14),
        ("Company Freight", 16),
        ("Total Balance", 16),
        ("Status", 12),
    ]

    ws.write_merge(0, 0, 0, len(columns) - 1, "  Shri Ganesh Transport — Entries Report", title_style)
    ws.row(0).height_mismatch = True
    ws.row(0).height = 420

    generated_str = timezone.localtime().strftime("%d %b %Y, %I:%M %p")
    ws.write_merge(1, 1, 0, len(columns) - 1, f"  Filters: {summary_text}  |  Generated: {generated_str}", subtitle_style)
    ws.row(1).height_mismatch = True
    ws.row(1).height = 300

    header_row = 3
    ws.row(header_row).height_mismatch = True
    ws.row(header_row).height = 360
    for col_idx, (col_name, col_width) in enumerate(columns):
        ws.write(header_row, col_idx, col_name, header_style)
        ws.col(col_idx).width = 256 * col_width

    row_num = header_row
    for idx, entry in enumerate(entries_qs, start=1):
        row_num += 1
        ws.write(row_num, 0, idx, cell_style)
        ws.write(row_num, 1, entry.date.strftime("%Y-%m-%d"), cell_style)
        ws.write(row_num, 2, _sanitize_spreadsheet_cell(entry.firm_name.firm_name), cell_style)
        ws.write(row_num, 3, entry.lr_no, cell_style)
        ws.write(row_num, 4, _sanitize_spreadsheet_cell(entry.vehicle_no.upper()), cell_style)
        ws.write(row_num, 5, _sanitize_spreadsheet_cell(entry.location), cell_style)
        ws.write(row_num, 6, _sanitize_spreadsheet_cell(entry.party_name or "-"), cell_style)
        ws.write(row_num, 7, _sanitize_spreadsheet_cell(entry.driver_name or "-"), cell_style)
        ws.write(row_num, 8, float(entry.amount), num_style)
        ws.write(row_num, 9, float(entry.cash), num_style)
        ws.write(row_num, 10, float(entry.diesel), num_style)
        ws.write(row_num, 11, float(entry.rtgs), num_style)
        ws.write(row_num, 12, float(entry.commission), num_style)
        ws.write(row_num, 13, float(entry.company_frade), num_style)
        ws.write(row_num, 14, float(entry.total_balance), num_style)
        ws.write(row_num, 15, entry.status.title(), cell_style)

    # Totals row
    total_row = row_num + 1
    ws.row(total_row).height_mismatch = True
    ws.row(total_row).height = 320
    ws.write_merge(total_row, total_row, 0, 7, f"TOTAL ({kpis['total_count']} entries)", total_label_style)
    ws.write(total_row, 8, float(kpis["total_amount"]), total_style)
    ws.write(total_row, 9, float(kpis["total_cash"]), total_style)
    ws.write(total_row, 10, float(kpis["total_diesel"]), total_style)
    ws.write(total_row, 11, float(kpis["total_rtgs"]), total_style)
    ws.write(total_row, 12, float(kpis["total_commission"]), total_style)
    ws.write(total_row, 13, float(kpis["total_company_freight"]), total_style)
    ws.write(total_row, 14, float(kpis["total_balance"]), total_style)
    ws.write(total_row, 15, "", total_label_style)

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def is_safe_report_path(file_path):
    """Ensure a report file path is strictly inside settings.REPORTS_DIR (prevents path traversal)."""
    if not file_path:
        return False
    reports_root = os.path.realpath(settings.REPORTS_DIR)
    candidate = os.path.realpath(file_path)
    return os.path.commonpath([reports_root, candidate]) == reports_root and candidate != reports_root


def _sanitize_spreadsheet_cell(value):
    """Prevent CSV / Excel formula injection (CWE-1236)."""
    if value is None:
        return ""
    s = str(value)
    if s and s[0] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + s
    return s


def _build_csv_bytes(entries_qs):
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow([
        "Date", "Firm Name", "LR No.", "Vehicle No.", "Location", "Party Name",
        "Driver Name", "Driver Phone", "Freight Amount", "Cash", "Diesel",
        "RTGS", "Commission", "Company Freight", "Total Balance", "Status", "Notes",
    ])
    for e in entries_qs:
        writer.writerow([
            e.date.isoformat(),
            _sanitize_spreadsheet_cell(e.firm_name.firm_name),
            e.lr_no,
            _sanitize_spreadsheet_cell(e.vehicle_no.upper()),
            _sanitize_spreadsheet_cell(e.location),
            _sanitize_spreadsheet_cell(e.party_name),
            _sanitize_spreadsheet_cell(e.driver_name),
            _sanitize_spreadsheet_cell(e.driver_phone),
            str(e.amount),
            str(e.cash),
            str(e.diesel),
            str(e.rtgs),
            str(e.commission),
            str(e.company_frade),
            str(e.total_balance),
            e.status.title(),
            _sanitize_spreadsheet_cell(e.notes),
        ])
    return buf.getvalue().encode("utf-8-sig")


def _get_hindi_font_path():
    font_path = os.path.join(settings.BASE_DIR, "static", "assets", "fonts", "ArialUnicode.ttf")
    if os.path.exists(font_path):
        return font_path
    return ""


def _pdf_link_callback(uri, rel):
    """Allow xhtml2pdf to resolve bundled fonts/assets strictly inside BASE_DIR."""
    base_real = os.path.realpath(settings.BASE_DIR)
    candidate = os.path.realpath(uri) if os.path.isabs(uri) else os.path.realpath(os.path.join(base_real, uri.lstrip("/")))
    if os.path.commonpath([base_real, candidate]) == base_real and os.path.exists(candidate):
        return candidate
    return uri


def _build_pdf_bytes(entries_qs, kpis, summary_text, single_entry=None):
    template = get_template("pdf_detail.html")
    hindi_font_path = _get_hindi_font_path()
    if single_entry is not None:
        context = {
            "entry": single_entry,
            "cash_detail": single_entry.my_cash.all(),
            "diesel_detail": single_entry.my_diesel.all(),
            "rtgs_detail": single_entry.my_rtgs.all(),
            "generated_at": timezone.localtime(),
            "hindi_font_path": hindi_font_path,
        }
    else:
        entry_ids = list(entries_qs.values_list("id", flat=True))
        cash_map = {}
        diesel_map = {}
        rtgs_map = {}
        for c in CashHistory.objects.filter(cash_entry_id__in=entry_ids).order_by("cash_date"):
            cash_map.setdefault(c.cash_entry_id, []).append(c)
        for d in DieselHistory.objects.filter(diesel_entry_id__in=entry_ids).order_by("diesel_date"):
            diesel_map.setdefault(d.diesel_entry_id, []).append(d)
        for r in RtgsHistory.objects.filter(rtgs_entry_id__in=entry_ids).order_by("rtgs_date"):
            rtgs_map.setdefault(r.rtgs_entry_id, []).append(r)

        entries_list = list(entries_qs)
        for e in entries_list:
            e.cash_items = cash_map.get(e.id, [])
            e.diesel_items = diesel_map.get(e.id, [])
            e.rtgs_items = rtgs_map.get(e.id, [])

        context = {
            "entries_list": entries_list,
            "kpis": kpis,
            "summary_text": summary_text,
            "generated_at": timezone.localtime(),
            "hindi_font_path": hindi_font_path,
        }

    html = template.render(context)
    out = io.BytesIO()
    pisa_status = pisa.CreatePDF(
        html,
        dest=out,
        encoding="UTF-8",
        link_callback=_pdf_link_callback,
    )
    if pisa_status.err:
        raise RuntimeError("PDF generation failed inside xhtml2pdf.")
    return out.getvalue()


def _run_report_job(job_id, params_dict, single_entry_id=None):
    close_old_connections()
    job = None
    try:
        job = ReportJob.objects.get(id=job_id)
        job.status = "processing"
        job.save(update_fields=["status"])

        os.makedirs(settings.REPORTS_DIR, exist_ok=True)
        timestamp = timezone.localtime().strftime("%Y%m%d_%H%M%S")
        short_id = uuid.uuid4().hex[:6]

        if single_entry_id:
            single_entry = Entries.objects.select_related("firm_name").get(id=single_entry_id)
            data = _build_pdf_bytes(None, None, f"LR #{single_entry.lr_no}", single_entry=single_entry)
            ext = "pdf"
            file_name = f"SGT_LR_{single_entry.lr_no}_{timestamp}_{short_id}.{ext}"
            row_count = 1
        else:
            qs, meta = filter_entries(params_dict)
            kpis = compute_summary_kpis(qs)
            row_count = kpis["total_count"]
            if job.report_format == "excel":
                data = _build_excel_bytes(qs, kpis, meta["summary"])
                ext = "xls"
            elif job.report_format == "csv":
                data = _build_csv_bytes(qs)
                ext = "csv"
            else:
                data = _build_pdf_bytes(qs, kpis, meta["summary"])
                ext = "pdf"
            file_name = f"SGT_Report_{timestamp}_{short_id}.{ext}"

        full_path = os.path.join(settings.REPORTS_DIR, file_name)
        with open(full_path, "wb") as f:
            f.write(data)

        job.status = "ready"
        job.file_path = full_path
        job.file_name = file_name
        job.file_size = len(data)
        job.row_count = row_count
        job.completed_at = timezone.now()
        job.is_read = False
        job.save()
    except Exception as exc:
        if job is not None:
            job.status = "failed"
            job.error_message = str(exc)[:500]
            job.completed_at = timezone.now()
            job.is_read = False
            job.save()
    finally:
        close_old_connections()


def queue_report_job(user, report_format, params_dict, title=None, single_entry_id=None):
    """
    Creates a ReportJob record and launches background generation in a daemon thread.
    """
    if single_entry_id:
        entry = Entries.objects.get(id=single_entry_id)
        summary = f"Single LR Receipt • LR #{entry.lr_no} • {entry.vehicle_no.upper()}"
        job_title = title or f"LR #{entry.lr_no} Receipt (PDF)"
    else:
        _, meta = filter_entries(params_dict)
        summary = meta["summary"]
        label_map = {"pdf": "PDF Report", "excel": "Excel Report", "csv": "CSV Export"}
        job_title = title or f"Entries {label_map.get(report_format, 'Report')}"

    job = ReportJob.objects.create(
        user=user,
        title=job_title,
        report_format=report_format,
        status="pending",
        filters_summary=summary[:400],
        is_read=False,
    )

    # Copy plain dict for thread safety
    safe_params = {}
    for k, v in (params_dict or {}).items():
        if isinstance(v, (list, tuple)):
            safe_params[k] = ",".join(str(x) for x in v)
        else:
            safe_params[k] = v

    thread = threading.Thread(
        target=_run_report_job,
        args=(job.id, safe_params, single_entry_id),
        daemon=True,
    )
    thread.start()
    return job
