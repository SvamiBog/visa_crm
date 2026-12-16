"""The guide to the JSON file (backlog 1.28, docs/data-format.md → «Версия 2»): what the
specialist, her AI or her own script needs to make a file of the VisaCRM data format, version 2
— the field description, an example with invented clients and the workspace's own lists. She
chooses the volume: «только основное» or «всё»; the choice changes the guide only, the import
loads every section a file has.

The sections, the field names, the required marks and «дополнительно» are those of
app/core/data_format.py; here is only what a person reads about them, in Russian and English.
The fields of the visa form's data (APPLICANT_DATA, backlog 2.4.4) are named only to a
workspace whose files have them: the caller says so.
Tests keep the lines here, the example and the prompt (app/core/import_prompt.py) in step with
the format: a field added there and not described here fails them.
"""

import copy
import re
from dataclasses import dataclass, field
from datetime import date
from typing import Any, Literal

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.core.data_format import (
    APPLICANT_DATA,
    BY_KEY,
    CODE_LENGTH,
    JSON_FORMAT,
    JSON_VERSION,
    SECTIONS,
    TOP_SECTIONS,
    Column,
    Sheet,
    ValueType,
)
from app.core.data_import.report import DEFAULT_SUBMISSION
from app.core.money import CURRENCIES
from app.core.queues import deadline
from app.core.workbook import MAX_BYTES, MAX_ROWS
from app.models import (
    Country,
    CountryRule,
    LeadChannel,
    Partner,
    Registrar,
    VaultSystem,
    VisaCenter,
    VisaPurpose,
)

Volume = Literal["main", "all"]
VOLUMES: tuple[Volume, ...] = ("main", "all")
# The sections in the order the guide names them: a client's, then a case's.
ORDER = ("clients", "notes", "consultations", "cases", *SECTIONS["cases"][:-1], "accounts")


def _w(language: str, ru: str, en: str) -> str:
    return ru if language == "ru" else en


@dataclass(frozen=True)
class Line:
    """One line of a section's table: fields that go together and what they are."""

    fields: tuple[str, ...]
    ru: str
    en: str
    # How to write the value; None: from the fields' type.
    how_ru: str | None = None
    how_en: str | None = None


def _l(fields: str, ru: str, en: str, how_ru: str | None = None, how_en: str | None = None):
    return Line(tuple(fields.split()), ru, en, how_ru, how_en)


# What a section is and where it lies in the file.
_SECTIONS: dict[str, tuple[str, str]] = {
    "clients": ("клиенты", "clients"),
    "notes": ("заметки к карточке", "notes on the card"),
    "consultations": ("консультации", "consultations"),
    "cases": ("кейсы: одна виза одного заявителя", "cases: one visa of one applicant"),
    "payments": ("оплаты клиента", "the client's payments"),
    "expenses": ("расходы по кейсу", "the case's expenses"),
    "queue": ("записи в лист ожидания", "waiting list entries"),
    "attempts": ("заявки с окном (Франция)", "windowed applications (France)"),
    "bookings": ("брони", "bookings"),
    "accounts": ("учётные записи с паролями", "accounts with passwords"),
}
_WHERE = {
    "top": ("в начале файла", "at the top of the file"),
    "clients": ("в клиенте", "inside a client"),
    "cases": ("в кейсе", "inside a case"),
    "accounts": (
        "в клиенте или в кейсе, а ваши собственные — в начале файла",
        "inside a client or a case, and your own at the top of the file",
    ),
}

LINES: dict[str, tuple[Line, ...]] = {
    "clients": (
        _l(
            "last_name first_name middle_name",
            "фамилия, имя, отчество; нужно имя или фамилия",
            "last name, first name, middle name; a first or a last name is required",
        ),
        _l(
            "last_name_latin first_name_latin",
            "фамилия и имя латиницей, как в паспорте",
            "last and first name in Latin letters, as in the passport",
        ),
        _l("phone", "телефон", "phone"),
        _l("telegram", "Telegram", "Telegram"),
        _l("messenger", "другой мессенджер", "another messenger"),
        _l("messenger_contact", "номер или ник в нём", "the number or username there"),
        _l("email", "почта", "email"),
        _l("birth_date", "дата рождения", "date of birth"),
        _l("channel", "откуда пришёл", "where the client came from"),
        _l("partner", "партнёр, который привёл", "the partner who brought the client"),
        _l("consent_signed_on", "согласие подписано", "consent signed on"),
        _l(
            "contract_number contract_signed_on",
            "номер и дата договора",
            "contract number and date",
        ),
        _l(
            "contract_not_required consent_not_required",
            "клиенту не нужен свой договор, своё согласие",
            "the client needs no contract, no consent of their own",
        ),
        _l(
            "passport_number personal_number",
            "номер паспорта, личный номер",
            "passport number, personal number",
        ),
        _l("nationality", "гражданство", "nationality"),
        _l("sex", "пол", "sex"),
        _l(
            "passport_issued_on passport_expires_on",
            "паспорт выдан, действует до",
            "passport issued on, valid until",
        ),
        _l(
            "passport_issued_by birth_place",
            "кем выдан, место рождения",
            "issued by, place of birth",
        ),
        _l(
            "home_country home_city",
            "страна и город домашнего адреса для анкеты, город латиницей; адрес и работа "
            "загрузятся, только если у клиента есть кейс",
            "country and city of the home address for the visa form, the city in Latin letters; "
            "the address and work load only if the client has a case",
        ),
        _l(
            "home_postcode home_street home_house home_flat",
            "индекс, улица, дом, квартира латиницей; без страны и города адрес не загрузится",
            "postcode, street, house, flat in Latin letters; the address doesn't load without "
            "the country and city",
            "текст до 20 знаков, улица до 200",
            "text up to 20 characters, the street up to 200",
        ),
        _l(
            "occupation",
            "род занятий для анкеты, латиницей",
            "occupation for the visa form, in Latin letters",
        ),
        _l(
            "employer employer_address employer_phone",
            "место работы или учёбы, его адрес и телефон латиницей; без рода занятий они не "
            "загрузятся",
            "employer or school, its address and phone in Latin letters; they don't load "
            "without the occupation",
            "текст: название до 200 знаков, адрес до 300, телефон до 40",
            "text: the name up to 200 characters, the address up to 300, the phone up to 40",
        ),
    ),
    "notes": (
        _l("text", "текст заметки", "the note's text"),
        _l("date", "дата заметки", "the note's date"),
    ),
    "consultations": (
        _l("date", "день консультации", "the day of the consultation"),
        _l(
            "applicants",
            "сколько заявителей; не указано — 1",
            "how many applicants; 1 if not given",
        ),
        _l("destinations", "куда хотят", "where they want to go"),
        _l("decision", "решение клиента", "the client's decision"),
        _l("channel", "откуда пришёл", "where the client came from"),
        _l("trip_planned_on", "планируемая поездка", "planned trip"),
        _l("follow_up_on", "когда вернуться к клиенту", "when to get back to the client"),
        _l(
            "fee_amount fee_currency",
            "стоимость консультации; 0 — бесплатная",
            "the consultation's price; 0 means free",
        ),
        _l("fee_paid fee_paid_on", "оплачена ли и когда", "whether it was paid, and when"),
        _l("notes", "о чём говорили", "what was discussed"),
        _l(
            "code",
            "метка, на которую ссылается кейс",
            "a label a case refers to",
            f"текст до {CODE_LENGTH} знаков, в файле не повторяется",
            f"text up to {CODE_LENGTH} characters, unique in the file",
        ),
    ),
    "cases": (
        _l("destination", "страна визы", "the visa's country"),
        _l(
            "submission_country",
            "страна подачи; не указана — Беларусь",
            "country of application; Belarus if not given",
        ),
        _l("purpose", "цель поездки", "purpose of the trip"),
        _l("city", "город подачи", "city of application"),
        _l("hall", "зал", "hall"),
        _l("registrar", "регистратор", "registrar"),
        _l("vac_number", "номер анкеты в визовом центре", "the visa center's application number"),
        _l("application_email", "почта заявки", "the application's email"),
        _l(
            "application_email_owner",
            "чья почта: клиента, ваша, ваша резервная, регистратора",
            "whose email: the client's, yours, your backup, the registrar's",
        ),
        _l(
            "stage",
            "этап: ожидание, сбор документов, подача, рассмотрение, результат; "
            "не указан — по датам и результату",
            "stage: waiting, documents, submission, review, result; if not given, worked out "
            "from the dates and the outcome",
        ),
        _l(
            "opened_on",
            "дата открытия кейса; не указана — самая ранняя дата кейса",
            "date the case was opened; if not given, the case's earliest date",
        ),
        _l(
            "questionnaire_due_on questionnaire_received_on",
            "опросник для анкеты: вернуть до, получен",
            "form questionnaire: due back by, received",
        ),
        _l("submission_on", "дата подачи", "date of submission"),
        _l(
            "outcome",
            "результат: виза, отказ, не подались",
            "outcome: visa, refusal, not submitted",
        ),
        _l("visa_entries", "сколько въездов", "number of entries"),
        _l("after_appeal", "решение после апелляции", "decided after an appeal"),
        _l("decided_on", "дата решения", "date of the decision"),
        _l(
            "visa_valid_from visa_valid_to stay_days",
            "виза с, виза до, дней пребывания — только если выдана виза",
            "visa valid from, valid to, days of stay; only when a visa was issued",
        ),
        _l(
            "price prepayment consultation_credit",
            "стоимость, предоплата, зачёт консультации — в вашей валюте учёта",
            "price, prepayment, consultation credit — in your accounting currency",
        ),
        _l(
            "partner_terms",
            "условия партнёра: процент, фикс, без выплаты, не учитывается",
            "partner terms: percent, fixed, no payout, not tracked",
        ),
        _l(
            "partner_percent partner_fixed partner_paid_on",
            "процент или сумма партнёру и когда выплачено",
            "percent or amount for the partner, and when it was paid",
        ),
        _l(
            "family",
            "метка семьи, общая у кейсов, которые подаются вместе",
            "a family label shared by the cases submitted together",
        ),
        _l(
            "consultation",
            "`code` консультации, с которой начался кейс; не указан — последняя "
            "консультация клиента до начала кейса",
            "the `code` of the consultation the case began with; if not given, the client's "
            "last consultation before the case",
            "текст",
            "text",
        ),
        _l(
            "source",
            "откуда запись, например «Подача25»; различает кейсы одного человека в одну страну",
            'where the record comes from, such as "Submissions25"; tells apart one person\'s '
            "cases for the same country",
        ),
        _l(
            "registrar_fee registrar_fee_currency registrar_fee_rate",
            "талон регистратору, валюта и курс",
            "the registrar's talon, its currency and rate",
        ),
        _l(
            "registrar_fee_on registrar_fee_settled",
            "дата талона; талон оплачен до CRM",
            "the talon's date; paid before the CRM",
        ),
        _l(
            "arrival_on departure_on",
            "даты прибытия и выезда для анкеты",
            "arrival and departure dates for the visa form",
        ),
    ),
    "payments": (
        _l("date", "день оплаты", "the day of payment"),
        _l("amount", "сумма", "amount", "сумма больше нуля", "an amount above zero"),
        _l("currency", "валюта", "currency"),
        _l(
            "rate",
            "курс; не указан — последний курс Нацбанка на сайте",
            "rate; if not given, the latest National Bank rate on the site",
        ),
        _l("official", "официальный, для налога", "official, for the tax"),
        _l("note", "комментарий", "comment"),
    ),
    "expenses": (
        _l("date", "день расхода", "the day of the expense"),
        _l("description", "на что", "what for"),
        _l("amount", "сумма", "amount", "сумма больше нуля", "an amount above zero"),
        _l("currency rate", "валюта и курс, как у платежа", "currency and rate, as for a payment"),
    ),
    "queue": (
        _l("queued_on", "поставили в очередь", "put in the queue"),
        _l(
            "letter_on",
            "пришло письмо с датой записи",
            "the letter with the appointment date arrived",
        ),
        _l(
            "removed_on removed_reason",
            "когда сняли с очереди и почему",
            "when taken off the queue, and why",
        ),
    ),
    "attempts": (
        _l("sent_on", "заявка отправлена", "application sent"),
        _l(
            "number",
            "номер попытки; не указан — следующая по порядку",
            "attempt number; if not given, the next one",
        ),
        _l(
            "deadline_on",
            "последний день окна; не указан — по правилам страны",
            "the window's last day; if not given, from the country's rule",
        ),
        _l(
            "outcome",
            "итог: дата получена, истекла, отменена; не указан — заявка открыта",
            "outcome: date received, expired, cancelled; if not given, the application is open",
        ),
        _l("closed_on", "дата закрытия", "closed on"),
    ),
    "bookings": (
        _l("place", "отель или рейс", "hotel or flight"),
        _l(
            "kind",
            "вид: отель или авиабронь; не указан — отель",
            "kind: hotel or flight booking; hotel if not given",
        ),
        _l(
            "status",
            "статус: действует, перенесена, отменена",
            "status: active, rescheduled, cancelled",
        ),
        _l("starts_on ends_on", "заезд, выезд", "check-in, check-out"),
        _l(
            "free_cancel_until",
            "бесплатная отмена до, для отеля",
            "free cancellation until, for a hotel",
        ),
        _l("valid_until", "действует до, для авиаброни", "valid until, for a flight booking"),
        _l("reference", "номер брони", "booking number"),
        _l(
            "account",
            "логин учётной записи, на которой бронь",
            "login of the account the booking is on",
            "текст",
            "text",
        ),
        _l("note", "комментарий", "comment"),
    ),
    "accounts": (
        _l(
            "system",
            "система сейфа, например почта, VFS или Booking",
            "vault system, such as email, VFS or Booking",
        ),
        _l("login", "логин", "login"),
        _l(
            "password",
            "пароль, в сейф попадает зашифрованным",
            "password, stored encrypted in the vault",
        ),
        _l("email_owner", "чья почта", "whose email"),
        _l("created_manually", "создала сама", "created by you"),
        _l("extra_id", "дополнительный идентификатор", "extra identifier"),
        _l("note", "заметка", "note"),
    ),
}

# How to write a value of a type, for a field's line.
_HOW: dict[ValueType, tuple[str, str]] = {
    ValueType.TEXT: ("текст", "text"),
    ValueType.DOCUMENT_NUMBER: ("латинские буквы и цифры", "Latin letters and digits"),
    ValueType.DATE: ("дата", "date"),
    ValueType.INT: ("число", "number"),
    ValueType.MONEY: ("сумма", "amount"),
    ValueType.RATE: ("курс", "rate"),
    ValueType.PERCENT: ("процент", "percent"),
    ValueType.CURRENCY: ("валюта", "currency"),
    ValueType.BOOL: ("да / нет", "yes / no"),
    ValueType.PHONE: ("телефон", "phone"),
    ValueType.TELEGRAM: ("ник", "username"),
    ValueType.EMAIL: ("почта", "email address"),
    ValueType.COUNTRY: ("страна", "country"),
    ValueType.COUNTRIES: ("страны", "countries"),
    ValueType.CITY: ("город из ваших направлений", "a city from your directions"),
    ValueType.CHANNEL: ("ваш список", "your list"),
    ValueType.PARTNER: ("ваш список", "your list"),
    ValueType.PURPOSE: ("ваш список", "your list"),
    ValueType.REGISTRAR: ("ваш список", "your list"),
    ValueType.SYSTEM: ("система из вашего сейфа", "a system from your vault"),
    ValueType.SECRET: ("текст", "text"),
    ValueType.CODE: ("текст", "text"),
}

# How values are written: the kind, how, an example.
VALUES: tuple[tuple[tuple[str, str], tuple[str, str], str], ...] = (
    (
        ("Текст", "Text"),
        ("строка, подойдёт и целое число", "a string, or a whole number"),
        '"Минск", 1024',
    ),
    (("Дата", "Date"), ("ГГГГ-ММ-ДД", "YYYY-MM-DD"), '"2026-03-10"'),
    (
        ("Сумма, курс, процент", "Amount, rate, percent"),
        (
            "строка или число, дробь через точку, без пробелов и валюты",
            "a string or a number, a dot for decimals, no spaces or currency",
        ),
        '"800.00", 800',
    ),
    (("Число", "Number"), ("целое", "a whole number"), "2"),
    (
        ("Да / нет", "Yes / no"),
        ("`true` или `false` без кавычек", "`true` or `false` without quotes"),
        "true",
    ),
    (
        ("Валюта", "Currency"),
        (
            f"{', '.join(CURRENCIES[:-1])} или {CURRENCIES[-1]}; не указана — ваша валюта учёта",
            f"{', '.join(CURRENCIES[:-1])} or {CURRENCIES[-1]}; if not given, your accounting "
            "currency",
        ),
        '"EUR"',
    ),
    (
        ("Телефон", "Phone"),
        ("в международном формате, без пробелов", "international format, no spaces"),
        '"+375290000001"',
    ),
    (
        ("Telegram", "Telegram"),
        ("ник, с @ или без", "username, with or without @"),
        '"@demo_client"',
    ),
    (
        ("Код", "Code"),
        ("один из кодов, перечисленных у поля", "one of the codes listed for the field"),
        '"visa"',
    ),
    (
        ("Страна", "Country"),
        ("название или код страны", "a country's name or code"),
        '"Польша", "PL"',
    ),
    (
        ("Страны", "Countries"),
        ("список в квадратных скобках", "a list in square brackets"),
        '["Польша", "LV"]',
    ),
    (
        ("Ваш список", "Your list"),
        (
            "название из ваших списков; новое можно будет добавить при загрузке",
            "a name from your lists; a new one can be added during the import",
        ),
        '"Instagram"',
    ),
)
_VALUE_EXAMPLES_EN = {
    '"Минск", 1024': '"Minsk", 1024',
    '"Польша", "PL"': '"Poland", "PL"',
    '["Польша", "LV"]': '["Poland", "LV"]',
}

_MB = MAX_BYTES // (1024 * 1024)
_ROWS_RU = f"{MAX_ROWS:,}".replace(",", " ")  # 20 000, as Russian writes it

RULES: tuple[tuple[str, str], ...] = (
    (
        f"Один файл JSON в кодировке UTF-8, до {_MB} МБ и {_ROWS_RU} записей. В начале файла "
        "напишите "
        f'`"format": "{JSON_FORMAT}"` и `"version": {JSON_VERSION}`.',
        f"One JSON file in UTF-8, up to {_MB} MB and {MAX_ROWS:,} records. Start it with "
        f'`"format": "{JSON_FORMAT}"` and `"version": {JSON_VERSION}`.',
    ),
    (
        "Обязательно только имя или фамилия клиента, любой раздел можно пропустить. У других "
        "записей обязательные поля отмечены *. Без них запись не загрузится.",
        "Only a client's first or last name is required, and any section can be left out. Other "
        "records have their required fields marked with *. A record without them isn't loaded.",
    ),
    (
        "Если значения нет, не пишите поле или напишите `null`. Поле, которого здесь нет, CRM "
        "не загрузит и назовёт в отчёте, чтобы вы внесли его вручную.",
        "If there's no value, leave the field out or write `null`. A field not described here "
        "isn't loaded, and the report names it so you can enter it by hand.",
    ),
    (
        "Код можно написать словом, например «виза» вместо `visa`. Поле `id` в записи ставит "
        "выгрузка из CRM, заполнять его не нужно.",
        'You can write a word instead of a code, such as "not submitted" for `not_submitted`. '
        "The `id` field comes from the CRM's export, and you don't need to fill it in.",
    ),
    (
        "Повторная загрузка того же файла не создаёт дублей.",
        "Loading the same file again creates no duplicates.",
    ),
)


@dataclass(frozen=True)
class FieldLine:
    fields: tuple[str, ...]
    required: tuple[str, ...]
    extra: bool
    what: str
    how: str


@dataclass(frozen=True)
class SectionGuide:
    name: str
    title: str
    what: str
    where: str
    extra: bool
    lines: tuple[FieldLine, ...]


@dataclass
class Direction:
    country: str
    code: str
    submission: str
    cities: list[str] = field(default_factory=list)


@dataclass
class GuideLists:
    """The workspace's lists the AI writes values from, instead of the old «Справочник»."""

    directions: list[Direction] = field(default_factory=list)
    channels: list[str] = field(default_factory=list)
    partners: list[str] = field(default_factory=list)
    purposes: list[str] = field(default_factory=list)
    registrars: list[str] = field(default_factory=list)
    systems: list[str] = field(default_factory=list)
    # The workspace's accounting currency: a sum without a currency is in it.
    currency: str = "BYN"


# The lists by name, their titles, and whether «только основное» uses them.
LIST_TITLES: tuple[tuple[str, tuple[str, str], bool], ...] = (
    ("channels", ("Каналы прихода", "Lead channels"), True),
    ("partners", ("Партнёры", "Partners"), True),
    ("purposes", ("Цели", "Purposes"), True),
    ("registrars", ("Регистраторы", "Registrars"), True),
    ("systems", ("Системы сейфа", "Vault systems"), False),
)


def sections_of(volume: Volume) -> tuple[str, ...]:
    return tuple(s for s in ORDER if volume == "all" or not BY_KEY[s].extra)


def _where(section: str) -> str:
    if section == "accounts":
        return "accounts"
    if section in TOP_SECTIONS:
        return "top"
    return next(parent for parent, inside in SECTIONS.items() if section in inside)


def _how(columns: list[Column], language: str) -> str:
    parts: list[str] = []
    for column in columns:
        if column.choices:
            part = ", ".join(f"`{c.value}`" for c in column.choices)
        else:
            part = _w(language, *_HOW[column.type])
            if column.max_length and column.type in (ValueType.TEXT, ValueType.SECRET):
                part += _w(
                    language,
                    f" до {column.max_length} знаков",
                    f" up to {column.max_length} characters",
                )
        if part not in parts:
            parts.append(part)
    return ", ".join(parts)


def _hidden(column: Column, applicant_data: bool) -> bool:
    return column.module == APPLICANT_DATA and not applicant_data


def section_guide(
    sheet: Sheet, volume: Volume, language: str, *, applicant_data: bool
) -> SectionGuide:
    columns = {c.name: c for c in sheet.fields}
    lines: list[FieldLine] = []
    for line in LINES[sheet.key]:
        cols = [columns[name] for name in line.fields]
        extra = all(c.extra for c in cols)
        if (extra and volume == "main") or all(_hidden(c, applicant_data) for c in cols):
            continue
        how = _w(language, line.how_ru, line.how_en) if line.how_ru else _how(cols, language)
        lines.append(
            FieldLine(
                fields=line.fields,
                required=tuple(c.name for c in cols if c.required),
                extra=extra,
                what=_w(language, line.ru, line.en),
                how=how,
            )
        )
    return SectionGuide(
        name=sheet.key,
        title=_w(language, sheet.ru, sheet.en),
        what=_w(language, *_SECTIONS[sheet.key]),
        where=_w(language, *_WHERE[_where(sheet.key)]),
        extra=sheet.extra,
        lines=tuple(lines),
    )


def guide(volume: Volume, language: str, *, applicant_data: bool) -> list[SectionGuide]:
    """The sections of the volume with their fields' lines; the visa form's fields only with
    `applicant_data`."""
    return [
        section_guide(BY_KEY[s], volume, language, applicant_data=applicant_data)
        for s in sections_of(volume)
    ]


def rules(language: str) -> list[str]:
    return [_w(language, *rule) for rule in RULES]


def values(language: str) -> list[tuple[str, str, str]]:
    return [
        (
            _w(language, *kind),
            _w(language, *how),
            example if language == "ru" else _VALUE_EXAMPLES_EN.get(example, example),
        )
        for kind, how, example in VALUES
    ]


def lists_of(lists: GuideLists, volume: Volume) -> list[tuple[str, list[str]]]:
    """The plain lists of the volume, by name."""
    return [
        (name, getattr(lists, name)) for name, _, main in LIST_TITLES if main or volume == "all"
    ]


async def guide_lists(session: AsyncSession, language: str, currency: str) -> GuideLists:
    """The workspace's directions with their cities, and its lists, by name. The session is the
    workspace's: it sees its own rules and lists only."""
    destination = Country.__table__.alias("destination")
    submission = Country.__table__.alias("submission")
    name = "name_ru" if language == "ru" else "name_en"
    city = (
        VisaCenter.city_ru
        if language == "ru"
        else func.coalesce(VisaCenter.city_en, VisaCenter.city_ru)
    )
    rows = await session.execute(
        select(
            CountryRule.id,
            destination.c[name],
            destination.c.code,
            submission.c[name],
        )
        .join(destination, destination.c.id == CountryRule.destination_id)
        .join(submission, submission.c.id == CountryRule.submission_id)
        .where(CountryRule.is_active)
        .order_by(destination.c[name], submission.c[name])
    )
    directions = {rule: Direction(country, code, where) for rule, country, code, where in rows}
    for rule, center in await session.execute(
        select(VisaCenter.rule_id, city).where(VisaCenter.is_active).order_by(city)
    ):
        if rule in directions and center not in directions[rule].cities:
            directions[rule].cities.append(center)

    async def names(model: Any) -> list[str]:
        query = select(model.name).where(model.is_active).order_by(model.name)
        return list(await session.scalars(query))

    return GuideLists(
        directions=list(directions.values()),
        channels=await names(LeadChannel),
        partners=await names(Partner),
        purposes=await names(VisaPurpose),
        registrars=await names(Registrar),
        systems=await names(VaultSystem),
        currency=currency,
    )


# --- The text the prompt carries -------------------------------------------------------------


def render(volume: Volume, language: str, lists: GuideLists | None, *, applicant_data: bool) -> str:
    """The description as plain text, for the prompt: rules, sections, values, fields and,
    when given, the workspace's lists."""
    out = [
        _w(
            language,
            f"ФОРМАТ VISACRM, ВЕРСИЯ {JSON_VERSION}",
            f"VISACRM FORMAT, VERSION {JSON_VERSION}",
        )
    ]
    out += [f"- {rule}" for rule in rules(language)]
    sections = guide(volume, language, applicant_data=applicant_data)
    out += ["", _w(language, "Разделы:", "Sections:")]
    out += [f"- `{s.name}` — {s.what}; {s.where}" for s in sections]
    out += ["", _w(language, "Как писать значения:", "How to write values:")]
    out += [
        f"- {kind}: {how}. {_w(language, 'Пример', 'Example')}: {ex}"
        for kind, how, ex in values(language)
    ]
    for section in sections:
        mark = _w(language, " (дополнительно)", " (extra)") if section.extra else ""
        out += ["", f"{section.title} — `{section.name}`{mark}"]
        for line in section.lines:
            names = ", ".join(
                f"`{name}`" + ("*" if name in line.required else "") for name in line.fields
            )
            extra = _w(language, " (дополнительно)", " (extra)") if line.extra else ""
            out.append(
                f"- {names} — {line.what}{extra}. "
                f"{_w(language, 'Как писать', 'How to write')}: {line.how}"
            )
    if lists is not None:
        out += ["", render_lists(lists, volume, language)]
    return "\n".join(out)


# Line breaks and control characters in a list's value, folded into one space: a name she typed
# stays one value of the prompt and cannot start a line of its own.
_BREAKS = re.compile(r"[\s\x00-\x1f\x7f]+")


def _one_line(value: str) -> str:
    return _BREAKS.sub(" ", value).strip()


def render_lists(lists: GuideLists, volume: Volume, language: str) -> str:
    none = _w(language, "пока нет", "none yet")
    out = [_w(language, "ВАШИ СПИСКИ", "YOUR LISTS")]
    out.append(f"{_w(language, 'Валюта учёта', 'Accounting currency')}: {lists.currency}")
    out.append(
        _w(
            language,
            "Направления (страна визы, страна подачи: города подачи):",
            "Directions (visa country, country of application: cities of application):",
        )
    )
    if not lists.directions:
        out.append(f"- {none}")
    for d in lists.directions:
        cities = ", ".join(_one_line(c) for c in d.cities) or none
        out.append(f"- {_one_line(d.country)} ({d.code}), {_one_line(d.submission)}: {cities}")
    titles = {name: title for name, title, _ in LIST_TITLES}
    for name, values_ in lists_of(lists, volume):
        shown = ", ".join(_one_line(v) for v in values_) or none
        out.append(f"{_w(language, *titles[name])}: {shown}")
    return "\n".join(out)


# --- The example ---------------------------------------------------------------------------

# Invented clients: every name, phone and login is made up. The whole example is «всё»;
# «только основное» drops the extra sections and fields.
_EXAMPLE_RU: dict[str, Any] = {
    "format": JSON_FORMAT,
    "version": JSON_VERSION,
    "clients": [
        {"last_name": "Пример", "first_name": "Пётр", "phone": "+375290000001"},
        {
            "last_name": "Образцова",
            "first_name": "Анна",
            "phone": "+375290000002",
            "telegram": "@demo_anna",
            "birth_date": "1990-05-17",
            "channel": "Instagram",
            "home_country": "Беларусь",
            "home_city": "Minsk",
            "home_postcode": "220004",
            "home_street": "Prospekt Pobeditelei",
            "home_house": "10",
            "home_flat": "25",
            "occupation": "Manager",
            "employer": "Primer Trade LLC",
            "employer_address": "Primernaya 1, 220000 Minsk, Belarus",
            "employer_phone": "+375170000000",
            "notes": [{"date": "2026-01-15", "text": "Просит писать после 18:00"}],
            "consultations": [
                {
                    "code": "anna-2026",
                    "date": "2026-01-15",
                    "applicants": 2,
                    "destinations": ["Польша", "LV"],
                    "decision": "yes",
                    "fee_amount": "30.00",
                    "fee_paid": True,
                    "fee_paid_on": "2026-01-15",
                }
            ],
            "accounts": [
                {
                    "system": "Почта",
                    "login": "demo.anna@example.com",
                    "password": "Demo-pass-1",
                    "email_owner": "client",
                }
            ],
            "cases": [
                {
                    "destination": "Польша",
                    "purpose": "Туризм",
                    "family": "obraztsovy",
                    "consultation": "anna-2026",
                    "registrar": "Агентство Очередь",
                    "application_email": "demo.anna@example.com",
                    "application_email_owner": "client",
                    "submission_on": "2026-03-10",
                    "outcome": "visa",
                    "visa_entries": "multiple",
                    "decided_on": "2026-03-20",
                    "visa_valid_from": "2026-04-01",
                    "visa_valid_to": "2027-03-31",
                    "stay_days": 90,
                    "arrival_on": "2026-04-10",
                    "departure_on": "2026-04-14",
                    "price": "400.00",
                    "registrar_fee": "50.00",
                    "registrar_fee_currency": "BYN",
                    "registrar_fee_on": "2026-01-25",
                    "registrar_fee_settled": True,
                    "payments": [
                        {"date": "2026-01-20", "amount": "200.00"},
                        {
                            "date": "2026-03-10",
                            "amount": "60.00",
                            "currency": "EUR",
                            "rate": "3.5000",
                        },
                    ],
                    "expenses": [
                        {"date": "2026-03-01", "description": "Страховка", "amount": "25.00"}
                    ],
                    "queue": [{"queued_on": "2026-01-25", "letter_on": "2026-02-20"}],
                    "bookings": [
                        {
                            "place": "Отель «Пример», Варшава",
                            "status": "active",
                            "starts_on": "2026-04-10",
                            "ends_on": "2026-04-14",
                            "free_cancel_until": "2026-04-05",
                            "reference": "DEMO-1001",
                            "account": "demo.booking@example.com",
                        }
                    ],
                }
            ],
        },
        {
            "last_name": "Образцов",
            "first_name": "Иван",
            "cases": [
                {
                    "destination": "Польша",
                    "purpose": "Туризм",
                    "family": "obraztsovy",
                    "consultation": "anna-2026",
                    "submission_on": "2026-03-10",
                    "outcome": "visa",
                    "visa_entries": "single",
                    "decided_on": "2026-03-20",
                    "price": "400.00",
                    "payments": [{"date": "2026-01-20", "amount": "400.00"}],
                },
                {
                    "destination": "Франция",
                    "purpose": "Туризм",
                    "source": "Франция 2026",
                    # No `deadline_on`: the CRM counts it from the workspace's France
                    # direction, as the prompt tells the AI (backlog 1.25); `example` writes
                    # it only for a workspace without one.
                    "attempts": [
                        {"sent_on": "2026-05-01", "outcome": "expired"},
                        {"sent_on": "2026-07-01"},
                    ],
                    "accounts": [
                        {
                            "system": "TLScontact",
                            "login": "demo.ivan.tls@example.com",
                            "password": "Demo-pass-2",
                        }
                    ],
                },
            ],
        },
    ],
    "accounts": [
        {
            "system": "Booking.com",
            "login": "demo.booking@example.com",
            "password": "Demo-pass-3",
            "note": "Моя учётная запись для броней",
        }
    ],
}
_EN_TEXT = {
    "Пример": "Sample",
    "Пётр": "Peter",
    "Образцова": "Example",
    "Анна": "Anna",
    "Образцов": "Example",
    "Иван": "Ivan",
    "Просит писать после 18:00": "Prefers messages after 6 pm",
    "Польша": "Poland",
    "Беларусь": "Belarus",
    "Франция": "France",
    "Туризм": "Tourism",
    "Агентство Очередь": "Queue Agency",
    "Страховка": "Insurance",
    "Отель «Пример», Варшава": "Hotel Sample, Warsaw",
    "Франция 2026": "France 2026",
    "Моя учётная запись для броней": "My account for bookings",
}


def _english(value: Any) -> Any:
    if isinstance(value, dict):
        return {k: _english(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_english(v) for v in value]
    if isinstance(value, str):
        return _EN_TEXT.get(value, value)
    return value


def _trim(record: dict[str, Any], section: str, main: bool, applicant_data: bool) -> dict:
    """The record without the fields and sections the guide leaves out: the extra ones for
    «только основное», the visa form's without `applicant_data`."""
    sheet = BY_KEY[section]
    left_out = {c.name for c in sheet.fields if (main and c.extra) or _hidden(c, applicant_data)}
    out: dict[str, Any] = {}
    for name, value in record.items():
        if name in left_out:
            continue
        if name in SECTIONS.get(section, ()) or name in TOP_SECTIONS:
            if main and BY_KEY[name].extra:
                continue
            value = [_trim(child, name, main, applicant_data) for child in value]
        out[name] = value
    return out


# France's window from the day an application is sent (backlog 1.25).
FRANCE_WINDOW_DAYS = 60


async def counts_france_window(session: AsyncSession) -> bool:
    """Whether the workspace has a France direction from the example's country of submission
    with a window, so the import can count an attempt's last day itself."""
    destination, submission = aliased(Country), aliased(Country)
    rule = await session.scalar(
        select(CountryRule.id)
        .join(destination, CountryRule.destination_id == destination.id)
        .join(submission, CountryRule.submission_id == submission.id)
        .where(
            destination.code == "FR",
            submission.code == DEFAULT_SUBMISSION,
            CountryRule.window_days.is_not(None),
        )
        .limit(1)
    )
    return rule is not None


def _with_deadlines(data: dict[str, Any]) -> None:
    """The France attempts with their last day written out: a workspace that keeps only its
    own directions has no France window, and its import would skip them (check of
    15.12.2026)."""
    for client in data["clients"]:
        for case in client.get("cases", []):
            for attempt in case.get("attempts", []):
                sent = date.fromisoformat(attempt["sent_on"])
                attempt["deadline_on"] = deadline(sent, FRANCE_WINDOW_DAYS).isoformat()


def example(
    volume: Volume, language: str, *, applicant_data: bool, france_window: bool = True
) -> dict[str, Any]:
    """A file of the format with invented clients, for the volume, in the language; the visa
    form's fields only with `applicant_data`; the France attempts' last day only without the
    workspace's `france_window`."""
    data = copy.deepcopy(_EXAMPLE_RU)
    if not france_window:
        _with_deadlines(data)
    if language != "ru":
        data = _english(data)
    main = volume == "main"
    head = {k: v for k, v in data.items() if k not in TOP_SECTIONS}
    clients = [_trim(c, "clients", main, applicant_data) for c in data["clients"]]
    if main:
        return {**head, "clients": clients}
    own = [_trim(a, "accounts", main, applicant_data) for a in data["accounts"]]
    return {**head, "clients": clients, "accounts": own}
