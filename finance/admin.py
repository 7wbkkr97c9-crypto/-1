import io

from django.contrib import admin
from django.db.models import Sum
from django.http import HttpResponse
from django.urls import reverse
from django.utils.html import format_html
from openpyxl import Workbook
from openpyxl.styles import Font

from .models import (
    Account, Category, Counterparty, DocumentTemplate, GeneratedDocument, Organization, Project, Transaction,
)

admin.site.site_header = "Учёт фонда"
admin.site.site_title = "Учёт фонда"
admin.site.index_title = "Справочники и операции"


class AccountInline(admin.TabularInline):
    model = Account
    extra = 0
    fields = ["name", "kind", "number", "bank_name", "bik", "opening_balance", "opening_date", "is_active"]


@admin.register(Organization)
class OrganizationAdmin(admin.ModelAdmin):
    list_display = ["name", "inn", "director"]
    inlines = [AccountInline]


@admin.register(Account)
class AccountAdmin(admin.ModelAdmin):
    list_display = ["name", "organization", "kind", "number", "bank_name", "current_balance", "is_active"]
    list_filter = ["organization", "kind", "is_active"]

    @admin.display(description="Остаток")
    def current_balance(self, obj):
        return f"{obj.balance():,.2f}".replace(",", "\u00a0").replace(".", ",")


@admin.register(Category)
class CategoryAdmin(admin.ModelAdmin):
    list_display = ["__str__", "kind", "keywords"]
    list_filter = ["kind"]
    search_fields = ["name", "keywords"]


@admin.register(Project)
class ProjectAdmin(admin.ModelAdmin):
    list_display = ["name", "organization", "is_grant", "budget", "received_sum", "spent_sum", "end_date", "is_active"]
    list_filter = ["organization", "is_grant", "is_active"]
    search_fields = ["name"]
    autocomplete_fields = ["grantor"]

    @admin.display(description="Поступило")
    def received_sum(self, obj):
        return obj.received()

    @admin.display(description="Израсходовано")
    def spent_sum(self, obj):
        return obj.spent()


@admin.register(Counterparty)
class CounterpartyAdmin(admin.ModelAdmin):
    list_display = ["name", "kind", "inn", "phone", "email"]
    list_filter = ["kind"]
    search_fields = ["name", "inn"]


@admin.action(description="Выгрузить в Excel")
def export_xlsx(modeladmin, request, queryset):
    wb = Workbook()
    ws = wb.active
    ws.title = "Операции"
    head = ["Дата", "Фонд", "Счёт", "Направление", "Сумма", "Статья", "Проект", "Контрагент", "ИНН", "Назначение", "№ док.", "Комментарий"]
    ws.append(head)
    for c in ws[1]:
        c.font = Font(bold=True)
    for t in queryset.select_related("account__organization", "category", "project", "counterparty"):
        ws.append([
            t.date, t.account.organization.name, t.account.name, t.get_direction_display(),
            float(t.amount) * (1 if t.direction == Transaction.INCOME else -1),
            str(t.category or ""), str(t.project or ""), t.counterparty.name if t.counterparty else "",
            t.counterparty.inn if t.counterparty else "", t.purpose, t.doc_number, t.comment,
        ])
    for col, width in zip("ABCDEFGHIJKL", [11, 18, 18, 13, 14, 25, 25, 30, 13, 60, 8, 30]):
        ws.column_dimensions[col].width = width
    for row in ws.iter_rows(min_row=2):
        row[0].number_format = "DD.MM.YYYY"
        row[4].number_format = "# ##0.00"
    buf = io.BytesIO()
    wb.save(buf)
    resp = HttpResponse(buf.getvalue(), content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    resp["Content-Disposition"] = 'attachment; filename="operations.xlsx"'
    return resp


@admin.register(Transaction)
class TransactionAdmin(admin.ModelAdmin):
    list_display = ["date_short", "account", "signed_amount", "category", "project", "counterparty", "short_purpose", "doc_link"]
    list_display_links = ["date_short"]
    list_editable = ["category", "project"]
    list_filter = ["account__organization", "account", "direction", "category", "project", ("category", admin.EmptyFieldListFilter), "date"]
    search_fields = ["purpose", "counterparty__name", "counterparty__inn", "comment", "doc_number"]
    date_hierarchy = "date"
    autocomplete_fields = ["counterparty"]
    actions = [export_xlsx]
    list_per_page = 100
    list_select_related = ["account__organization", "category__parent", "project", "counterparty"]

    @admin.display(description="Сумма", ordering="amount")
    def signed_amount(self, obj):
        color = "#1a7f37" if obj.direction == Transaction.INCOME else "#cf222e"
        sign = "+" if obj.direction == Transaction.INCOME else "−"
        return format_html('<b style="color:{};white-space:nowrap">{}{}</b>', color, sign, f"{obj.amount:,.2f}".replace(",", "\u00a0").replace(".", ","))

    @admin.display(description="Дата", ordering="date")
    def date_short(self, obj):
        return obj.date.strftime("%d.%m.%Y")

    @admin.display(description="Назначение")
    def short_purpose(self, obj):
        return (obj.purpose[:80] + "…") if len(obj.purpose) > 80 else obj.purpose

    @admin.display(description="")
    def doc_link(self, obj):
        return format_html('<a href="{}?transaction={}">📄</a>', reverse("generate_document"), obj.pk)

    def changelist_view(self, request, extra_context=None):
        resp = super().changelist_view(request, extra_context)
        try:
            qs = resp.context_data["cl"].queryset
        except (AttributeError, KeyError):
            return resp
        inc = qs.filter(direction=Transaction.INCOME).aggregate(s=Sum("amount"))["s"] or 0
        exp = qs.filter(direction=Transaction.EXPENSE).aggregate(s=Sum("amount"))["s"] or 0
        resp.context_data["totals"] = {"income": inc, "expense": exp, "net": inc - exp}
        return resp


@admin.register(DocumentTemplate)
class DocumentTemplateAdmin(admin.ModelAdmin):
    list_display = ["name", "source", "file"]


@admin.register(GeneratedDocument)
class GeneratedDocumentAdmin(admin.ModelAdmin):
    list_display = ["__str__", "organization", "counterparty", "created_at", "download"]
    list_filter = ["organization", "template"]
    readonly_fields = ["created_at"]

    @admin.display(description="Файл")
    def download(self, obj):
        return format_html('<a href="{}">скачать</a>', obj.file.url) if obj.file else ""
