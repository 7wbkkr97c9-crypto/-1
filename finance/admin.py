import io

from django.contrib import admin
from django.db.models import Count, Q, Sum
from django.http import HttpResponse
from django.urls import reverse
from django.utils.html import format_html, format_html_join
from openpyxl import Workbook
from openpyxl.styles import Font

from .models import (
    Account, Category, Counterparty, DocumentKind, DocumentTemplate, FundingSource, GeneratedDocument,
    Organization, PaymentType, Project, Transaction, TransactionDocument,
)

admin.site.site_header = "ФондЦифра"
admin.site.site_title = "ФондЦифра"
admin.site.index_title = "Справочники и операции"


class NiceTitles:
    """Человеческие заголовки страниц вместо «Выберите Операция для изменения»."""

    def changelist_view(self, request, extra_context=None):
        extra_context = {"title": self.model._meta.verbose_name_plural.capitalize(), **(extra_context or {})}
        return super().changelist_view(request, extra_context)

    def changeform_view(self, request, object_id=None, form_url="", extra_context=None):
        name = self.model._meta.verbose_name.capitalize()
        title = f"{name}: новая запись" if object_id is None else name
        extra_context = {"title": title, **(extra_context or {})}
        return super().changeform_view(request, object_id, form_url, extra_context)


def rub(v):
    return f"{v:,.2f}".replace(",", " ").replace(".", ",")


class AccountInline(admin.TabularInline):
    model = Account
    extra = 0
    fields = ["name", "kind", "number", "bank_name", "bik", "opening_balance", "opening_date", "is_active"]


@admin.register(Organization)
class OrganizationAdmin(NiceTitles, admin.ModelAdmin):
    list_display = ["name", "inn", "director"]
    inlines = [AccountInline]


@admin.register(Account)
class AccountAdmin(NiceTitles, admin.ModelAdmin):
    list_display = ["name", "organization", "kind", "number", "bank_name", "current_balance", "is_active"]
    list_filter = ["organization", "kind", "is_active"]

    @admin.display(description="Остаток")
    def current_balance(self, obj):
        return rub(obj.balance())


@admin.register(Category)
class CategoryAdmin(NiceTitles, admin.ModelAdmin):
    list_display = ["__str__", "kind", "order", "is_transfer", "keywords"]
    list_editable = ["order"]
    list_filter = ["kind", "is_transfer"]
    search_fields = ["name", "keywords"]


@admin.register(DocumentKind)
class DocumentKindAdmin(NiceTitles, admin.ModelAdmin):
    list_display = ["name", "order"]
    list_editable = ["order"]


@admin.register(PaymentType)
class PaymentTypeAdmin(NiceTitles, admin.ModelAdmin):
    list_display = ["name", "docs", "needs_beneficiary", "order"]
    list_editable = ["order"]
    filter_horizontal = ["required_docs"]

    @admin.display(description="Обязательные документы")
    def docs(self, obj):
        return ", ".join(d.name for d in obj.required_docs.all()) or "—"


@admin.register(FundingSource)
class FundingSourceAdmin(NiceTitles, admin.ModelAdmin):
    list_display = ["name", "is_targeted"]


@admin.register(Project)
class ProjectAdmin(NiceTitles, admin.ModelAdmin):
    list_display = ["name", "organization", "is_grant", "budget", "received_sum", "spent_sum", "end_date", "is_active"]
    list_filter = ["organization", "is_grant", "is_active"]
    search_fields = ["name"]
    autocomplete_fields = ["grantor"]

    @admin.display(description="Поступило")
    def received_sum(self, obj):
        return rub(obj.received())

    @admin.display(description="Израсходовано")
    def spent_sum(self, obj):
        return rub(obj.spent())


@admin.register(Counterparty)
class CounterpartyAdmin(NiceTitles, admin.ModelAdmin):
    list_display = ["name", "kind", "inn", "phone", "email"]
    list_filter = ["kind"]
    search_fields = ["name", "inn"]


# ---------------------------------------------------------------- операции

@admin.action(description="Выгрузить в Excel")
def export_xlsx(modeladmin, request, queryset):
    wb = Workbook()
    ws = wb.active
    ws.title = "Операции"
    head = ["Дата", "Фонд", "Счёт", "Направление", "Сумма", "Статья", "Тип платежа", "Источник", "Целевое поступление",
            "Контрагент", "ИНН", "Благополучатель", "Назначение", "Документы", "Не хватает", "Карточка", "Комментарий"]
    ws.append(head)
    for c in ws[1]:
        c.font = Font(bold=True)
    qs = queryset.select_related(
        "account__organization", "category", "payment_type", "funding_source", "counterparty", "beneficiary", "target_donation__counterparty"
    ).prefetch_related("documents__kind", "payment_type__required_docs")
    for t in qs:
        ws.append([
            t.date, t.account.organization.name, t.account.name, t.get_direction_display(),
            float(t.amount) * (1 if t.direction == Transaction.INCOME else -1),
            str(t.category or ""), str(t.payment_type or ""), str(t.funding_source or ""),
            str(t.target_donation.counterparty or "") if t.target_donation else "",
            t.counterparty.name if t.counterparty else "", t.counterparty.inn if t.counterparty else "",
            t.beneficiary.name if t.beneficiary else "", t.purpose,
            "; ".join(str(d) for d in t.documents.all()), ", ".join(k.name for k in t.missing_docs()),
            "да" if t.card_printed else "", t.comment,
        ])
    widths = [11, 18, 14, 13, 14, 28, 24, 20, 24, 30, 13, 28, 60, 40, 30, 9, 30]
    for i, w in enumerate(widths):
        ws.column_dimensions[chr(65 + i)].width = w
    for row in ws.iter_rows(min_row=2):
        row[0].number_format = "DD.MM.YYYY"
        row[4].number_format = "# ##0.00"
    buf = io.BytesIO()
    wb.save(buf)
    resp = HttpResponse(buf.getvalue(), content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    resp["Content-Disposition"] = 'attachment; filename="operations.xlsx"'
    return resp


@admin.action(description="Отметить: карточка платежа распечатана")
def mark_printed(modeladmin, request, queryset):
    queryset.update(card_printed=True)


class TransactionDocumentInline(admin.TabularInline):
    model = TransactionDocument
    extra = 1
    fields = ["kind", "number", "date", "received", "file", "comment"]


class DocsStatusFilter(admin.SimpleListFilter):
    title = "Пакет документов"
    parameter_name = "docs"

    def lookups(self, request, model_admin):
        return [("missing", "Не хватает документов"), ("complete", "Пакет полный"), ("notype", "Расход без типа платежа")]

    def queryset(self, request, qs):
        if self.value() == "notype":
            return qs.filter(direction=Transaction.EXPENSE, payment_type__isnull=True).exclude(category__is_transfer=True)
        if self.value() in ("missing", "complete"):
            qs = qs.filter(direction=Transaction.EXPENSE, payment_type__isnull=False)
            # точная проверка по каждому типу — в Python, объёмы небольшие
            ids = [t.pk for t in qs.prefetch_related("documents", "payment_type__required_docs") if bool(t.missing_docs()) == (self.value() == "missing")]
            return Transaction.objects.filter(pk__in=ids)
        return qs


class TargetFilter(admin.SimpleListFilter):
    title = "Целевые средства"
    parameter_name = "target"

    def lookups(self, request, model_admin):
        return [("donations", "Целевые поступления"), ("no_link", "Целевой расход без привязки к поступлению")]

    def queryset(self, request, qs):
        if self.value() == "donations":
            return qs.filter(direction=Transaction.INCOME, is_targeted=True)
        if self.value() == "no_link":
            return qs.filter(direction=Transaction.EXPENSE, funding_source__is_targeted=True, target_donation__isnull=True)
        return qs


@admin.register(Transaction)
class TransactionAdmin(NiceTitles, admin.ModelAdmin):
    list_display = ["date_short", "account_short", "signed_amount", "counterparty", "docs_status", "payment_type", "funding_source", "category", "short_purpose", "doc_link"]
    list_display_links = ["date_short"]
    list_editable = ["payment_type", "funding_source"]
    list_filter = [
        "account__organization", "account", "direction", DocsStatusFilter, TargetFilter, "payment_type", "funding_source",
        "category", ("category", admin.EmptyFieldListFilter), "card_printed", "date",
    ]
    search_fields = ["purpose", "counterparty__name", "counterparty__inn", "beneficiary__name", "comment", "doc_number", "documents__number"]
    date_hierarchy = "date"
    autocomplete_fields = ["counterparty", "beneficiary", "target_donation"]
    actions = [export_xlsx, mark_printed]
    list_per_page = 100
    list_select_related = ["account__organization", "category", "payment_type", "funding_source", "counterparty"]
    inlines = [TransactionDocumentInline]
    readonly_fields = ["target_info"]
    fieldsets = [
        (None, {"fields": [("account", "date"), ("direction", "amount"), "counterparty", "purpose", "doc_number"]}),
        ("Учёт", {"fields": ["category", "project", ("payment_type", "funding_source"), "beneficiary", "card_printed", "comment"]}),
        ("Целевое использование", {
            "fields": [("is_targeted", "target_purpose"), "target_donation", "target_info"],
            "description": "Для поступления — отметьте «Целевое», если по нему нужен отчёт. Для расхода из целевых средств — укажите поступление.",
        }),
    ]

    def get_queryset(self, request):
        return super().get_queryset(request).prefetch_related("documents", "payment_type__required_docs")

    @admin.display(description="Дата", ordering="date")
    def date_short(self, obj):
        return obj.date.strftime("%d.%m.%Y")

    @admin.display(description="Счёт", ordering="account__name")
    def account_short(self, obj):
        return format_html("{}<br><small>{}</small>", obj.account.organization.name, obj.account.name)

    @admin.display(description="Сумма", ordering="amount")
    def signed_amount(self, obj):
        color = "#1a7f37" if obj.direction == Transaction.INCOME else "#cf222e"
        sign = "+" if obj.direction == Transaction.INCOME else "−"
        return format_html('<b style="color:{};white-space:nowrap">{}{}</b>', color, sign, rub(obj.amount))

    @admin.display(description="Документы")
    def docs_status(self, obj):
        if obj.direction == Transaction.INCOME:
            if obj.is_targeted:
                return format_html('<span style="white-space:nowrap">целевое, остаток {}</span>', rub(obj.target_remaining()))
            return ""
        if not obj.payment_type_id:
            return format_html('<span style="color:#9a6700">нет типа</span>')
        missing = obj.missing_docs()
        if not missing:
            return format_html('<span style="color:#1a7f37">✔ полный</span>')
        return format_html('<span style="color:#cf222e" title="{}">не хватает: {}</span>', ", ".join(k.name for k in missing), len(missing))

    @admin.display(description="Назначение")
    def short_purpose(self, obj):
        return (obj.purpose[:70] + "…") if len(obj.purpose) > 70 else obj.purpose

    @admin.display(description="")
    def doc_link(self, obj):
        return format_html('<a href="{}?transaction={}" title="Сформировать документ">📄</a>', reverse("generate_document"), obj.pk)

    @admin.display(description="Использование")
    def target_info(self, obj):
        if not obj.pk or obj.direction != Transaction.INCOME or not obj.is_targeted:
            return "—"
        rows = format_html_join(
            "", "<li>{} — {} ₽ — {}</li>",
            ((e.date.strftime("%d.%m.%Y"), rub(e.amount), e.counterparty or e.purpose[:60]) for e in obj.target_expenses.all()),
        )
        return format_html(
            "Израсходовано {} из {} ₽, остаток <b>{}</b> ₽<ul>{}</ul>",
            rub(obj.target_spent()), rub(obj.amount), rub(obj.target_remaining()), rows,
        )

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
class DocumentTemplateAdmin(NiceTitles, admin.ModelAdmin):
    list_display = ["name", "source", "number_pattern", "file"]


@admin.register(GeneratedDocument)
class GeneratedDocumentAdmin(NiceTitles, admin.ModelAdmin):
    list_display = ["__str__", "organization", "counterparty", "created_at", "download"]
    list_filter = ["organization", "template"]
    readonly_fields = ["created_at"]

    @admin.display(description="Файл")
    def download(self, obj):
        return format_html('<a href="{}">скачать</a>', obj.file.url) if obj.file else ""
