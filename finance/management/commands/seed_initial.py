"""Начальное заполнение справочников под учёт фондов. Безопасно запускать повторно."""

from django.core.management.base import BaseCommand

from finance.models import Account, Category, DocumentKind, FundingSource, Organization, PaymentType

FUNDS = {
    "ПФ Регионального Развития": ["Расчётный счёт"],
    "ПФ Развития": ["Счёт …764", "Счёт …429", "Счёт …178"],
}

DOC_KINDS = [
    "Письмо-запрос", "Заявление", "Протокол", "Договор", "ТН/УПД/Акт", "Копия ТН/УПД/Акта",
    "Договор пожертвования", "Договор пожертвования ТМЦ", "Отчёт о целевом использовании",
    "Расписки", "Авансовый отчёт",
]

# тип платежа: (обязательные документы, нужен ли благополучатель)
PAYMENT_TYPES = {
    "Нужды Фонда": (["Договор", "ТН/УПД/Акт"], False),
    "Реализация проекта Фонда": (["Протокол", "Договор", "ТН/УПД/Акт"], False),
    "Приобретение в рамках СВО": (["Договор", "ТН/УПД/Акт"], False),
    "Приобретение для ЮЛ": (["Договор", "ТН/УПД/Акт", "Договор пожертвования ТМЦ"], True),
    "Приобретение для ФЛ": (["Заявление", "Договор", "ТН/УПД/Акт", "Договор пожертвования"], True),
    "Оплата за ЮЛ": (["Письмо-запрос", "Копия ТН/УПД/Акта"], True),
    "Перевод д/с ЮЛ": (["Договор пожертвования", "Отчёт о целевом использовании"], True),
    "Возврат пожертвования": ([], False),
}

SOURCES = {"Свободные средства": False, "Целевое пожертвование": True, "СВО": False}

# Статьи = строки квартального отчёта о деятельности фонда
INCOME = {
    "Пожертвования": "пожертвован,благотворит,уставная деятельность,уставную деятельность",
    "Возвраты от поставщиков": "возврат",
    "Возмещение расходов": "возмещение",
    "Проценты по депозитам": "процент",
    "Прочие поступления": "",
}
EXPENSE = {
    "Банковская комиссия": "комисси",
    "Оплата труда Президента (без НДФЛ и взносов)": "заработн,зарплат",
    "Оплата услуг ГПХ для нужд фонда (без НДФЛ и взносов)": "гпх",
    "НДФЛ и страховые взносы": "ндфл,страхов,единый налоговый,енп",
    "Налог на прибыль": "налог на прибыль",
    "Авансовые отчёты": "подотчет,под отчет",
    "Благотворительная деятельность (уставные расходы)": "",
    "Хозяйственные нужды фонда": "аренд,связь,интернет,коммунальн,канцел",
    "Возврат пожертвований": "возврат пожертв",
}
TRANSFERS = {"Перевод между своими счетами": "собственных средств,между счетами", "Размещение на депозит": "депозит"}


class Command(BaseCommand):
    help = "Создаёт фонды, счета и справочники (статьи, типы платежей, виды документов, источники средств)"

    def handle(self, *args, **opts):
        for org_name, accounts in FUNDS.items():
            org, _ = Organization.objects.get_or_create(name=org_name)
            for acc in accounts:
                Account.objects.get_or_create(organization=org, name=acc)

        kinds = {}
        for i, name in enumerate(DOC_KINDS):
            kinds[name], _ = DocumentKind.objects.get_or_create(name=name, defaults={"order": i})

        for i, (name, (docs, benef)) in enumerate(PAYMENT_TYPES.items()):
            pt, created = PaymentType.objects.get_or_create(name=name, defaults={"order": i, "needs_beneficiary": benef})
            if created:
                pt.required_docs.set([kinds[d] for d in docs])

        for name, targeted in SOURCES.items():
            FundingSource.objects.get_or_create(name=name, defaults={"is_targeted": targeted})

        for kind, items in (("income", INCOME), ("expense", EXPENSE)):
            for i, (name, kw) in enumerate(items.items(), 1):
                Category.objects.get_or_create(name=name, kind=kind, parent=None, defaults={"keywords": kw, "order": i})
        for kind in ("income", "expense"):
            for name, kw in TRANSFERS.items():
                Category.objects.get_or_create(name=name, kind=kind, parent=None, defaults={"keywords": kw, "is_transfer": True, "order": 900})

        self.stdout.write(self.style.SUCCESS(
            f"Фондов: {Organization.objects.count()}, счетов: {Account.objects.count()}, статей: {Category.objects.count()}, "
            f"типов платежей: {PaymentType.objects.count()}, видов документов: {DocumentKind.objects.count()}"
        ))
