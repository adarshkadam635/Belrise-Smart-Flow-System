from django.contrib import admin
from django.contrib.auth.admin import UserAdmin as BaseUserAdmin

from .models import (
    LoginAudit,
    Role,
    RoleAssignment,
    User,
    UserMachineAssignment,
    UserPlantAssignment,
    UserProfile,
)


class RoleAssignmentInline(admin.TabularInline):
    model = RoleAssignment
    extra = 1


class UserProfileInline(admin.StackedInline):
    model = UserProfile
    can_delete = False


@admin.register(User)
class UserAdmin(BaseUserAdmin):
    ordering = ("employee_id",)
    list_display = ("employee_id", "full_name", "email", "role_label", "is_active", "is_staff")
    list_filter = ("is_active", "is_staff", "role_assignments__role__code")
    search_fields = ("employee_id", "first_name", "last_name", "email")
    inlines = [RoleAssignmentInline, UserProfileInline]
    fieldsets = (
        (None, {"fields": ("employee_id", "password")}),
        ("Personal", {"fields": ("first_name", "last_name", "email", "phone", "photo")}),
        ("Permissions", {"fields": ("is_active", "is_staff", "is_superuser", "groups", "user_permissions")}),
        ("Security", {"fields": ("must_change_password", "last_password_change", "last_login", "date_joined")}),
    )
    add_fieldsets = (
        (None, {"classes": ("wide",), "fields": ("employee_id", "password1", "password2")}),
    )


@admin.register(Role)
class RoleAdmin(admin.ModelAdmin):
    list_display = ("code", "name", "is_system", "is_active")
    filter_horizontal = ("permissions",)


admin.site.register([UserMachineAssignment, UserPlantAssignment])


@admin.register(LoginAudit)
class LoginAuditAdmin(admin.ModelAdmin):
    list_display = ("employee_id", "successful", "ip_address", "created_at")
    list_filter = ("successful",)
    search_fields = ("employee_id",)


admin.site.site_header = "BUDVE SmartFlow Administration"
admin.site.site_title = "BUDVE SmartFlow"
admin.site.index_title = "BELRISE INDUSTRIES"
