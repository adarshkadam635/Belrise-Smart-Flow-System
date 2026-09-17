"""
Organisation hierarchy:

    Organization -> Plant -> Department -> Process -> Machine -> User

``Process`` and ``Machine`` live in :mod:`apps.master_data` because they are
also master-data records; the FK chain is completed there.
"""
from __future__ import annotations

from django.db import models

from apps.core.models import ActivatableModel, AuthoredModel


class Organization(ActivatableModel, AuthoredModel):
    code = models.CharField(max_length=20, unique=True)
    name = models.CharField(max_length=150)
    legal_name = models.CharField(max_length=200, blank=True)
    address = models.TextField(blank=True)
    city = models.CharField(max_length=80, blank=True)
    state = models.CharField(max_length=80, blank=True)
    country = models.CharField(max_length=80, default="India")
    gstin = models.CharField(max_length=20, blank=True)
    logo = models.ImageField(upload_to="organizations/", blank=True, null=True)

    class Meta:
        ordering = ["name"]
        verbose_name = "Organization"

    def __str__(self) -> str:
        return self.name


class Plant(ActivatableModel, AuthoredModel):
    organization = models.ForeignKey(Organization, on_delete=models.PROTECT, related_name="plants")
    code = models.CharField(max_length=20, unique=True)
    name = models.CharField(max_length=150)
    location = models.CharField(max_length=150, blank=True)
    incharge = models.CharField(max_length=120, blank=True)

    class Meta:
        ordering = ["name"]

    def __str__(self) -> str:
        return self.name


class Department(ActivatableModel, AuthoredModel):
    plant = models.ForeignKey(Plant, on_delete=models.PROTECT, related_name="departments")
    code = models.CharField(max_length=30, unique=True)
    name = models.CharField(max_length=150)
    head = models.CharField(max_length=120, blank=True)

    class Meta:
        ordering = ["name"]

    def __str__(self) -> str:
        return self.name


class Shift(ActivatableModel, AuthoredModel):
    plant = models.ForeignKey(Plant, on_delete=models.CASCADE, related_name="shifts")
    code = models.CharField(max_length=20)
    name = models.CharField(max_length=60)
    start_time = models.TimeField()
    end_time = models.TimeField()

    class Meta:
        ordering = ["start_time"]
        constraints = [
            models.UniqueConstraint(fields=["plant", "code"], name="uniq_shift_per_plant")
        ]

    def __str__(self) -> str:
        return self.name

    @property
    def window(self) -> str:
        return f"{self.start_time:%I:%M %p} - {self.end_time:%I:%M %p}"
