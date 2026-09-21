"""Master-data entry forms: Product -> Sub Part -> checksheet / documents."""
from __future__ import annotations

from django import forms

from apps.documents.models import Document
from apps.master_data.models import Product, ProductComponent, QualityParameter


class ProductForm(forms.ModelForm):
    class Meta:
        model = Product
        fields = [
            "product_code", "name", "part_number", "category", "customer",
            "drawing_number", "revision_number", "revision_date", "uom",
            "standard_target_qty", "image", "description", "is_active",
        ]
        widgets = {"revision_date": forms.DateInput(attrs={"type": "date"})}


class SubPartForm(forms.ModelForm):
    class Meta:
        model = ProductComponent
        fields = [
            "part_number", "name", "quantity_per_assembly", "sequence", "dimensions",
            "material", "primary_process", "primary_operation", "image", "is_active",
        ]
        labels = {"part_number": "Sub Part ID", "name": "Sub Part Name"}

    def __init__(self, *args, product, **kwargs):
        super().__init__(*args, **kwargs)
        self.instance.product = product

    def validate_unique(self):
        # ``product`` is not a form field; keep it in so a duplicate Sub Part ID is caught.
        exclude = self._get_validation_exclusions() - {"product"}
        try:
            self.instance.validate_unique(exclude=exclude)
            self.instance.validate_constraints(exclude=exclude)
        except forms.ValidationError as exc:
            self._update_errors(exc)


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


class DocumentForm(forms.ModelForm):
    class Meta:
        model = Document
        fields = ["title", "document_type", "revision", "file", "description"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["file"].required = True
