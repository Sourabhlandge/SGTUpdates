from sgt_App.models import Firm, ReportJob


def global_context(request):
    ctx = {
        "all_firms": Firm.objects.all().order_by("firm_name"),
        "unread_notifications": 0,
        "generating_notifications": 0,
    }
    if request.user.is_authenticated:
        user_jobs = ReportJob.objects.filter(user=request.user)
        ctx["unread_notifications"] = user_jobs.filter(is_read=False).count()
        ctx["generating_notifications"] = user_jobs.filter(
            status__in=["pending", "processing"]
        ).count()
    return ctx
