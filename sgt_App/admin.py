from django.contrib import admin
from sgt_App.models import Entries, Firm, CashHistory, DieselHistory, RtgsHistory, ReportJob


@admin.register(Entries)
class EntriesAdmin(admin.ModelAdmin):
    list_display = [
        "id",
        "date",
        "firm_name",
        "lr_no",
        "vehicle_no",
        "location",
        "party_name",
        "amount",
        "cash",
        "diesel",
        "rtgs",
        "commission",
        "company_frade",
        "total_balance",
        "status",
    ]
    list_filter = ["firm_name", "status", "date"]
    search_fields = ("vehicle_no", "location", "lr_no", "party_name", "driver_name")
    list_editable = ["status"]


@admin.register(Firm)
class FirmAdmin(admin.ModelAdmin):
    list_display = ["id", "firm_name", "phone", "gst_number"]


@admin.register(ReportJob)
class ReportJobAdmin(admin.ModelAdmin):
    list_display = ["id", "title", "report_format", "status", "row_count", "is_read", "created_at"]
    list_filter = ["report_format", "status", "is_read"]


admin.site.register(CashHistory)
admin.site.register(DieselHistory)
admin.site.register(RtgsHistory)
