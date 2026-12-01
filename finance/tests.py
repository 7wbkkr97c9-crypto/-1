import io
from datetime import date
from decimal import Decimal

from django.contrib.auth.models import User
from django.core.files.base import ContentFile
from django.core.management import call_command
from django.test import TestCase, override_settings
from docx import Document

from .documents import money_words
from .models import (
    Account, Category, DocumentKind, DocumentTemplate, FundingSource, Organization, PaymentType, Transaction,
    TransactionDocument,
)

STATEMENT = """1CClientBankExchange
ВерсияФормата=1.03
Кодировка=Windows
РасчСчет=40703810000000000764
СекцияДокумент=Платежное поручение
Номер=15
Дата=12.01.2027
Сумма=300000.00
ПлательщикСчет=40702810999999999999
ПлательщикИНН=5828003909
Плательщик1=ООО "ПЕНЗАМОЛИНВЕСТ"
ПолучательСчет=40703810000000000764
ПолучательИНН=5800000000
Получатель1=ПФ Развития
НазначениеПлатежа=Благотворительное пожертвование на уставную деятельность. НДС не облагается
ДатаПоступило=12.01.2027
КонецДокумента
СекцияДокумент=Платежное поручение
Номер=3
Дата=15.01.2027
Сумма=1450.00
ПлательщикСчет=40703810000000000764
ПлательщикИНН=5800000000
ПолучательСчет=40702810888888888888
ПолучательИНН=7709876543
Получатель1=ООО "ИНТЕРНЕТ РЕШЕНИЯ"
НазначениеПлатежа=Оплата услуг связи и интернет за январь 2027. Без НДС
ДатаСписано=15.01.2027
КонецДокумента
СекцияДокумент=Платежное поручение
Номер=4
Дата=16.01.2027
Сумма=100000.00
ПлательщикСчет=40703810000000000764
ПлательщикИНН=5800000000
ПолучательСчет=40703810000000000429
ПолучательИНН=5800000000
Получатель1=ПФ Развития
НазначениеПлатежа=Перевод собственных средств
ДатаСписано=16.01.2027
КонецДокумента
КонецФайла
""".encode("cp1251")


@override_settings(MEDIA_ROOT="/tmp/fond-test-media", ALLOWED_HOSTS=["testserver"])
class FlowTest(TestCase):
    def setUp(self):
        call_command("seed_initial", stdout=io.StringIO())
        self.user = User.objects.create_superuser("admin", "", "pass")
        self.client.force_login(self.user)
        self.org = Organization.objects.get(name="ПФ Развития")
        self.org.inn = "5800000000"
        self.org.director = "Петров П.П."
        self.org.save()
        self.acc = Account.objects.get(organization=self.org, name="Счёт …764")
        self.acc.number = "40703810000000000764"
        self.acc.save()

    def _import(self):
        f = io.BytesIO(STATEMENT)
        f.name = "kl_to_1c.txt"
        return self.client.post("/import/", {"account": self.acc.pk, "file": f})

    def test_import_categorizes_and_detects_transfer(self):
        r = self._import()
        self.assertEqual(r.status_code, 200)
        self.assertEqual(Transaction.objects.count(), 3)
        inc = Transaction.objects.get(direction="income")
        self.assertEqual(inc.category.name, "Пожертвования")
        comm = Transaction.objects.get(amount=Decimal("1450"))
        self.assertEqual(comm.category.name, "Хозяйственные нужды фонда")
        tr = Transaction.objects.get(amount=Decimal("100000"))
        self.assertTrue(tr.category.is_transfer)
        self._import()
        self.assertEqual(Transaction.objects.count(), 3, "повторный импорт не должен создавать дубли")

    def test_targeted_donation_documents_and_reports(self):
        self._import()
        donation = Transaction.objects.get(direction="income")
        donation.is_targeted = True
        donation.target_purpose = "Минсельхоз"
        donation.save()

        pt = PaymentType.objects.get(name="Приобретение для ЮЛ")
        exp = Transaction.objects.create(
            account=self.acc, date=date(2027, 1, 20), direction="expense", amount=Decimal("120000"),
            payment_type=pt, funding_source=FundingSource.objects.get(name="Целевое пожертвование"),
            target_donation=donation, category=Category.objects.get(name__startswith="Благотворительная", kind="expense"),
            purpose="Оплата по договору 5",
        )
        self.assertEqual(len(exp.missing_docs()), 3)
        TransactionDocument.objects.create(transaction=exp, kind=DocumentKind.objects.get(name="Договор"), number="5", date=date(2027, 1, 18))
        TransactionDocument.objects.create(transaction=exp, kind=DocumentKind.objects.get(name="ТН/УПД/Акт"), number="77")
        self.assertEqual([k.name for k in exp.missing_docs()], ["Договор пожертвования ТМЦ"])
        self.assertEqual(donation.target_remaining(), Decimal("180000"))

        r = self.client.get("/admin/finance/transaction/?docs=missing")
        self.assertContains(r, "не хватает: 1")
        self.assertEqual(r.context["cl"].result_count, 1)
        r = self.client.get("/admin/finance/transaction/?docs=notype")
        self.assertEqual(r.context["cl"].result_count, 1)  # «связь» без типа платежа; перевод между счетами не в счёт

        for url in ["/", "/reports/donations/", f"/reports/quarter/?org={self.org.pk}&q=1&year=2027",
                    f"/admin/finance/transaction/{donation.pk}/change/", f"/admin/finance/transaction/{exp.pk}/change/",
                    "/admin/finance/paymenttype/", "/documents/new/?transaction=%d" % donation.pk]:
            self.assertEqual(self.client.get(url).status_code, 200, url)

        r = self.client.get(f"/reports/quarter/?org={self.org.pk}&q=1&year=2027")
        income = {x["name"]: x["sum"] for x in r.context["income"]}
        expense = {x["name"]: x["sum"] for x in r.context["expense"]}
        self.assertEqual(income["Пожертвования"], Decimal("300000"))
        self.assertEqual(r.context["exp_total"], Decimal("121450"))  # перевод между счетами не учтён
        r = self.client.get(f"/reports/quarter/?org={self.org.pk}&q=1&year=2027&format=xlsx")
        self.assertTrue(r["Content-Type"].startswith("application/vnd.openxml"))

        # отчёт о целевом использовании с таблицей расходов и автономером
        d = Document()
        d.add_paragraph("Отчёт № {{ номер }} о целевом использовании пожертвования {{ операция.сумма }} от {{ контрагент.name }}")
        d.add_paragraph("{% for r in расходы %}{{ r.n }}. {{ r.дата }} {{ r.сумма }} {{ r.назначение }} [{{ r.документы }}]\n{% endfor %}")
        d.add_paragraph("Израсходовано {{ израсходовано }} ({{ израсходовано_прописью }}), остаток {{ остаток }}")
        buf = io.BytesIO()
        d.save(buf)
        tpl = DocumentTemplate(name="Отчёт о целевом", source="donation", number_pattern="ОЦ {n}/{date}")
        tpl.file.save("report.docx", ContentFile(buf.getvalue()))
        r = self.client.post("/documents/new/", {
            "template": tpl.pk, "organization": self.org.pk, "number": "", "date": "2027-03-31", "transaction": donation.pk,
        })
        self.assertEqual(r.status_code, 200)
        text = "\n".join(p.text for p in Document(io.BytesIO(b"".join(r.streaming_content))).paragraphs)
        self.assertIn("Отчёт № ОЦ 1/31.03", text)
        self.assertIn("300 000,00", text)
        self.assertIn("120 000,00 Оплата по договору 5 [Договор № 5 от 18.01.2027; ТН/УПД/Акт № 77]", text)
        self.assertIn("Сто двадцать тысяч рублей 00 копеек", text)
        self.assertIn("остаток 180 000,00", text)

    def test_money_words(self):
        self.assertEqual(money_words(Decimal("50000")), "Пятьдесят тысяч рублей 00 копеек")
        self.assertEqual(money_words(Decimal("21.01")), "Двадцать один рубль 01 копейка")
        self.assertEqual(money_words(Decimal("1234567.5")), "Один миллион двести тридцать четыре тысячи пятьсот шестьдесят семь рублей 50 копеек")
