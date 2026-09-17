from django.contrib import admin

from .models import Document, DocumentApproval, DocumentRevision


class DocumentRevisionInline(admin.TabularInline):
    model = DocumentRevision
    extra = 0


@admin.register(Document)
class DocumentAdmin(admin.ModelAdmin):
    list_display = ("document_id", "title", "document_type", "revision", "approval_status",
                    "effective_date", "is_active")
    list_filter = ("document_type", "approval_status", "process")
    search_fields = ("document_id", "title")
    inlines = [DocumentRevisionInline]


admin.site.register([DocumentApproval, DocumentRevision])
