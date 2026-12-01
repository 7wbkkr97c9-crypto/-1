"""Формирование документов из .docx-шаблонов (docxtpl)."""

import io
from datetime import date
from decimal import Decimal

from django.core.files.base import ContentFile
from docxtpl import DocxTemplate
from num2words import num2words

MONTHS = ["января", "февраля", "марта", "апреля", "мая", "июня", "июля", "августа", "сентября", "октября", "ноября", "декабря"]


def date_words(d):
    return f"«{d.day:02d}» {MONTHS[d.month - 1]} {d.year} г." if d else ""


def money(value):
    if value is None:
        return ""
    value = Decimal(value).quantize(Decimal("0.01"))
    rub, kop = divmod(value, 1)
    return f"{int(rub):,}".replace(",", " ") + f",{int(kop * 100):02d}"


def _plural(n, one, few, many):
    n = abs(int(n)) % 100
    if 11 <= n <= 14:
        return many
    return {1: one, 2: few, 3: few, 4: few}.get(n % 10, many)


def money_words(value):
    """50000.5 -> «Пятьдесят тысяч рублей 50 копеек» (копейки цифрами, как принято в документах)."""
    if value is None:
        return ""
    value = Decimal(value).quantize(Decimal("0.01"))
    rub, kop = int(value), int((value - int(value)) * 100)
    words = f"{num2words(rub, lang='ru')} {_plural(rub, 'рубль', 'рубля', 'рублей')} {kop:02d} {_plural(kop, 'копейка', 'копейки', 'копеек')}"
    return words[:1].upper() + words[1:]


def _obj(o, fields):
    if o is None:
        return {}
    return {f: getattr(o, f) for f in fields}


ORG_FIELDS = ["name", "full_name", "inn", "kpp", "ogrn", "address", "director", "director_position", "accountant"]
CP_FIELDS = ["name", "inn", "kpp", "account_number", "bank_name", "bik", "address", "phone", "email", "representative"]


def build_context(organization, number, doc_date, transaction=None, counterparty=None, project=None, extra=None):
    if transaction is not None:
        counterparty = counterparty or transaction.counterparty
        project = project or transaction.project
    account = transaction.account if transaction else organization.accounts.filter(kind="bank", is_active=True).first()

    ctx = {
        "номер": number,
        "дата": doc_date.strftime("%d.%m.%Y"),
        "дата_прописью": date_words(doc_date),
        "фонд": _obj(organization, ORG_FIELDS),
        "счёт": _obj(account, ["name", "number", "bank_name", "bik", "corr_account"]),
        "контрагент": _obj(counterparty, CP_FIELDS),
        "проект": _obj(project, ["name", "budget", "start_date", "end_date"]),
        "операция": {},
    }
    if transaction is not None:
        ctx["операция"] = {
            "дата": transaction.date.strftime("%d.%m.%Y"),
            "дата_прописью": date_words(transaction.date),
            "сумма": money(transaction.amount),
            "сумма_прописью": money_words(transaction.amount),
            "назначение": transaction.purpose,
            "номер_пп": transaction.doc_number,
            "статья": str(transaction.category or ""),
            "тип_платежа": str(transaction.payment_type or ""),
            "источник": str(transaction.funding_source or ""),
            "цель": transaction.target_purpose,
            "документы": [str(d) for d in transaction.documents.all()],
        }
        ctx["благополучатель"] = _obj(transaction.beneficiary, CP_FIELDS)
        if transaction.direction == "income" and transaction.is_targeted:
            exps = list(transaction.target_expenses.select_related("counterparty", "beneficiary").order_by("date"))
            spent = sum((e.amount for e in exps), Decimal(0))
            ctx["расходы"] = [
                {
                    "n": i, "дата": e.date.strftime("%d.%m.%Y"), "сумма": money(e.amount),
                    "контрагент": e.counterparty.name if e.counterparty else "",
                    "благополучатель": e.beneficiary.name if e.beneficiary else "",
                    "назначение": e.purpose, "документы": "; ".join(str(d) for d in e.documents.all()),
                }
                for i, e in enumerate(exps, 1)
            ]
            ctx["израсходовано"] = money(spent)
            ctx["израсходовано_прописью"] = money_words(spent)
            ctx["остаток"] = money(transaction.amount - spent)
    if extra:
        ctx.update(extra)
    return ctx


def render(template_obj, context) -> bytes:
    template_obj.file.open("rb")
    try:
        tpl = DocxTemplate(io.BytesIO(template_obj.file.read()))
    finally:
        template_obj.file.close()
    tpl.render(context, autoescape=True)
    out = io.BytesIO()
    tpl.save(out)
    return out.getvalue()


def generate(template_obj, organization, number, doc_date=None, transaction=None, counterparty=None, project=None):
    from .models import GeneratedDocument

    doc_date = doc_date or date.today()
    ctx = build_context(organization, number, doc_date, transaction, counterparty, project)
    content = render(template_obj, ctx)
    gd = GeneratedDocument(
        template=template_obj, organization=organization, number=number, date=doc_date,
        transaction=transaction, counterparty=counterparty or (transaction.counterparty if transaction else None),
        project=project or (transaction.project if transaction else None),
    )
    safe_num = "".join(c for c in number if c.isalnum() or c in "-_") or "б-н"
    gd.file.save(f"{template_obj.name}_{safe_num}_{doc_date:%Y%m%d}.docx", ContentFile(content), save=True)
    return gd
