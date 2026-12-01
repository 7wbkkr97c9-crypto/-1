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
    order = models.PositiveSmallIntegerField("Порядок в отчёте", default=100)
    is_transfer = models.BooleanField(
        "Внутренний перевод", default=False,
        help_text="Переводы между своими счетами и размещение на депозит не попадают в доходы/расходы в аналитике и отчётах.",
    )
    keywords = models.TextField(
        "Ключевые слова для автоподбора",
        blank=True,
        help_text="Через запятую. При импорте выписки статья подставится, если слово найдено в назначении платежа или имени контрагента.",
    )

    class Meta:
        verbose_name = "Статья"
        verbose_name_plural = "Статьи доходов и расходов"
        ordering = ["kind", "order", "name"]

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


class DocumentKind(models.Model):
    """Вид подтверждающего документа: договор, ТН/УПД/Акт, письмо-запрос…"""

    name = models.CharField("Название", max_length=200, unique=True)
    order = models.PositiveSmallIntegerField("Порядок", default=0)

    class Meta:
        verbose_name = "Вид документа"
        verbose_name_plural = "Виды документов"
        ordering = ["order", "name"]

    def __str__(self):
        return self.name


class PaymentType(models.Model):
    """Тип платежа (нужды Фонда, приобретение для ФЛ, перевод д/с ЮЛ…) и обязательный пакет документов."""

    name = models.CharField("Название", max_length=200, unique=True)
    required_docs = models.ManyToManyField(DocumentKind, blank=True, verbose_name="Обязательные документы")
    needs_beneficiary = models.BooleanField("Нужно указывать благополучателя", default=False)
    order = models.PositiveSmallIntegerField("Порядок", default=0)

    class Meta:
        verbose_name = "Тип платежа"
        verbose_name_plural = "Типы платежей"
        ordering = ["order", "name"]

    def __str__(self):
        return self.name


class FundingSource(models.Model):
    """Источник средств для расхода: свободные средства, целевое пожертвование, СВО."""

    name = models.CharField("Название", max_length=200, unique=True)
    is_targeted = models.BooleanField(
        "Целевой", default=False, help_text="Для расходов из целевых средств нужно указывать, из какого поступления они оплачены."
    )

    class Meta:
        verbose_name = "Источник средств"
        verbose_name_plural = "Источники средств"
        ordering = ["name"]

    def __str__(self):
        return self.name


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
    payment_type = models.ForeignKey(PaymentType, null=True, blank=True, on_delete=models.PROTECT, related_name="transactions", verbose_name="Тип платежа")
    funding_source = models.ForeignKey(FundingSource, null=True, blank=True, on_delete=models.PROTECT, related_name="transactions", verbose_name="Источник средств")
    target_donation = models.ForeignKey(
        "self", null=True, blank=True, on_delete=models.PROTECT, related_name="target_expenses",
        limit_choices_to={"direction": "income", "is_targeted": True},
        verbose_name="Из какого целевого поступления",
    )
    is_targeted = models.BooleanField("Целевое поступление", default=False, help_text="Для поступлений: по нему нужно отчитываться о целевом использовании.")
    target_purpose = models.CharField("Цель / программа", max_length=300, blank=True, help_text="Например: «СВО», «Минсельхоз», «помощь Иванову И.И.»")
    beneficiary = models.ForeignKey(
        Counterparty, null=True, blank=True, on_delete=models.SET_NULL, related_name="benefits",
        verbose_name="Благополучатель / заявитель",
    )
    card_printed = models.BooleanField("Карточка платежа распечатана", default=False)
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

    # --- целевые пожертвования ---
    def target_spent(self):
        return self.target_expenses.aggregate(s=Sum("amount"))["s"] or Decimal(0)

    def target_remaining(self):
        return self.amount - self.target_spent()

    # --- пакет документов ---
    def missing_docs(self):
        if not self.payment_type_id:
            return []
        have = {d.kind_id for d in self.documents.all() if d.received}
        return [k for k in self.payment_type.required_docs.all() if k.pk not in have]


class TransactionDocument(models.Model):
    """Подтверждающий документ по операции."""

    transaction = models.ForeignKey(Transaction, on_delete=models.CASCADE, related_name="documents", verbose_name="Операция")
    kind = models.ForeignKey(DocumentKind, on_delete=models.PROTECT, verbose_name="Вид")
    number = models.CharField("Номер", max_length=100, blank=True)
    date = models.DateField("Дата", null=True, blank=True)
    received = models.BooleanField("Есть в наличии", default=True)
    file = models.FileField("Скан", upload_to="scans/%Y/%m/", blank=True)
    comment = models.CharField("Комментарий", max_length=300, blank=True)

    class Meta:
        verbose_name = "Документ по операции"
        verbose_name_plural = "Документы по операции"
        ordering = ["kind__order"]

    def __str__(self):
        parts = [self.kind.name]
        if self.number:
            parts.append(f"№ {self.number}")
        if self.date:
            parts.append(f"от {self.date:%d.%m.%Y}")
        return " ".join(parts)


class DocumentTemplate(models.Model):
    """Шаблон документа .docx с полями {{ ... }} (синтаксис docxtpl / Jinja2)."""

    SOURCE_CHOICES = [
        ("transaction", "По операции"),
        ("counterparty", "По контрагенту"),
        ("project", "По проекту"),
        ("donation", "Отчёт по целевому поступлению"),
        ("free", "Свободный (только фонд)"),
    ]

    name = models.CharField("Название", max_length=200)
    source = models.CharField("Основание", max_length=20, choices=SOURCE_CHOICES, default="transaction")
    file = models.FileField("Файл шаблона (.docx)", upload_to="templates/")
    number_pattern = models.CharField(
        "Шаблон номера", max_length=100, blank=True,
        help_text="Для автонумерации. {n} — порядковый номер в году по фонду, {date} — дата (дд.мм). Пример: «ДП {n}/ТМЦ от {date}»",
    )
    description = models.TextField("Описание", blank=True)

    class Meta:
        verbose_name = "Шаблон документа"
        verbose_name_plural = "Шаблоны документов"
        ordering = ["name"]

    def __str__(self):
        return self.name

    def next_number(self, organization, doc_date):
        n = GeneratedDocument.objects.filter(template=self, organization=organization, date__year=doc_date.year).count() + 1
        if not self.number_pattern:
            return str(n)
        return self.number_pattern.replace("{n}", str(n)).replace("{date}", doc_date.strftime("%d.%m"))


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
