from decimal import Decimal

from django.db import models
from django.db.models import Sum


class Organization(models.Model):
    """Фонд (юрлицо)."""

    name = models.CharField("Краткое название", max_length=200)
    full_name = models.CharField("Полное наименование", max_length=500, blank=True)
    inn = models.CharField("ИНН", max_length=12, blank=True)
    kpp = models.CharField("КПП", max_length=9, blank=True)
    ogrn = models.CharField("ОГРН", max_length=15, blank=True)
    address = models.CharField("Юридический адрес", max_length=500, blank=True)
    director = models.CharField("Руководитель (ФИО)", max_length=200, blank=True)
    director_position = models.CharField("Должность руководителя", max_length=200, blank=True, default="Директор")
    accountant = models.CharField("Главный бухгалтер (ФИО)", max_length=200, blank=True)

    class Meta:
        verbose_name = "Фонд"
        verbose_name_plural = "Фонды"
        ordering = ["name"]

    def __str__(self):
        return self.name


class Account(models.Model):
    """Расчётный счёт, касса и т.п."""

    KIND_CHOICES = [("bank", "Расчётный счёт"), ("cash", "Касса"), ("card", "Карта"), ("other", "Другое")]

    organization = models.ForeignKey(Organization, on_delete=models.PROTECT, related_name="accounts", verbose_name="Фонд")
    name = models.CharField("Название", max_length=200)
    kind = models.CharField("Тип", max_length=10, choices=KIND_CHOICES, default="bank")
    number = models.CharField("Номер счёта", max_length=20, blank=True)
    bank_name = models.CharField("Банк", max_length=200, blank=True)
    bik = models.CharField("БИК", max_length=9, blank=True)
    corr_account = models.CharField("Корр. счёт", max_length=20, blank=True)
    opening_balance = models.DecimalField("Начальный остаток", max_digits=15, decimal_places=2, default=0)
    opening_date = models.DateField("Дата начального остатка", null=True, blank=True)
    is_active = models.BooleanField("Активен", default=True)

    class Meta:
        verbose_name = "Счёт"
        verbose_name_plural = "Счета"
        ordering = ["organization__name", "name"]

    def __str__(self):
        return f"{self.organization} — {self.name}"

    def balance(self, on_date=None):
        qs = self.transactions.all()
        if self.opening_date:
            qs = qs.filter(date__gte=self.opening_date)
        if on_date:
            qs = qs.filter(date__lte=on_date)
        inc = qs.filter(direction=Transaction.INCOME).aggregate(s=Sum("amount"))["s"] or Decimal(0)
        exp = qs.filter(direction=Transaction.EXPENSE).aggregate(s=Sum("amount"))["s"] or Decimal(0)
        return self.opening_balance + inc - exp


class Category(models.Model):
    """Статья доходов/расходов (иерархическая)."""

    KIND_CHOICES = [("income", "Поступление"), ("expense", "Расход")]

    name = models.CharField("Название", max_length=200)
    kind = models.CharField("Вид", max_length=10, choices=KIND_CHOICES)
    parent = models.ForeignKey("self", null=True, blank=True, on_delete=models.PROTECT, related_name="children", verbose_name="Родительская статья")
    keywords = models.TextField(
        "Ключевые слова для автоподбора",
        blank=True,
        help_text="Через запятую. При импорте выписки статья подставится, если слово найдено в назначении платежа или имени контрагента.",
    )

    class Meta:
        verbose_name = "Статья"
        verbose_name_plural = "Статьи доходов и расходов"
        ordering = ["kind", "parent__name", "name"]

    def __str__(self):
        return f"{self.parent.name} / {self.name}" if self.parent else self.name


class Project(models.Model):
    """Программа / проект / грант."""

    organization = models.ForeignKey(Organization, on_delete=models.PROTECT, related_name="projects", verbose_name="Фонд")
    name = models.CharField("Название", max_length=300)
    is_grant = models.BooleanField("Грант / целевое финансирование", default=False)
    grantor = models.ForeignKey("Counterparty", null=True, blank=True, on_delete=models.SET_NULL, verbose_name="Грантодатель")
    budget = models.DecimalField("Бюджет", max_digits=15, decimal_places=2, null=True, blank=True)
    start_date = models.DateField("Начало", null=True, blank=True)
    end_date = models.DateField("Окончание", null=True, blank=True)
    is_active = models.BooleanField("Активен", default=True)
    notes = models.TextField("Примечания", blank=True)

    class Meta:
        verbose_name = "Проект / программа"
        verbose_name_plural = "Проекты и программы"
        ordering = ["-is_active", "name"]

    def __str__(self):
        return self.name

    def spent(self):
        return self.transactions.filter(direction=Transaction.EXPENSE).aggregate(s=Sum("amount"))["s"] or Decimal(0)

    def received(self):
        return self.transactions.filter(direction=Transaction.INCOME).aggregate(s=Sum("amount"))["s"] or Decimal(0)


class Counterparty(models.Model):
    """Контрагент: жертвователь, поставщик, благополучатель."""

    KIND_CHOICES = [("legal", "Юрлицо"), ("ip", "ИП"), ("person", "Физлицо")]

    name = models.CharField("Наименование / ФИО", max_length=300)
    kind = models.CharField("Тип", max_length=10, choices=KIND_CHOICES, default="legal")
    inn = models.CharField("ИНН", max_length=12, blank=True, db_index=True)
    kpp = models.CharField("КПП", max_length=9, blank=True)
    account_number = models.CharField("Р/с", max_length=20, blank=True)
    bank_name = models.CharField("Банк", max_length=200, blank=True)
    bik = models.CharField("БИК", max_length=9, blank=True)
    address = models.CharField("Адрес", max_length=500, blank=True)
    phone = models.CharField("Телефон", max_length=50, blank=True)
    email = models.EmailField("E-mail", blank=True)
    representative = models.CharField("Представитель (ФИО, должность)", max_length=300, blank=True)
    notes = models.TextField("Примечания", blank=True)

    class Meta:
        verbose_name = "Контрагент"
        verbose_name_plural = "Контрагенты"
        ordering = ["name"]

    def __str__(self):
        return f"{self.name} (ИНН {self.inn})" if self.inn else self.name


class Transaction(models.Model):
    INCOME = "income"
    EXPENSE = "expense"
    DIRECTION_CHOICES = [(INCOME, "Поступление"), (EXPENSE, "Списание")]

    account = models.ForeignKey(Account, on_delete=models.PROTECT, related_name="transactions", verbose_name="Счёт")
    date = models.DateField("Дата", db_index=True)
    direction = models.CharField("Направление", max_length=10, choices=DIRECTION_CHOICES)
    amount = models.DecimalField("Сумма", max_digits=15, decimal_places=2)
    category = models.ForeignKey(Category, null=True, blank=True, on_delete=models.PROTECT, related_name="transactions", verbose_name="Статья")
    project = models.ForeignKey(Project, null=True, blank=True, on_delete=models.SET_NULL, related_name="transactions", verbose_name="Проект")
    counterparty = models.ForeignKey(Counterparty, null=True, blank=True, on_delete=models.SET_NULL, related_name="transactions", verbose_name="Контрагент")
    purpose = models.TextField("Назначение платежа", blank=True)
    doc_number = models.CharField("№ документа", max_length=50, blank=True)
    external_id = models.CharField("Ключ импорта", max_length=200, blank=True, db_index=True, editable=False)
    comment = models.TextField("Комментарий", blank=True)
    created_at = models.DateTimeField("Создано", auto_now_add=True)
    updated_at = models.DateTimeField("Изменено", auto_now=True)

    class Meta:
        verbose_name = "Операция"
        verbose_name_plural = "Операции"
        ordering = ["-date", "-id"]

    def __str__(self):
        sign = "+" if self.direction == self.INCOME else "−"
        return f"{self.date:%d.%m.%Y} {sign}{self.amount} {self.purpose[:50]}"

    @property
    def organization(self):
        return self.account.organization


class DocumentTemplate(models.Model):
    """Шаблон документа .docx с полями {{ ... }} (синтаксис docxtpl / Jinja2)."""

    SOURCE_CHOICES = [
        ("transaction", "По операции"),
        ("counterparty", "По контрагенту"),
        ("project", "По проекту"),
        ("free", "Свободный (только фонд)"),
    ]

    name = models.CharField("Название", max_length=200)
    source = models.CharField("Основание", max_length=20, choices=SOURCE_CHOICES, default="transaction")
    file = models.FileField("Файл шаблона (.docx)", upload_to="templates/")
    description = models.TextField("Описание", blank=True)

    class Meta:
        verbose_name = "Шаблон документа"
        verbose_name_plural = "Шаблоны документов"
        ordering = ["name"]

    def __str__(self):
        return self.name


class GeneratedDocument(models.Model):
    template = models.ForeignKey(DocumentTemplate, on_delete=models.PROTECT, verbose_name="Шаблон")
    organization = models.ForeignKey(Organization, on_delete=models.PROTECT, verbose_name="Фонд")
    number = models.CharField("Номер", max_length=50, blank=True)
    date = models.DateField("Дата")
    transaction = models.ForeignKey(Transaction, null=True, blank=True, on_delete=models.SET_NULL, verbose_name="Операция")
    counterparty = models.ForeignKey(Counterparty, null=True, blank=True, on_delete=models.SET_NULL, verbose_name="Контрагент")
    project = models.ForeignKey(Project, null=True, blank=True, on_delete=models.SET_NULL, verbose_name="Проект")
    file = models.FileField("Файл", upload_to="generated/%Y/%m/")
    created_at = models.DateTimeField("Создан", auto_now_add=True)

    class Meta:
        verbose_name = "Сформированный документ"
        verbose_name_plural = "Сформированные документы"
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.template} № {self.number} от {self.date:%d.%m.%Y}"
