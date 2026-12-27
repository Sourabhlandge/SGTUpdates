from decimal import Decimal
from django.db import models
from django.db.models import Sum
from django.contrib.auth.models import User
from django.urls import reverse
from django.utils import timezone
from django.utils.text import slugify


class Firm(models.Model):
    firm_name = models.CharField(max_length=100)
    address = models.CharField(max_length=255, blank=True, default="")
    phone = models.CharField(max_length=30, blank=True, default="")
    gst_number = models.CharField(max_length=30, blank=True, default="")
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["firm_name"]

    def __str__(self):
        return self.firm_name


class Entries(models.Model):
    STATUS_CHOICES = (
        ("pending", "Pending"),
        ("done", "Done"),
        ("cancel", "Cancel"),
    )

    firm_name = models.ForeignKey(Firm, on_delete=models.CASCADE, related_name="entries")
    date = models.DateField(db_index=True)
    lr_no = models.IntegerField(db_index=True)
    vehicle_no = models.CharField(max_length=100, db_index=True)
    location = models.CharField(max_length=200, db_index=True)
    slug = models.SlugField(max_length=200, db_index=True, blank=True, default="")

    # Business details (additive, optional)
    party_name = models.CharField(max_length=150, blank=True, default="", db_index=True)
    driver_name = models.CharField(max_length=120, blank=True, default="")
    driver_phone = models.CharField(max_length=25, blank=True, default="")
    notes = models.TextField(blank=True, default="")

    # Financials
    amount = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal("0.00"))
    cash = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal("0.00"))
    diesel = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal("0.00"))
    rtgs = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal("0.00"))
    company_frade = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal("0.00"))
    commission = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal("0.00"))
    total_balance = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal("0.00"))

    status = models.CharField(
        max_length=10, choices=STATUS_CHOICES, default="pending", db_index=True
    )
    flag = models.BooleanField(default=True)

    created_at = models.DateTimeField(default=timezone.now)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "entries"
        ordering = ["-date", "-id"]
        verbose_name = "Entry"
        verbose_name_plural = "Entries"

    def __str__(self):
        return f"LR #{self.lr_no} - {self.vehicle_no.upper()}"

    def save(self, *args, **kwargs):
        if not self.slug and self.vehicle_no:
            self.slug = slugify(f"{self.lr_no}-{self.vehicle_no}")[:200]
        self.vehicle_no = (self.vehicle_no or "").strip().upper()
        self.location = (self.location or "").strip()
        self.party_name = (self.party_name or "").strip()
        self.driver_name = (self.driver_name or "").strip()
        self.amount = Decimal(self.amount or 0)
        self.cash = Decimal(self.cash or 0)
        self.diesel = Decimal(self.diesel or 0)
        self.rtgs = Decimal(self.rtgs or 0)
        self.commission = Decimal(self.commission or 0)
        self.company_frade = Decimal(self.company_frade or 0)
        self.total_balance = self.amount - (
            self.cash + self.diesel + self.rtgs + self.commission
        )
        super().save(*args, **kwargs)

    @property
    def total_received(self):
        return (self.cash or Decimal("0")) + (self.diesel or Decimal("0")) + (self.rtgs or Decimal("0"))

    @property
    def net_profit(self):
        """Estimated margin: company freight minus truck freight (plus commission)."""
        if self.company_frade and self.company_frade > 0:
            return (self.company_frade - self.amount) + (self.commission or Decimal("0"))
        return self.commission or Decimal("0")

    @property
    def payment_progress(self):
        if not self.amount or self.amount <= 0:
            return 100
        settled = self.total_received + (self.commission or Decimal("0"))
        pct = int(round((settled / self.amount) * 100))
        return max(0, min(100, pct))

    def recalculate_from_history(self):
        cash_total = self.my_cash.aggregate(total=Sum("cash_history"))["total"] or Decimal("0.00")
        diesel_total = self.my_diesel.aggregate(total=Sum("diesel_history"))["total"] or Decimal("0.00")
        rtgs_total = self.my_rtgs.aggregate(total=Sum("rtgs_history"))["total"] or Decimal("0.00")
        self.cash = cash_total
        self.diesel = diesel_total
        self.rtgs = rtgs_total
        self.save()

    def get_absolute_url(self):
        return reverse("entry_detail", args=[self.id])


class CashHistory(models.Model):
    cash_entry = models.ForeignKey(Entries, related_name="my_cash", on_delete=models.CASCADE)
    cash_history = models.DecimalField(max_digits=12, decimal_places=2)
    cash_date = models.DateField()
    note = models.CharField(max_length=255, blank=True, default="")
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["-cash_date", "-id"]

    def __str__(self):
        return f"Cash ₹{self.cash_history} on {self.cash_date}"


class DieselHistory(models.Model):
    diesel_entry = models.ForeignKey(Entries, related_name="my_diesel", on_delete=models.CASCADE)
    diesel_history = models.DecimalField(max_digits=12, decimal_places=2)
    diesel_date = models.DateField()
    note = models.CharField(max_length=255, blank=True, default="")
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["-diesel_date", "-id"]

    def __str__(self):
        return f"Diesel ₹{self.diesel_history} on {self.diesel_date}"


class RtgsHistory(models.Model):
    rtgs_entry = models.ForeignKey(Entries, related_name="my_rtgs", on_delete=models.CASCADE)
    rtgs_history = models.DecimalField(max_digits=12, decimal_places=2)
    rtgs_date = models.DateField()
    note = models.CharField(max_length=255, blank=True, default="")
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["-rtgs_date", "-id"]

    def __str__(self):
        return f"RTGS ₹{self.rtgs_history} on {self.rtgs_date}"


class ReportJob(models.Model):
    FORMAT_CHOICES = (
        ("pdf", "PDF Report"),
        ("excel", "Excel Report"),
        ("csv", "CSV Export"),
    )
    STATUS_CHOICES = (
        ("pending", "Queued"),
        ("processing", "Generating"),
        ("ready", "Ready"),
        ("failed", "Failed"),
    )

    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="report_jobs")
    title = models.CharField(max_length=200)
    report_format = models.CharField(max_length=10, choices=FORMAT_CHOICES, default="pdf")
    status = models.CharField(max_length=15, choices=STATUS_CHOICES, default="pending", db_index=True)
    filters_summary = models.CharField(max_length=400, blank=True, default="")
    file_path = models.CharField(max_length=500, blank=True, default="")
    file_name = models.CharField(max_length=255, blank=True, default="")
    file_size = models.PositiveIntegerField(default=0)
    row_count = models.PositiveIntegerField(default=0)
    error_message = models.TextField(blank=True, default="")
    is_read = models.BooleanField(default=False, db_index=True)
    created_at = models.DateTimeField(default=timezone.now, db_index=True)
    completed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at", "-id"]

    def __str__(self):
        return f"{self.title} ({self.status})"

    @property
    def human_size(self):
        if self.file_size < 1024:
            return f"{self.file_size} B"
        elif self.file_size < 1024 * 1024:
            return f"{self.file_size / 1024:.1f} KB"
        return f"{self.file_size / (1024 * 1024):.1f} MB"
