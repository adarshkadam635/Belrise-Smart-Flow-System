"""Master-data entry forms: component checksheet rows."""
from __future__ import annotations

from django import forms

from apps.master_data.models import QualityParameter


class ChecksheetForm(forms.ModelForm):
    class Meta:
        model = QualityParameter
        fields = [
            "name", "specification", "lower_limit", "upper_limit", "uom",
            "operation", "sequence", "is_critical",
        ]
        labels = {"name": "Parameter"}

    def clean(self):
        data = super().clean()
        low, high = data.get("lower_limit"), data.get("upper_limit")
        if low is not None and high is not None and low > high:
            raise forms.ValidationError("Lower limit cannot exceed upper limit.")
        return data
