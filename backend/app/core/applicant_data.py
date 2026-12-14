"""The applicant's data the Schengen form asks and the CRM had no place for (backlog 2.4.2,
decisions.md → «Данные для анкет» and «Адрес, работа и даты поездки: ответы плана ночи»):
the home address (field 19) and the occupation with the employer or school (fields 21–22).
They are the person's: kept on the client's card (`contacts.applicant_data`) and shown on
the pages «Для анкеты» of all their cases. The trip's dates (field 27) are the case's own
columns and need nothing here.

Written only from a case's page, behind the APPLICANT_DATA flag (app/api/applicant_data.py),
and gone with the client's last case (app/core/case_deletion.py): a client without a case
has none. Typed in Latin letters as in the form; the CRM does not transliterate. The
values never go to a log, the audit log or an error report: the log names the fields."""

from pydantic import BaseModel

# The parts in the form's order, as the page lists them and the audit log names them.
ADDRESS_FIELDS = ("country", "city", "postcode", "street", "house", "flat")
WORK_FIELDS = ("occupation", "employer", "employer_address", "employer_phone")
# The two groups «Удалить адрес и работу» removes, by their key in the stored object.
GROUPS = ("address", "work")


class Address(BaseModel):
    """The home address. The country is an ISO code of the countries reference; the city is
    always there, the rest only where the address has it (a village has no street)."""

    country: str
    city: str
    postcode: str | None = None
    street: str | None = None
    house: str | None = None
    flat: str | None = None


class Work(BaseModel):
    """What the applicant does and where: the employer, or the school for a student, with
    its address in one line and its phone as written (up to 40 signs)."""

    occupation: str
    employer: str | None = None
    employer_address: str | None = None
    employer_phone: str | None = None


class ApplicantData(BaseModel):
    """What `contacts.applicant_data` holds: either group may be missing."""

    address: Address | None = None
    work: Work | None = None

    @classmethod
    def of(cls, stored: dict | None) -> "ApplicantData":
        return cls.model_validate(stored or {})

    def stored(self) -> dict:
        """For the column: absent groups and parts are left out, not kept as null."""
        return self.model_dump(exclude_none=True)

    @property
    def empty(self) -> bool:
        return self.address is None and self.work is None


def whole_address(address: Address, country_en: str | None) -> str:
    """The address in one line as the form takes it: «street house-flat, postcode city,
    country», the country in English (decisions.md → «Страница «Для анкеты» по макету»).
    A missing part is left out with its separator."""
    home = "-".join(part for part in (address.house, address.flat) if part)
    street = " ".join(part for part in (address.street, home) if part)
    town = " ".join(part for part in (address.postcode, address.city) if part)
    return ", ".join(part for part in (street, town, country_en or address.country) if part)


def changed_fields(
    before: BaseModel | None, after: BaseModel | None, fields: tuple[str, ...]
) -> list[str]:
    """The names of the parts that differ, for the audit log: names, never values."""
    return [
        field for field in fields if getattr(before, field, None) != getattr(after, field, None)
    ]
