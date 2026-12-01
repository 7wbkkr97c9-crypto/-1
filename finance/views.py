from datetime import date
from decimal import Decimal

from django import forms
from django.contrib import messages
from django.contrib.admin.views.decorators import staff_member_required
from django.db.models import Q, Sum
from django.db.models.functions import TruncMonth
from django.http import FileResponse
from django.shortcuts import get_object_or_404, redirect, render

from . import bank_import, documents
from .models import Account, Category, Counterparty, DocumentTemplate, Organization, Project, Transaction


def _period(request):
    today = date.today()
    try:
        d_from = date.fromisoformat(request.GET.get("from", ""))
    except ValueError:
        d_from = date(today.year, 1, 1)
    try:
        d_to = date.fromisoformat(request.GET.get("to", ""))
    except ValueError:
        d_to = today
    return d_from, d_to


@staff_member_required
def dashboard(request):
    orgs = Organization.objects.all()
    org_id = request.GET.get("org", "")
    d_from, d_to = _period(request)

    accounts = Account.objects.filter(is_active=True).select_related("organization")
    tx = Transaction.objects.filter(date__gte=d_from, date__lte=d_to)
    if org_id:
        accounts = accounts.filter(organization_id=org_id)
        tx = tx.filter(account__organization_id=org_id)

    income = tx.filter(direction=Transaction.INCOME).aggregate(s=Sum("amount"))["s"] or Decimal(0)
    expense = tx.filter(direction=Transaction.EXPENSE).aggregate(s=Sum("amount"))["s"] or Decimal(0)

    monthly = {}
    for row in tx.annotate(m=TruncMonth("date")).values("m", "direction").annotate(s=Sum("amount")).order_by("m"):
        monthly.setdefault(row["m"].strftime("%m.%Y"), {"income": 0, "expense": 0})[row["direction"]] = float(row["s"])

    def by_category(direction):
        rows = (
            tx.filter(direction=direction)
            .values("category__name", "category__parent__name")
            .annotate(s=Sum("amount"))
            .order_by("-s")
        )
        total = sum(r["s"] for r in rows) or 1
        return [
            {
                "name": (f'{r["category__parent__name"]} / ' if r["category__parent__name"] else "") + (r["category__name"] or "— без статьи —"),
                "sum": r["s"],
                "pct": round(float(r["s"] / total * 100), 1),
            }
            for r in rows
        ]

    projects = Project.objects.filter(is_active=True)
    if org_id:
        projects = projects.filter(organization_id=org_id)

    ctx = {
        "orgs": orgs,
        "org_id": org_id,
        "d_from": d_from,
        "d_to": d_to,
        "accounts": [(a, a.balance(d_to)) for a in accounts],
        "total_balance": sum((a.balance(d_to) for a in accounts), Decimal(0)),
        "income": income,
        "expense": expense,
        "net": income - expense,
        "uncategorized": tx.filter(category__isnull=True).count(),
        "monthly_labels": list(monthly.keys()),
        "monthly_income": [v["income"] for v in monthly.values()],
        "monthly_expense": [v["expense"] for v in monthly.values()],
        "income_by_cat": by_category(Transaction.INCOME),
        "expense_by_cat": by_category(Transaction.EXPENSE),
        "projects": [
            {"p": p, "spent": p.spent(), "received": p.received(),
             "pct": round(float(p.spent() / p.budget * 100), 1) if p.budget else None}
            for p in projects
        ],
    }
    return render(request, "finance/dashboard.html", ctx)


class ImportForm(forms.Form):
    account = forms.ModelChoiceField(Account.objects.filter(is_active=True, kind="bank"), label="Счёт")
    file = forms.FileField(label="Файл выписки (kl_to_1c.txt)")


@staff_member_required
def import_view(request):
    stats = None
    if request.method == "POST":
        form = ImportForm(request.POST, request.FILES)
        if form.is_valid():
            account = form.cleaned_data["account"]
            if not account.number:
                messages.error(request, "У счёта не указан номер — без него не понять, где поступления, а где списания.")
            else:
                try:
                    stats = bank_import.import_statement(form.cleaned_data["file"].read(), account)
                    messages.success(request, f"Загружено операций: {stats['created']}. Без статьи: {stats['uncategorized']}.")
                except ValueError as e:
                    messages.error(request, str(e))
    else:
        form = ImportForm()
    return render(request, "finance/import.html", {"form": form, "stats": stats})


class GenerateForm(forms.Form):
    template = forms.ModelChoiceField(DocumentTemplate.objects.all(), label="Шаблон")
    organization = forms.ModelChoiceField(Organization.objects.all(), label="Фонд")
    number = forms.CharField(label="Номер документа", required=False)
    date = forms.DateField(label="Дата документа", initial=date.today, widget=forms.DateInput(attrs={"type": "date"}))
    transaction = forms.ModelChoiceField(Transaction.objects.select_related("account"), label="Операция", required=False)
    counterparty = forms.ModelChoiceField(Counterparty.objects.all(), label="Контрагент", required=False)
    project = forms.ModelChoiceField(Project.objects.all(), label="Проект", required=False)


@staff_member_required
def generate_document(request):
    initial = {}
    tx_id = request.GET.get("transaction")
    if tx_id:
        t = get_object_or_404(Transaction, pk=tx_id)
        initial = {"transaction": t, "organization": t.account.organization, "counterparty": t.counterparty, "project": t.project}
    form = GenerateForm(request.POST or None, initial=initial)
    if request.method == "POST" and form.is_valid():
        cd = form.cleaned_data
        try:
            gd = documents.generate(
                cd["template"], cd["organization"], cd["number"], cd["date"],
                transaction=cd["transaction"], counterparty=cd["counterparty"], project=cd["project"],
            )
        except Exception as e:  # ошибки в шаблоне показываем пользователю
            messages.error(request, f"Ошибка в шаблоне: {e}")
        else:
            return FileResponse(gd.file.open("rb"), as_attachment=True, filename=gd.file.name.rsplit("/", 1)[-1])
    return render(request, "finance/generate.html", {"form": form})
