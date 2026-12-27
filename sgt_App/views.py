import json
import os
from datetime import date
from decimal import Decimal, InvalidOperation
from urllib.parse import urlencode

from django.contrib import messages
from django.contrib.auth import views as auth_views
from django.contrib.auth.decorators import login_required
from django.core.cache import cache
from django.core.paginator import EmptyPage, PageNotAnInteger, Paginator
from django.db.models import Avg, Count, Max, Q, Sum
from django.http import FileResponse, Http404, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_GET, require_POST

from sgt_App.forms import AddEntryForm, FirmForm
from sgt_App.models import CashHistory, DieselHistory, Entries, Firm, ReportJob, RtgsHistory
from sgt_App.services import (
    _build_csv_bytes,
    _build_excel_bytes,
    _build_pdf_bytes,
    compute_dashboard_charts,
    compute_summary_kpis,
    filter_entries,
    is_safe_report_path,
    queue_report_job,
)


def _safe_redirect_back(request, fallback_url):
    referer = request.META.get("HTTP_REFERER", "")
    if referer and url_has_allowed_host_and_scheme(
        url=referer,
        allowed_hosts={request.get_host()},
        require_https=request.is_secure(),
    ):
        return redirect(referer)
    return redirect(fallback_url)


def _client_ip(request):
    xff = request.META.get("HTTP_X_FORWARDED_FOR")
    if xff:
        return xff.split(",")[0].strip()
    return request.META.get("REMOTE_ADDR", "unknown")


class RateLimitLoginView(auth_views.LoginView):
    """
    Protects login against brute-force attacks:
    max 5 failed attempts per IP + username within 15 minutes.
    """

    MAX_ATTEMPTS = 5
    LOCKOUT_SECONDS = 15 * 60

    def _cache_key(self, request):
        username = (request.POST.get("username") or "").strip().lower()
        return f"sgt_login_fail:{_client_ip(request)}:{username}"

    def post(self, request, *args, **kwargs):
        key = self._cache_key(request)
        attempts = cache.get(key, 0)
        if attempts >= self.MAX_ATTEMPTS:
            form = self.get_form()
            form.add_error(
                None,
                "Too many failed login attempts. Please wait 15 minutes before trying again.",
            )
            return self.render_to_response(self.get_context_data(form=form), status=429)
        return super().post(request, *args, **kwargs)

    def form_invalid(self, form):
        key = self._cache_key(self.request)
        attempts = cache.get(key, 0) + 1
        cache.set(key, attempts, timeout=self.LOCKOUT_SECONDS)
        return super().form_invalid(form)

    def form_valid(self, form):
        cache.delete(self._cache_key(self.request))
        return super().form_valid(form)


def _parse_decimal(val, default="0.00"):
    try:
        cleaned = str(val).strip()
        if cleaned == "":
            return Decimal(default)
        d = Decimal(cleaned)
        return d
    except (InvalidOperation, TypeError, ValueError):
        return Decimal(default)


def _serialize_job(job):
    return {
        "id": job.id,
        "title": job.title,
        "report_format": job.report_format,
        "status": job.status,
        "status_label": job.get_status_display(),
        "filters_summary": job.filters_summary,
        "file_name": job.file_name,
        "human_size": job.human_size,
        "row_count": job.row_count,
        "error_message": job.error_message,
        "is_read": job.is_read,
        "created_at": timezone.localtime(job.created_at).strftime("%d %b, %I:%M %p"),
        "download_url": reverse("report_download", args=[job.id]) if job.status == "ready" else "",
    }


def _next_lr_number(firm_id=None):
    qs = Entries.objects.all()
    if firm_id and str(firm_id).isdigit():
        qs = qs.filter(firm_name_id=int(firm_id))
    max_lr = qs.aggregate(m=Max("lr_no"))["m"]
    return (max_lr or 100) + 1


# ---------------------------------------------------------------------------
# Auth & Logout
# ---------------------------------------------------------------------------
def logout_view(request):
    return render(request, "logout.html")


# ---------------------------------------------------------------------------
# Executive Dashboard (Home)
# ---------------------------------------------------------------------------
@login_required
def dashboard_view(request, id=None):
    firm_id = str(id) if id else request.GET.get("firm", "")
    preset = request.GET.get("preset", "").strip().lower()
    if not preset:
        preset = "week"
    qs, meta = filter_entries({"firm": firm_id, "preset": preset})
    kpis = compute_summary_kpis(qs)
    charts = compute_dashboard_charts(qs)

    recent_entries = qs.order_by("-date", "-id")[:8]
    pending_dues = qs.filter(total_balance__gt=0).order_by("-total_balance", "-date")[:6]

    firm_cards = []
    for f in Firm.objects.all():
        f_qs = Entries.objects.filter(firm_name=f)
        f_kpis = compute_summary_kpis(f_qs)
        firm_cards.append({"firm": f, "kpis": f_kpis})

    context = {
        "active_nav": "dashboard",
        "selected_firm_id": meta["firm_id"],
        "selected_firm": meta["firm_obj"],
        "date_preset": meta["date_preset"],
        "kpis": kpis,
        "charts_data": json.loads(json.dumps(charts, default=float)),
        "top_routes": charts["top_routes"],
        "recent_entries": recent_entries,
        "pending_dues": pending_dues,
        "firm_cards": firm_cards,
    }
    return render(request, "dashboard.html", context)


# Backwards-compatible aliases
@login_required
def firm_view(request):
    return dashboard_view(request)


@login_required
def index_view(request, id):
    return dashboard_view(request, id=id)


# ---------------------------------------------------------------------------
# Unified Entries Ledger (Search + Filter + Sort + Inline Status + Pagination)
# ---------------------------------------------------------------------------
@login_required
def entries_list(request, firm_id=None):
    params = request.GET.copy()
    if firm_id:
        params["firm"] = str(firm_id)

    has_explicit_filter = any(
        params.get(k)
        for k in ("preset", "from_date", "fromdate", "to_date", "todate", "q", "search", "vehicle", "location", "due_only", "ids")
    )
    if not has_explicit_filter:
        params["preset"] = "week"

    qs, meta = filter_entries(params)
    kpis = compute_summary_kpis(qs)

    per_page_raw = params.get("per_page", "25")
    try:
        per_page = int(per_page_raw)
        if per_page not in (10, 25, 50, 100):
            per_page = 25
    except ValueError:
        per_page = 25

    paginator = Paginator(qs, per_page)
    page_num = params.get("page", 1)
    try:
        page_obj = paginator.page(page_num)
    except PageNotAnInteger:
        page_obj = paginator.page(1)
    except EmptyPage:
        page_obj = paginator.page(paginator.num_pages)

    # Query string without 'page' for pagination links
    qs_params = request.GET.copy()
    qs_params.pop("page", None)
    if firm_id and "firm" not in qs_params:
        qs_params["firm"] = str(firm_id)

    # Suggestions for quick dropdown filters
    all_vehicles = (
        Entries.objects.order_by("vehicle_no")
        .values_list("vehicle_no", flat=True)
        .distinct()
    )
    all_locations = (
        Entries.objects.order_by("location")
        .values_list("location", flat=True)
        .distinct()
    )

    context = {
        "active_nav": "entries",
        "page_obj": page_obj,
        "entries": page_obj.object_list,
        "kpis": kpis,
        "meta": meta,
        "selected_firm_id": meta["firm_id"],
        "selected_firm": meta["firm_obj"],
        "per_page": per_page,
        "filter_querystring": qs_params.urlencode(),
        "today_iso": timezone.localdate().isoformat(),
        "all_vehicles": list(all_vehicles),
        "all_locations": list(all_locations),
    }
    return render(request, "list.html", context)


@login_required
def view_entry(request):
    return entries_list(request)


@login_required
def view_entry1(request, firm_id):
    return entries_list(request, firm_id=firm_id)


@login_required
def search(request):
    data = request.POST if request.method == "POST" else request.GET
    params = {
        k: v
        for k, v in {
            "q": data.get("search") or data.get("q") or "",
            "firm": data.get("id") or data.get("firm") or "",
            "status": data.get("status") or "",
        }.items()
        if v
    }
    qs = urlencode(params)
    return redirect(f"{reverse('entries_list')}?{qs}" if qs else reverse("entries_list"))


@login_required
def showresult(request):
    data = request.POST if request.method == "POST" else request.GET
    params = {
        k: v
        for k, v in {
            "firm": data.get("firm_id") or data.get("firm") or "",
            "from_date": data.get("fromdate") or data.get("from_date") or "",
            "to_date": data.get("todate") or data.get("to_date") or "",
        }.items()
        if v
    }
    qs = urlencode(params)
    return redirect(f"{reverse('entries_list')}?{qs}" if qs else reverse("entries_list"))


# ---------------------------------------------------------------------------
# Entry Detail / Receipt
# ---------------------------------------------------------------------------
@login_required
def entry_detail(request, lr_no):
    entry = get_object_or_404(Entries.objects.select_related("firm_name"), id=lr_no)
    cash_detail = entry.my_cash.all()
    diesel_detail = entry.my_diesel.all()
    rtgs_detail = entry.my_rtgs.all()

    timeline = []
    for c in cash_detail:
        timeline.append({"id": c.id, "type": "cash", "label": "Cash", "amount": c.cash_history, "date": c.cash_date, "note": c.note})
    for d in diesel_detail:
        timeline.append({"id": d.id, "type": "diesel", "label": "Diesel", "amount": d.diesel_history, "date": d.diesel_date, "note": d.note})
    for r in rtgs_detail:
        timeline.append({"id": r.id, "type": "rtgs", "label": "RTGS", "amount": r.rtgs_history, "date": r.rtgs_date, "note": r.note})
    timeline.sort(key=lambda x: (x["date"], x["id"]), reverse=True)

    return render(
        request,
        "detail.html",
        {
            "active_nav": "entries",
            "entry": entry,
            "cash_detail": cash_detail,
            "diesel_detail": diesel_detail,
            "rtgs_detail": rtgs_detail,
            "timeline": timeline,
            "today_iso": timezone.localdate().isoformat(),
            "selected_firm_id": str(entry.firm_name_id),
        },
    )


# ---------------------------------------------------------------------------
# Add / Edit / Delete Entries
# ---------------------------------------------------------------------------
@login_required
def add_entry(request):
    firm_id = request.GET.get("id") or request.GET.get("firm") or request.POST.get("firm_name")
    default_firm = Firm.objects.filter(id=int(firm_id)).first() if firm_id and str(firm_id).isdigit() else Firm.objects.first()

    if request.method == "POST":
        form = AddEntryForm(request.POST)
        if form.is_valid():
            entry = form.save()
            # Record initial payment history entries if > 0
            if entry.cash > 0:
                CashHistory.objects.create(
                    cash_entry=entry,
                    cash_history=entry.cash,
                    cash_date=entry.date,
                    note="Initial cash advance",
                )
            if entry.diesel > 0:
                DieselHistory.objects.create(
                    diesel_entry=entry,
                    diesel_history=entry.diesel,
                    diesel_date=entry.date,
                    note="Initial diesel advance",
                )
            if entry.rtgs > 0:
                RtgsHistory.objects.create(
                    rtgs_entry=entry,
                    rtgs_history=entry.rtgs,
                    rtgs_date=entry.date,
                    note="Initial RTGS advance",
                )
            messages.success(request, f"Entry LR #{entry.lr_no} created successfully.")
            return redirect(f"{reverse('entries_list')}?firm={entry.firm_name_id}")
        else:
            messages.error(request, "Please correct the highlighted fields below.")
    else:
        initial = {
            "date": timezone.localdate(),
            "lr_no": _next_lr_number(default_firm.id if default_firm else None),
            "status": "pending",
            "amount": Decimal("0.00"),
            "cash": Decimal("0.00"),
            "diesel": Decimal("0.00"),
            "rtgs": Decimal("0.00"),
            "commission": Decimal("0.00"),
            "company_frade": Decimal("0.00"),
        }
        if default_firm:
            initial["firm_name"] = default_firm.id
        form = AddEntryForm(initial=initial)

    return render(
        request,
        "add_entry1.html",
        {
            "active_nav": "add_entry",
            "form": form,
            "firm_name": default_firm,
            "selected_firm_id": str(default_firm.id) if default_firm else "",
            "is_edit": False,
        },
    )


@login_required
def edit_entry(request, pk):
    entry = get_object_or_404(Entries, id=pk)
    if request.method == "POST":
        form = AddEntryForm(request.POST, instance=entry)
        if form.is_valid():
            updated = form.save()
            messages.success(request, f"Entry LR #{updated.lr_no} updated successfully.")
            return redirect(f"{reverse('entries_list')}?firm={updated.firm_name_id}")
        else:
            messages.error(request, "Please fix the validation errors below.")
    else:
        form = AddEntryForm(instance=entry)

    return render(
        request,
        "add_entry1.html",
        {
            "active_nav": "entries",
            "form": form,
            "entry": entry,
            "firm_name": entry.firm_name,
            "selected_firm_id": str(entry.firm_name_id),
            "is_edit": True,
        },
    )


@login_required
def update_entry(request):
    u_id = request.POST.get("u_id") or request.GET.get("u_id")
    if u_id and str(u_id).isdigit():
        return redirect("edit_entry", pk=int(u_id))
    return redirect("entries_list")


@login_required
def save_update(request):
    if request.method != "POST":
        return redirect("entries_list")
    entry_id = request.POST.get("id")
    entry = get_object_or_404(Entries, id=entry_id)
    form = AddEntryForm(request.POST, instance=entry)
    if form.is_valid():
        form.save()
        messages.success(request, f"Entry LR #{entry.lr_no} updated successfully.")
        return redirect(f"{reverse('entries_list')}?firm={entry.firm_name_id}")
    return render(
        request,
        "add_entry1.html",
        {"active_nav": "entries", "form": form, "entry": entry, "firm_name": entry.firm_name, "is_edit": True},
    )


@login_required
def delete_go(request):
    entry_id = request.GET.get("delete")
    entry = get_object_or_404(Entries, id=entry_id)
    return render(request, "delete.html", {"entry": entry, "firm_id": entry.firm_name_id})


@login_required
@require_POST
def delete_entry(request):
    entry_id = request.POST.get("d_id")
    entry = get_object_or_404(Entries, id=entry_id)
    firm_id = entry.firm_name_id
    lr_no = entry.lr_no
    entry.delete()
    if request.headers.get("X-Requested-With") == "XMLHttpRequest":
        return JsonResponse({"ok": True, "message": f"Entry LR #{lr_no} deleted."})
    messages.success(request, f"Entry LR #{lr_no} deleted successfully.")
    return redirect(f"{reverse('entries_list')}?firm={firm_id}")


# ---------------------------------------------------------------------------
# AJAX APIs: Inline Status Update, Bulk Actions, Quick Payments
# ---------------------------------------------------------------------------
@login_required
@require_POST
def api_update_status(request):
    try:
        payload = json.loads(request.body.decode("utf-8")) if request.content_type == "application/json" else request.POST
    except Exception:
        payload = request.POST

    entry_id = payload.get("id")
    new_status = str(payload.get("status", "")).strip().lower()
    if new_status not in ("pending", "done", "cancel"):
        return JsonResponse({"ok": False, "error": "Invalid status value."}, status=400)

    entry = get_object_or_404(Entries, id=entry_id)
    old_status = entry.status
    entry.status = new_status
    entry.save(update_fields=["status", "updated_at"])

    return JsonResponse({
        "ok": True,
        "id": entry.id,
        "lr_no": entry.lr_no,
        "old_status": old_status,
        "new_status": entry.status,
        "new_status_label": entry.get_status_display(),
        "message": f"LR #{entry.lr_no} marked as {entry.get_status_display()}",
    })


@login_required
@require_POST
def api_bulk_status(request):
    try:
        payload = json.loads(request.body.decode("utf-8"))
    except Exception:
        return JsonResponse({"ok": False, "error": "Invalid request payload."}, status=400)

    ids = [int(i) for i in payload.get("ids", []) if str(i).isdigit()]
    new_status = str(payload.get("status", "")).strip().lower()
    if not ids or new_status not in ("pending", "done", "cancel"):
        return JsonResponse({"ok": False, "error": "Select entries and a valid status."}, status=400)

    updated = Entries.objects.filter(id__in=ids).update(status=new_status, updated_at=timezone.now())
    return JsonResponse({
        "ok": True,
        "updated": updated,
        "status": new_status,
        "message": f"Updated {updated} entr{'y' if updated == 1 else 'ies'} to {new_status.title()}.",
    })


@login_required
@require_POST
def add_popup_entry(request):
    entry_id = request.POST.get("id")
    col_name = (request.POST.get("col_name") or "").strip().lower()
    amount = _parse_decimal(request.POST.get("cash"), default="-1")
    pay_date_str = (request.POST.get("date") or "").strip()
    note = (request.POST.get("note") or "").strip()

    is_ajax = request.headers.get("X-Requested-With") == "XMLHttpRequest"

    if col_name not in ("cash", "diesel", "rtgs"):
        msg = "Invalid payment type."
        return JsonResponse({"ok": False, "error": msg}, status=400) if is_ajax else redirect("entries_list")

    if amount <= 0:
        msg = "Payment amount must be greater than zero."
        if is_ajax:
            return JsonResponse({"ok": False, "error": msg}, status=400)
        messages.error(request, msg)
        return _safe_redirect_back(request, reverse("entries_list"))

    try:
        pay_date = date.fromisoformat(pay_date_str) if pay_date_str else timezone.localdate()
    except ValueError:
        pay_date = timezone.localdate()

    entry = get_object_or_404(Entries, id=entry_id)

    if col_name == "cash":
        CashHistory.objects.create(cash_entry=entry, cash_history=amount, cash_date=pay_date, note=note)
    elif col_name == "diesel":
        DieselHistory.objects.create(diesel_entry=entry, diesel_history=amount, diesel_date=pay_date, note=note)
    else:
        RtgsHistory.objects.create(rtgs_entry=entry, rtgs_history=amount, rtgs_date=pay_date, note=note)

    entry.recalculate_from_history()

    if is_ajax:
        return JsonResponse({
            "ok": True,
            "entry_id": entry.id,
            "col_name": col_name,
            "cash": str(entry.cash),
            "diesel": str(entry.diesel),
            "rtgs": str(entry.rtgs),
            "total_balance": str(entry.total_balance),
            "payment_progress": entry.payment_progress,
            "message": f"Added {col_name.upper()} payment of ₹{amount:,.2f} to LR #{entry.lr_no}",
        })

    messages.success(request, f"Added {col_name.upper()} payment of ₹{amount:,.2f} to LR #{entry.lr_no}.")
    return _safe_redirect_back(request, f"{reverse('entries_list')}?firm={entry.firm_name_id}")


@login_required
@require_POST
def api_delete_payment(request):
    payment_type = (request.POST.get("type") or "").strip().lower()
    payment_id = request.POST.get("payment_id")

    if payment_type == "cash":
        obj = get_object_or_404(CashHistory, id=payment_id)
        entry = obj.cash_entry
    elif payment_type == "diesel":
        obj = get_object_or_404(DieselHistory, id=payment_id)
        entry = obj.diesel_entry
    elif payment_type == "rtgs":
        obj = get_object_or_404(RtgsHistory, id=payment_id)
        entry = obj.rtgs_entry
    else:
        return JsonResponse({"ok": False, "error": "Invalid payment type."}, status=400)

    obj.delete()
    entry.recalculate_from_history()
    return JsonResponse({
        "ok": True,
        "entry_id": entry.id,
        "cash": str(entry.cash),
        "diesel": str(entry.diesel),
        "rtgs": str(entry.rtgs),
        "total_balance": str(entry.total_balance),
        "payment_progress": entry.payment_progress,
        "message": f"Removed {payment_type.upper()} payment from LR #{entry.lr_no}.",
    })


@login_required
@require_GET
def view_payment_history(request, payment_type):
    entry_id = request.GET.get("eid")
    if payment_type == "cash":
        qs = CashHistory.objects.filter(cash_entry_id=entry_id).order_by("-cash_date", "-id")
        items = [{"id": i.id, "date": i.cash_date.isoformat(), "amount": str(i.cash_history), "note": i.note} for i in qs]
    elif payment_type == "diesel":
        qs = DieselHistory.objects.filter(diesel_entry_id=entry_id).order_by("-diesel_date", "-id")
        items = [{"id": i.id, "date": i.diesel_date.isoformat(), "amount": str(i.diesel_history), "note": i.note} for i in qs]
    elif payment_type == "rtgs":
        qs = RtgsHistory.objects.filter(rtgs_entry_id=entry_id).order_by("-rtgs_date", "-id")
        items = [{"id": i.id, "date": i.rtgs_date.isoformat(), "amount": str(i.rtgs_history), "note": i.note} for i in qs]
    else:
        return JsonResponse({"status": 0, "entry_history": []})

    return JsonResponse({"status": 1 if items else 0, "entry_history": items, "type": payment_type})


@login_required
def view_cash_popup_entry(request):
    return view_payment_history(request, "cash")


@login_required
def view_diesel_popup_entry(request):
    return view_payment_history(request, "diesel")


@login_required
def view_rtgs_popup_entry(request):
    return view_payment_history(request, "rtgs")


# ---------------------------------------------------------------------------
# Analytics Pages: Vehicles, Routes, Firms
# ---------------------------------------------------------------------------
@login_required
def vehicles_view(request):
    firm_id = request.GET.get("firm", "")
    qs, meta = filter_entries({"firm": firm_id, "q": ""})
    vehicles = (
        qs.values("vehicle_no")
        .annotate(
            trips=Count("id"),
            pending_trips=Count("id", filter=Q(status="pending")),
            done_trips=Count("id", filter=Q(status="done")),
            total_freight=Sum("amount"),
            total_cash=Sum("cash"),
            total_diesel=Sum("diesel"),
            total_rtgs=Sum("rtgs"),
            total_balance=Sum("total_balance"),
            last_trip=Max("date"),
        )
        .order_by("-total_freight")
    )
    q = (request.GET.get("q") or "").strip()
    if q:
        vehicles = vehicles.filter(vehicle_no__icontains=q)

    return render(
        request,
        "vehicles.html",
        {
            "active_nav": "vehicles",
            "vehicles": vehicles,
            "selected_firm_id": meta["firm_id"],
            "selected_firm": meta["firm_obj"],
            "q": q,
        },
    )


@login_required
def routes_view(request):
    firm_id = request.GET.get("firm", "")
    qs, meta = filter_entries({"firm": firm_id, "q": ""})
    routes = (
        qs.values("location")
        .annotate(
            trips=Count("id"),
            pending_trips=Count("id", filter=Q(status="pending")),
            total_freight=Sum("amount"),
            avg_freight=Avg("amount"),
            total_balance=Sum("total_balance"),
            last_trip=Max("date"),
        )
        .order_by("-total_freight")
    )
    q = (request.GET.get("q") or "").strip()
    if q:
        routes = routes.filter(location__icontains=q)

    return render(
        request,
        "routes.html",
        {
            "active_nav": "routes",
            "routes": routes,
            "selected_firm_id": meta["firm_id"],
            "selected_firm": meta["firm_obj"],
            "q": q,
        },
    )


@login_required
def firms_view(request):
    if request.method == "POST":
        form = FirmForm(request.POST)
        if form.is_valid():
            firm = form.save()
            messages.success(request, f"Firm '{firm.firm_name}' added successfully.")
            return redirect("firms_view")
    else:
        form = FirmForm()

    firm_cards = []
    for f in Firm.objects.all():
        f_kpis = compute_summary_kpis(Entries.objects.filter(firm_name=f))
        firm_cards.append({"firm": f, "kpis": f_kpis})

    return render(
        request,
        "firms.html",
        {
            "active_nav": "firms",
            "firm_cards": firm_cards,
            "form": form,
        },
    )


# ---------------------------------------------------------------------------
# Background Reports & Notification Bell API
# ---------------------------------------------------------------------------
@login_required
@require_POST
def api_generate_report(request):
    try:
        payload = json.loads(request.body.decode("utf-8")) if request.content_type == "application/json" else request.POST.dict()
    except Exception:
        payload = request.POST.dict()

    report_format = str(payload.get("format", "pdf")).strip().lower()
    if report_format not in ("pdf", "excel", "csv"):
        return JsonResponse({"ok": False, "error": "Unsupported report format."}, status=400)

    single_entry_id = payload.get("single_entry_id")
    if single_entry_id and str(single_entry_id).isdigit():
        job = queue_report_job(
            user=request.user,
            report_format="pdf",
            params_dict={},
            single_entry_id=int(single_entry_id),
        )
    else:
        job = queue_report_job(
            user=request.user,
            report_format=report_format,
            params_dict=payload,
        )

    return JsonResponse({
        "ok": True,
        "job": _serialize_job(job),
        "message": f"{job.get_report_format_display()} is generating in the background. You'll be notified in the bell icon when ready.",
    })


@login_required
@require_GET
def api_notifications(request):
    jobs = ReportJob.objects.filter(user=request.user)[:12]
    unread_count = ReportJob.objects.filter(user=request.user, is_read=False).count()
    generating_count = ReportJob.objects.filter(
        user=request.user, status__in=["pending", "processing"]
    ).count()
    return JsonResponse({
        "ok": True,
        "unread_count": unread_count,
        "generating_count": generating_count,
        "notifications": [_serialize_job(j) for j in jobs],
    })


@login_required
@require_POST
def api_mark_notifications_read(request):
    job_id = request.POST.get("id")
    if not job_id and request.content_type == "application/json":
        try:
            job_id = json.loads(request.body.decode("utf-8")).get("id")
        except Exception:
            job_id = None

    qs = ReportJob.objects.filter(user=request.user)
    if job_id and str(job_id).isdigit():
        qs = qs.filter(id=int(job_id))
    qs.update(is_read=True)
    return JsonResponse({"ok": True})


@login_required
def report_download(request, job_id):
    job = get_object_or_404(ReportJob, id=job_id, user=request.user)
    if (
        job.status != "ready"
        or not is_safe_report_path(job.file_path)
        or not os.path.exists(job.file_path)
    ):
        raise Http404("Report file is not available.")

    job.is_read = True
    job.save(update_fields=["is_read"])

    content_types = {
        "pdf": "application/pdf",
        "excel": "application/vnd.ms-excel",
        "csv": "text/csv",
    }
    response = FileResponse(
        open(job.file_path, "rb"),
        content_type=content_types.get(job.report_format, "application/octet-stream"),
        as_attachment=True,
        filename=job.file_name or f"report.{job.report_format}",
    )
    return response


@login_required
def reports_center(request):
    jobs = ReportJob.objects.filter(user=request.user)
    return render(
        request,
        "reports.html",
        {
            "active_nav": "reports",
            "jobs": jobs,
        },
    )


@login_required
@require_POST
def report_delete(request, job_id):
    job = get_object_or_404(ReportJob, id=job_id, user=request.user)
    if is_safe_report_path(job.file_path) and os.path.exists(job.file_path):
        try:
            os.remove(job.file_path)
        except OSError:
            pass
    job.delete()
    messages.success(request, "Report deleted.")
    return redirect("reports_center")


# ---------------------------------------------------------------------------
# Direct synchronous export endpoints (kept for backwards compatibility)
# ---------------------------------------------------------------------------
@login_required
def export_excel(request):
    data = request.POST if request.method == "POST" else request.GET
    qs, meta = filter_entries({
        "q": data.get("excel") or data.get("q") or "",
        "firm": data.get("firm_id") or data.get("firm") or "",
    })
    kpis = compute_summary_kpis(qs)
    excel_bytes = _build_excel_bytes(qs, kpis, meta["summary"])
    response = HttpResponse(excel_bytes, content_type="application/vnd.ms-excel")
    response["Content-Disposition"] = f'attachment; filename="SGT_Entries_{timezone.localdate().isoformat()}.xls"'
    return response


@login_required
def export_excel_without_search(request):
    return export_excel(request)


@login_required
def pdf_report_all_create(request):
    qs, meta = filter_entries(request.GET)
    kpis = compute_summary_kpis(qs)
    pdf_bytes = _build_pdf_bytes(qs, kpis, meta["summary"])
    response = HttpResponse(pdf_bytes, content_type="application/pdf")
    response["Content-Disposition"] = 'inline; filename="Shri_Ganesh_Transport_Report.pdf"'
    return response


@login_required
def pdf_report_create(request, pk):
    entry = get_object_or_404(Entries.objects.select_related("firm_name"), id=pk)
    pdf_bytes = _build_pdf_bytes(None, None, f"LR #{entry.lr_no}", single_entry=entry)
    response = HttpResponse(pdf_bytes, content_type="application/pdf")
    response["Content-Disposition"] = f'inline; filename="SGT_LR_{entry.lr_no}.pdf"'
    return response


@login_required
def pdf_report_for_search(request):
    data = request.POST if request.method == "POST" else request.GET
    qs, meta = filter_entries({
        "q": data.get("query") or data.get("q") or "",
        "firm": data.get("firm_id") or data.get("firm") or "",
    })
    kpis = compute_summary_kpis(qs)
    pdf_bytes = _build_pdf_bytes(qs, kpis, meta["summary"])
    response = HttpResponse(pdf_bytes, content_type="application/pdf")
    response["Content-Disposition"] = 'inline; filename="SGT_Search_Report.pdf"'
    return response


@login_required
def from_to_date_pdf(request):
    data = request.POST if request.method == "POST" else request.GET
    qs, meta = filter_entries({
        "firm": data.get("firm_id") or data.get("firm") or "",
        "from_date": data.get("fromdate") or data.get("from_date") or "",
        "to_date": data.get("todate") or data.get("to_date") or "",
    })
    kpis = compute_summary_kpis(qs)
    pdf_bytes = _build_pdf_bytes(qs, kpis, meta["summary"])
    response = HttpResponse(pdf_bytes, content_type="application/pdf")
    response["Content-Disposition"] = 'inline; filename="SGT_DateRange_Report.pdf"'
    return response
