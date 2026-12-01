"""Импорт банковской выписки в формате 1CClientBankExchange (выгрузка «в 1С» из любого банк-клиента)."""

import hashlib
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal

from .models import Category, Counterparty, Transaction


@dataclass
class ParsedDoc:
    fields: dict = field(default_factory=dict)

    def get(self, key, default=""):
        return self.fields.get(key, default).strip()


def decode(raw: bytes) -> str:
    for enc in ("utf-8-sig", "cp1251"):
        try:
            text = raw.decode(enc)
            if "1CClientBankExchange" in text[:200]:
                return text
        except UnicodeDecodeError:
            continue
    raise ValueError("Файл не похож на выписку в формате 1CClientBankExchange")


def parse(text: str):
    header, docs, current = {}, [], None
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        if line.startswith("СекцияДокумент"):
            current = ParsedDoc()
            current.fields["_type"] = line.partition("=")[2]
            continue
        if line == "КонецДокумента":
            if current is not None:
                docs.append(current)
            current = None
            continue
        if "=" not in line:
            continue
        key, _, value = line.partition("=")
        if current is not None:
            current.fields[key] = value
        else:
            header.setdefault(key, value)
    return header, docs


def _date(value: str):
    value = value.strip()
    if not value:
        return None
    return datetime.strptime(value, "%d.%m.%Y").date()


def _match_category(direction, text):
    text = text.lower()
    for cat in Category.objects.filter(kind=direction).exclude(keywords="").order_by("-is_transfer", "name"):
        for kw in cat.keywords.split(","):
            kw = kw.strip().lower()
            if kw and kw in text:
                return cat
    return None


def _counterparty(name, inn, kpp, acc, bik, bank):
    name = name.strip() or "Без названия"
    cp = None
    if inn:
        cp = Counterparty.objects.filter(inn=inn).first()
    if cp is None:
        cp = Counterparty.objects.filter(name=name, inn=inn).first()
    if cp is None:
        kind = "person" if len(inn) == 12 and not name.upper().startswith(("ИП", "ИНДИВИДУАЛЬНЫЙ")) else ("ip" if len(inn) == 12 else "legal")
        cp = Counterparty.objects.create(
            name=name, inn=inn, kpp=kpp if kpp != "0" else "", account_number=acc, bik=bik, bank_name=bank, kind=kind
        )
    return cp


def import_statement(raw: bytes, account, dry_run=False):
    """Возвращает dict со статистикой. Дубликаты (по ключу импорта) пропускаются."""
    header, docs = parse(decode(raw))
    our = account.number.strip()
    stats = {"created": 0, "skipped_duplicates": 0, "skipped_foreign": 0, "uncategorized": 0, "rows": []}

    for d in docs:
        payer_acc = d.get("ПлательщикСчет") or d.get("ПлательщикРасчСчет")
        recv_acc = d.get("ПолучательСчет") or d.get("ПолучательРасчСчет")
        if our and payer_acc == our:
            direction = Transaction.EXPENSE
            cp_args = (
                d.get("Получатель1") or d.get("Получатель"), d.get("ПолучательИНН"), d.get("ПолучательКПП"),
                recv_acc, d.get("ПолучательБИК"), d.get("ПолучательБанк1"),
            )
            op_date = _date(d.get("ДатаСписано")) or _date(d.get("Дата"))
        elif our and recv_acc == our:
            direction = Transaction.INCOME
            cp_args = (
                d.get("Плательщик1") or d.get("Плательщик"), d.get("ПлательщикИНН"), d.get("ПлательщикКПП"),
                payer_acc, d.get("ПлательщикБИК"), d.get("ПлательщикБанк1"),
            )
            op_date = _date(d.get("ДатаПоступило")) or _date(d.get("Дата"))
        else:
            stats["skipped_foreign"] += 1
            continue

        amount = Decimal(d.get("Сумма", "0").replace(",", ".") or "0")
        number = d.get("Номер")
        purpose = d.get("НазначениеПлатежа")
        key_src = f"{account.pk}|{d.get('Дата')}|{number}|{amount}|{payer_acc}|{recv_acc}|{purpose}"
        ext_id = hashlib.sha1(key_src.encode("utf-8")).hexdigest()

        if Transaction.objects.filter(account=account, external_id=ext_id).exists():
            stats["skipped_duplicates"] += 1
            continue

        own_inn = account.organization.inn
        if own_inn and cp_args[1] == own_inn:  # платёж самим себе — перевод между своими счетами
            category = Category.objects.filter(kind=direction, is_transfer=True, name__startswith="Перевод").first()
        else:
            category = _match_category(direction, f"{purpose} {cp_args[0]}")
        if category is None:
            stats["uncategorized"] += 1
        stats["rows"].append({"date": op_date, "direction": direction, "amount": amount, "cp": cp_args[0], "purpose": purpose, "category": category})

        if dry_run:
            stats["created"] += 1
            continue

        Transaction.objects.create(
            account=account,
            date=op_date or date.today(),
            direction=direction,
            amount=amount,
            category=category,
            counterparty=_counterparty(*cp_args),
            purpose=purpose,
            doc_number=number,
            external_id=ext_id,
        )
        stats["created"] += 1

    return stats
