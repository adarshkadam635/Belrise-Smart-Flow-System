from django.contrib import admin

from .models import Department, Organization, Plant, Shift


@admin.register(Organization)
class OrganizationAdmin(admin.ModelAdmin):
    list_display = ("code", "name", "city", "is_active")
    search_fields = ("code", "name")


@admin.register(Plant)
class PlantAdmin(admin.ModelAdmin):
    list_display = ("code", "name", "organization", "location", "is_active")
    list_filter = ("organization", "is_active")
    search_fields = ("code", "name")


@admin.register(Department)
class DepartmentAdmin(admin.ModelAdmin):
    list_display = ("code", "name", "plant", "head", "is_active")
    list_filter = ("plant", "is_active")
    search_fields = ("code", "name")


@admin.register(Shift)
class ShiftAdmin(admin.ModelAdmin):
    list_display = ("code", "name", "plant", "start_time", "end_time", "is_active")
    list_filter = ("plant",)
