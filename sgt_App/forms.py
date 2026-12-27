from django import forms
from django.forms.widgets import DateInput
from sgt_App.models import Entries, Firm


class AddEntryForm(forms.ModelForm):
    class Meta:
        model = Entries
        fields = [
            "date",
            "firm_name",
            "lr_no",
            "vehicle_no",
            "location",
            "party_name",
            "driver_name",
            "driver_phone",
            "amount",
            "cash",
            "diesel",
            "rtgs",
            "commission",
            "company_frade",
            "status",
            "notes",
        ]
        widgets = {
            "date": DateInput(attrs={"type": "date", "class": "form-control"}),
            "firm_name": forms.Select(attrs={"class": "form-select"}),
            "lr_no": forms.NumberInput(attrs={"class": "form-control", "placeholder": "e.g. 1024"}),
            "vehicle_no": forms.TextInput(attrs={"class": "form-control text-uppercase", "placeholder": "e.g. MH-12-AB-1234"}),
            "location": forms.TextInput(attrs={"class": "form-control", "placeholder": "e.g. Pune - Mumbai"}),
            "party_name": forms.TextInput(attrs={"class": "form-control", "placeholder": "Optional party / consignor name"}),
            "driver_name": forms.TextInput(attrs={"class": "form-control", "placeholder": "Optional driver name"}),
            "driver_phone": forms.TextInput(attrs={"class": "form-control", "placeholder": "Optional phone number"}),
            "amount": forms.NumberInput(attrs={"class": "form-control calc-field", "step": "0.01", "min": "0", "placeholder": "0.00"}),
            "cash": forms.NumberInput(attrs={"class": "form-control calc-field", "step": "0.01", "min": "0", "placeholder": "0.00"}),
            "diesel": forms.NumberInput(attrs={"class": "form-control calc-field", "step": "0.01", "min": "0", "placeholder": "0.00"}),
            "rtgs": forms.NumberInput(attrs={"class": "form-control calc-field", "step": "0.01", "min": "0", "placeholder": "0.00"}),
            "commission": forms.NumberInput(attrs={"class": "form-control calc-field", "step": "0.01", "min": "0", "placeholder": "0.00"}),
            "company_frade": forms.NumberInput(attrs={"class": "form-control calc-field", "step": "0.01", "min": "0", "placeholder": "0.00"}),
            "status": forms.Select(attrs={"class": "form-select"}),
            "notes": forms.Textarea(attrs={"class": "form-control", "rows": 2, "placeholder": "Optional trip remarks or delivery notes"}),
        }
        labels = {
            "amount": "Freight Amount (₹)",
            "company_frade": "Company Freight (₹)",
            "lr_no": "LR Number",
            "location": "Route / Location (From - To)",
        }


class FirmForm(forms.ModelForm):
    class Meta:
        model = Firm
        fields = ["firm_name", "phone", "gst_number", "address"]
        widgets = {
            "firm_name": forms.TextInput(attrs={"class": "form-control", "placeholder": "Enter firm name"}),
            "phone": forms.TextInput(attrs={"class": "form-control", "placeholder": "Contact number"}),
            "gst_number": forms.TextInput(attrs={"class": "form-control text-uppercase", "placeholder": "Optional GSTIN"}),
            "address": forms.TextInput(attrs={"class": "form-control", "placeholder": "Office address"}),
        }
