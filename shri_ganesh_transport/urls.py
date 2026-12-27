from django.contrib import admin
from django.urls import include, path

from sgt_App import views

urlpatterns = [
    path("admin/", admin.site.urls),

    # Primary Dashboard & Navigation
    path("", views.dashboard_view, name="dashboard"),
    path("dashboard/", views.dashboard_view, name="dashboard_home"),
    path("index_view/<int:id>/", views.index_view, name="index_view"),

    # Unified Entries Ledger
    path("entries/", views.entries_list, name="entries_list"),
    path("view_entry/", views.view_entry, name="view_entry"),
    path("view_entry1/<int:firm_id>/", views.view_entry1, name="view_entry1"),
    path("<int:lr_no>/", views.entry_detail, name="entry_detail"),
    path("entries/<int:lr_no>/", views.entry_detail, name="entry_detail_alt"),

    # CRUD
    path("add_entry/", views.add_entry, name="add_entry"),
    path("entries/<int:pk>/edit/", views.edit_entry, name="edit_entry"),
    path("update_entry/", views.update_entry, name="update_entry"),
    path("save_update/", views.save_update, name="save_update"),
    path("delete_go/", views.delete_go, name="delete_go"),
    path("delete_entry/", views.delete_entry, name="delete_entry"),

    # Search / Filter aliases
    path("search/", views.search, name="search"),
    path("showresult/", views.showresult, name="showresult"),

    # Business Analytics Views
    path("vehicles/", views.vehicles_view, name="vehicles_view"),
    path("routes/", views.routes_view, name="routes_view"),
    path("firms/", views.firms_view, name="firms_view"),

    # Background Reports & Notification Bell API
    path("reports/", views.reports_center, name="reports_center"),
    path("reports/<int:job_id>/download/", views.report_download, name="report_download"),
    path("reports/<int:job_id>/delete/", views.report_delete, name="report_delete"),
    path("api/reports/generate/", views.api_generate_report, name="api_generate_report"),
    path("api/notifications/", views.api_notifications, name="api_notifications"),
    path("api/notifications/read/", views.api_mark_notifications_read, name="api_mark_notifications_read"),

    # Inline AJAX Actions
    path("api/entries/status/", views.api_update_status, name="api_update_status"),
    path("api/entries/bulk-status/", views.api_bulk_status, name="api_bulk_status"),
    path("api/payments/delete/", views.api_delete_payment, name="api_delete_payment"),

    # Payment history & add
    path("add_popup_entry/", views.add_popup_entry, name="add_popup_entry"),
    path("view_cash_popup_entry/", views.view_cash_popup_entry, name="view_cash_popup_entry"),
    path("view_diesel_popup_entry/", views.view_diesel_popup_entry, name="view_diesel_popup_entry"),
    path("view_rtgs_popup_entry/", views.view_rtgs_popup_entry, name="view_rtgs_popup_entry"),

    # Synchronous Report Exports (backwards-compatible)
    path("export_excel/", views.export_excel, name="export_excel"),
    path("export_excel_without_search/", views.export_excel_without_search, name="export_excel_without_search"),
    path("pdf_report_all_create/", views.pdf_report_all_create, name="pdf_report_all_create"),
    path("pdf/<int:pk>/", views.pdf_report_create, name="pdf_report"),
    path("search_pdf/", views.pdf_report_for_search, name="search_result_pdf"),
    path("from_to_date_pdf/", views.from_to_date_pdf, name="from_to_date_pdf"),

    # Auth (Rate-limited login overrides default Django login view)
    path("accounts/login/", views.RateLimitLoginView.as_view(), name="login"),
    path("accounts/", include("django.contrib.auth.urls")),
    path("logout/", views.logout_view, name="logout_page"),
]
