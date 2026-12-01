from datetime import date, timedelta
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
    tx = Transaction.objects.filter(date__gte=d_from, date__lte=d_to).exclude(category__is_transfer=True)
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

    def by_field(field):
        rows = tx.filter(direction=Transaction.EXPENSE).values(field).annotate(s=Sum("amount")).order_by("-s")
        total = sum(r["s"] for r in rows) or 1
        return [{"name": r[field] or "— не указано —", "sum": r["s"], "pct": round(float(r["s"] / total * 100), 1)} for r in rows]

    donations = Transaction.objects.filter(direction=Transaction.INCOME, is_targeted=True).select_related("counterparty", "account__organization")
    if org_id:
        donations = donations.filter(account__organization_id=org_id)
    open_donations = [d for d in donations if d.target_remaining() > 0]

    exp_tx = Transaction.objects.filter(direction=Transaction.EXPENSE, date__gte=d_from, date__lte=d_to).exclude(category__is_transfer=True)
    if org_id:
        exp_tx = exp_tx.filter(account__organization_id=org_id)
    missing_docs = sum(1 for t in exp_tx.filter(payment_type__isnull=False).prefetch_related("documents", "payment_type__required_docs") if t.missing_docs())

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
        "uncategorized": Transaction.objects.filter(date__gte=d_from, date__lte=d_to, category__isnull=True).filter(**({"account__organization_id": org_id} if org_id else {})).count(),
        "no_type": exp_tx.filter(payment_type__isnull=True).count(),
        "missing_docs": missing_docs,
        "by_type": by_field("payment_type__name"),
        "by_source": by_field("funding_source__name"),
        "open_donations": open_donations,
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
    number = forms.CharField(label="Номер документа", required=False, help_text="Оставьте пустым — номер присвоится автоматически по шаблону номера.")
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
            if not cd["number"]:
                cd["number"] = cd["template"].next_number(cd["organization"], cd["date"])
            gd = documents.generate(
                cd["template"], cd["organization"], cd["number"], cd["date"],
                transaction=cd["transaction"], counterparty=cd["counterparty"], project=cd["project"],
            )
        except Exception as e:  # ошибки в шаблоне показываем пользователю
            messages.error(request, f"Ошибка в шаблоне: {e}")
        else:
            return FileResponse(gd.file.open("rb"), as_attachment=True, filename=gd.file.name.rsplit("/", 1)[-1])
    return render(request, "finance/generate.html", {"form": form})


QUARTERS = {1: (1, 3), 2: (4, 6), 3: (7, 9), 4: (10, 12)}


def _quarter_bounds(year, q):
    import calendar
    m1, m2 = QUARTERS[q]
    return date(year, m1, 1), date(year, m2, calendar.monthrange(year, m2)[1])


@staff_member_required
def quarter_report(request):
    """Отчёт о деятельности фонда за квартал (поступления и расходы по статьям)."""
    today = date.today()
    orgs = Organization.objects.all()
    org = get_object_or_404(Organization, pk=request.GET.get("org")) if request.GET.get("org") else orgs.first()
    year = int(request.GET.get("year") or today.year)
    q = int(request.GET.get("q") or (today.month - 1) // 3 + 1)
    d_from, d_to = _quarter_bounds(year, q)

    tx = Transaction.objects.filter(account__organization=org, date__gte=d_from, date__lte=d_to).exclude(category__is_transfer=True)
    def lines(direction):
        cats = list(Category.objects.filter(kind=direction, is_transfer=False, parent__isnull=True).order_by("order", "name"))
        out = []
        for c in cats:
            s = tx.filter(direction=direction).filter(Q(category=c) | Q(category__parent=c)).aggregate(s=Sum("amount"))["s"] or Decimal(0)
            out.append({"name": c.name, "sum": s})
        none = tx.filter(direction=direction, category__isnull=True).aggregate(s=Sum("amount"))["s"]
        if none:
            out.append({"name": "Без статьи", "sum": none})
        return out, sum((r["sum"] for r in out), Decimal(0))

    income, inc_total = lines(Transaction.INCOME)
    expense, exp_total = lines(Transaction.EXPENSE)
    accounts = [(a, a.balance(d_from - timedelta(days=1)), a.balance(d_to)) for a in org.accounts.filter(is_active=True)] if org else []

    if request.GET.get("format") == "xlsx":
        return _quarter_xlsx(org, year, q, income, inc_total, expense, exp_total, accounts)

    return render(request, "finance/quarter.html", {
        "orgs": orgs, "org": org, "year": year, "q": q, "d_from": d_from, "d_to": d_to,
        "income": income, "inc_total": inc_total, "expense": expense, "exp_total": exp_total,
        "accounts": accounts, "years": range(2026, today.year + 2),
    })


def _quarter_xlsx(org, year, q, income, inc_total, expense, exp_total, accounts):
    import io
    from django.http import HttpResponse
    from openpyxl import Workbook
    from openpyxl.styles import Font

    wb = Workbook()
    ws = wb.active
    ws.title = f"{q} кв {year}"
    ws.append([f"Отчёт о деятельности фонда {org.name} за {q} квартал {year} года"])
    ws["A1"].font = Font(bold=True, size=13)
    ws.append([])
    ws.append(["№ п/п", "Поступления", "Сумма", "№ п/п", "Расход", "Сумма"])
    for c in ws[3]:
        c.font = Font(bold=True)
    for i in range(max(len(income), len(expense))):
        row = []
        row += [i + 1, income[i]["name"], float(income[i]["sum"])] if i < len(income) else ["", "", ""]
        row += [i + 1, expense[i]["name"], float(expense[i]["sum"])] if i < len(expense) else ["", "", ""]
        ws.append(row)
    ws.append(["", "Итого", float(inc_total), "", "Итого", float(exp_total)])
    for c in ws[ws.max_row]:
        c.font = Font(bold=True)
    ws.append([])
    ws.append(["", "Счёт", "Остаток на начало", "", "Остаток на конец"])
    for a, b1, b2 in accounts:
        ws.append(["", a.name, float(b1), "", float(b2)])
    for col, w in zip("ABCDEF", [7, 45, 16, 7, 55, 16]):
        ws.column_dimensions[col].width = w
    for row in ws.iter_rows(min_row=4):
        for c in row:
            if isinstance(c.value, float):
                c.number_format = "# ##0.00"
    buf = io.BytesIO()
    wb.save(buf)
    resp = HttpResponse(buf.getvalue(), content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    resp["Content-Disposition"] = f'attachment; filename="report_q{q}_{year}.xlsx"'
    return resp


@staff_member_required
def donations_report(request):
    """Целевые поступления: сколько израсходовано и сколько осталось."""
    orgs = Organization.objects.all()
    org_id = request.GET.get("org", "")
    only_open = request.GET.get("open", "1") == "1"
    qs = Transaction.objects.filter(direction=Transaction.INCOME, is_targeted=True).select_related("counterparty", "account__organization").prefetch_related("target_expenses__counterparty")
    if org_id:
        qs = qs.filter(account__organization_id=org_id)
    rows = []
    for d in qs.order_by("date"):
        spent = d.target_spent()
        if only_open and spent >= d.amount:
            continue
        rows.append({"d": d, "spent": spent, "rest": d.amount - spent, "pct": round(float(spent / d.amount * 100), 1) if d.amount else 0})
    return render(request, "finance/donations.html", {"orgs": orgs, "org_id": org_id, "only_open": only_open, "rows": rows})


@staff_member_required
def protected_media(request, path):
    """Файлы (сканы, шаблоны, сформированные документы) отдаются только вошедшим пользователям."""
    from pathlib import Path

    from django.conf import settings
    from django.http import Http404

    root = Path(settings.MEDIA_ROOT).resolve()
    full = (root / path).resolve()
    if root not in full.parents or not full.is_file():
        raise Http404
    return FileResponse(open(full, "rb"), as_attachment=True, filename=full.name)
