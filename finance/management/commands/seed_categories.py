from django.core.management.base import BaseCommand

from finance.models import Category

INCOME = {
    "Пожертвования": {"От юрлиц": "", "От физлиц": "", "Через платёжные сервисы": "cloudpayments,юкасса,yookassa,миксплат,mixplat"},
    "Гранты и субсидии": {"Президентские гранты": "фпг,президентск", "Субсидии": "субсиди", "Гранты фондов": "грант"},
    "Прочие поступления": {"Проценты банка": "процент", "Возвраты": "возврат"},
}
EXPENSE = {
    "Оплата труда": {"Зарплата": "заработн,зарплат,аванс", "НДФЛ и взносы": "ндфл,страхов,единый налоговый,енп"},
    "Благотворительная помощь": {"Помощь благополучателям": "помощь,лечени", "Закупки для подопечных": ""},
    "Административные расходы": {"Аренда": "аренд", "Связь и интернет": "связь,интернет,телеком", "Банковские комиссии": "комисси", "Бухгалтерия и юристы": "бухгалтер,юридич", "Программное обеспечение": "лицензи,подписк"},
    "Проектные расходы": {"Мероприятия": "мероприят", "Услуги подрядчиков": "", "Материалы": ""},
}

PARENT_KW = {"Пожертвования": "пожертвован,благотворит"}


class Command(BaseCommand):
    help = "Создаёт типовой набор статей доходов и расходов НКО"

    def handle(self, *args, **opts):
        n = 0
        for kind, tree in (("income", INCOME), ("expense", EXPENSE)):
            for parent_name, children in tree.items():
                parent, _ = Category.objects.get_or_create(name=parent_name, kind=kind, parent=None, defaults={"keywords": PARENT_KW.get(parent_name, "")})
                for name, kw in children.items():
                    _, created = Category.objects.get_or_create(name=name, kind=kind, parent=parent, defaults={"keywords": kw})
                    n += created
        self.stdout.write(self.style.SUCCESS(f"Создано статей: {n}"))
