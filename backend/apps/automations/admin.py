from django.contrib import admin

from .models import Automation, AutomationRun, AutomationStep


@admin.register(Automation)
class AutomationAdmin(admin.ModelAdmin):
    list_display = ["name", "last_event_at", "created_at"]
    search_fields = ["name"]


class AutomationStepInline(admin.TabularInline):
    model = AutomationStep
    extra = 0
    fields = ["order", "name", "status", "message", "link", "expected_minutes", "started_at", "ended_at"]
    readonly_fields = fields
    show_change_link = True


@admin.register(AutomationRun)
class AutomationRunAdmin(admin.ModelAdmin):
    list_display = ["__str__", "title", "status", "started_at", "ended_at", "last_event_at"]
    list_filter = ["automation", "status"]
    search_fields = ["automation__name", "run_id", "title"]
    inlines = [AutomationStepInline]


@admin.register(AutomationStep)
class AutomationStepAdmin(admin.ModelAdmin):
    list_display = ["__str__", "status", "started_at", "ended_at"]
    list_filter = ["status", "run__automation"]
    search_fields = ["name", "run__run_id", "run__automation__name"]
    raw_id_fields = ["run"]
