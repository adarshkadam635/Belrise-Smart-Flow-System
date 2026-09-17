"""
Real database-backed users, roles and RBAC.

There is no hardcoded frontend authentication anywhere in BUDVE SmartFlow:
every login resolves to a row in ``accounts_user`` and every authorisation
decision resolves to a ``RoleAssignment`` plus Django permissions.
"""
from __future__ import annotations

from django.contrib.auth.models import (
    AbstractBaseUser,
    BaseUserManager,
    Permission,
    PermissionsMixin,
)
from django.db import models
from django.utils import timezone

from apps.core.constants import RoleCode
from apps.core.models import ActivatableModel, TimeStampedModel


class UserManager(BaseUserManager):
    """Users are identified by their Employee ID (the shop-floor "User ID")."""

    use_in_migrations = True

    def _create_user(self, employee_id: str, password: str | None, **extra):
        if not employee_id:
            raise ValueError("Employee ID is required")
        email = self.normalize_email(extra.pop("email", "") or "")
        user = self.model(employee_id=employee_id.strip().upper(), email=email, **extra)
        user.set_password(password)
        user.save(using=self._db)
        return user

    def create_user(self, employee_id, password=None, **extra):
        extra.setdefault("is_staff", False)
        extra.setdefault("is_superuser", False)
        return self._create_user(employee_id, password, **extra)

    def create_superuser(self, employee_id, password=None, **extra):
        extra.setdefault("is_staff", True)
        extra.setdefault("is_superuser", True)
        if extra.get("is_staff") is not True or extra.get("is_superuser") is not True:
            raise ValueError("Superuser must have is_staff=True and is_superuser=True")
        return self._create_user(employee_id, password, **extra)


class User(AbstractBaseUser, PermissionsMixin):
    employee_id = models.CharField(
        "Employee ID / User ID", max_length=40, unique=True, db_index=True
    )
    first_name = models.CharField(max_length=80, blank=True)
    last_name = models.CharField(max_length=80, blank=True)
    email = models.EmailField(blank=True)
    phone = models.CharField(max_length=25, blank=True)
    photo = models.ImageField(upload_to="users/", blank=True, null=True)

    is_active = models.BooleanField(default=True)
    is_staff = models.BooleanField(default=False)
    must_change_password = models.BooleanField(
        default=False, help_text="Force a password reset on next login."
    )
    date_joined = models.DateTimeField(default=timezone.now)
    last_password_change = models.DateTimeField(null=True, blank=True)

    USERNAME_FIELD = "employee_id"
    REQUIRED_FIELDS: list[str] = []

    objects = UserManager()

    class Meta:
        ordering = ["employee_id"]
        verbose_name = "User"

    def __str__(self) -> str:
        return f"{self.full_name} ({self.employee_id})"

    # -- presentation ------------------------------------------------------
    @property
    def full_name(self) -> str:
        name = f"{self.first_name} {self.last_name}".strip()
        return name or self.employee_id

    def get_full_name(self) -> str:
        return self.full_name

    def get_short_name(self) -> str:
        return self.first_name or self.employee_id

    @property
    def initials(self) -> str:
        parts = [p for p in self.full_name.split() if p]
        if len(parts) >= 2:
            return (parts[0][0] + parts[-1][0]).upper()
        return self.full_name[:2].upper()

    # -- roles -------------------------------------------------------------
    @property
    def role_codes(self) -> list[str]:
        return list(self.role_assignments.values_list("role__code", flat=True))

    @property
    def primary_role(self):
        assignment = self.role_assignments.select_related("role").order_by("-is_primary", "id").first()
        return assignment.role if assignment else None

    @property
    def role_label(self) -> str:
        role = self.primary_role
        if role:
            return role.name
        return "System Administrator" if self.is_superuser else "User"

    def has_role(self, *codes: str) -> bool:
        return bool(set(self.role_codes) & set(codes))

    def set_password(self, raw_password):
        super().set_password(raw_password)
        self.last_password_change = timezone.now()


class Role(ActivatableModel, TimeStampedModel):
    """A named bundle of Django permissions - editable by the Super Admin."""

    code = models.CharField(max_length=40, unique=True, choices=RoleCode.choices)
    name = models.CharField(max_length=80)
    description = models.CharField(max_length=255, blank=True)
    is_system = models.BooleanField(
        default=True, help_text="System roles cannot be deleted, only edited."
    )
    permissions = models.ManyToManyField(Permission, blank=True, related_name="budve_roles")

    class Meta:
        ordering = ["name"]

    def __str__(self) -> str:
        return self.name


class RoleAssignment(TimeStampedModel):
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="role_assignments")
    role = models.ForeignKey(Role, on_delete=models.CASCADE, related_name="assignments")
    is_primary = models.BooleanField(default=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["user", "role"], name="uniq_user_role")
        ]
        ordering = ["-is_primary"]

    def __str__(self) -> str:
        return f"{self.user.employee_id} -> {self.role.code}"


class UserProfile(TimeStampedModel):
    """
    Shop-floor context for a user.

    Mirrors the "My Profile" screen: Name, Employee ID, Department, Role,
    Process, Plant, Shift, Email, Phone, Profile Photo.
    """

    user = models.OneToOneField(User, on_delete=models.CASCADE, related_name="profile")
    organization = models.ForeignKey(
        "organizations.Organization", null=True, blank=True,
        on_delete=models.SET_NULL, related_name="members",
    )
    plant = models.ForeignKey(
        "organizations.Plant", null=True, blank=True,
        on_delete=models.SET_NULL, related_name="members",
    )
    department = models.ForeignKey(
        "organizations.Department", null=True, blank=True,
        on_delete=models.SET_NULL, related_name="members",
    )
    process = models.ForeignKey(
        "master_data.Process", null=True, blank=True,
        on_delete=models.SET_NULL, related_name="members",
    )
    machine = models.ForeignKey(
        "master_data.Machine", null=True, blank=True,
        on_delete=models.SET_NULL, related_name="operators",
    )
    shift = models.ForeignKey(
        "organizations.Shift", null=True, blank=True,
        on_delete=models.SET_NULL, related_name="members",
    )
    designation = models.CharField(max_length=120, blank=True)

    class Meta:
        verbose_name = "User profile"

    def __str__(self) -> str:
        return f"Profile of {self.user.employee_id}"


class UserMachineAssignment(TimeStampedModel):
    """Operators may be certified on more than one machine."""

    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="machine_assignments")
    machine = models.ForeignKey(
        "master_data.Machine", on_delete=models.CASCADE, related_name="assigned_users"
    )

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["user", "machine"], name="uniq_user_machine")
        ]


class UserPlantAssignment(TimeStampedModel):
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="plant_assignments")
    plant = models.ForeignKey(
        "organizations.Plant", on_delete=models.CASCADE, related_name="assigned_users"
    )

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["user", "plant"], name="uniq_user_plant")
        ]


class LoginAudit(TimeStampedModel):
    """Successful and failed authentication attempts."""

    employee_id = models.CharField(max_length=40)
    user = models.ForeignKey(User, null=True, blank=True, on_delete=models.SET_NULL)
    successful = models.BooleanField(default=False)
    ip_address = models.GenericIPAddressField(null=True, blank=True)
    user_agent = models.CharField(max_length=300, blank=True)

    class Meta:
        ordering = ["-created_at"]
