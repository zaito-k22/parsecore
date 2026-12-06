from datetime import UTC, date, datetime
from decimal import Decimal

import pytest
from pydantic import ValidationError

from app.models.invoice import Invoice
from app.schemas.invoice import InvoiceListResponse, InvoiceResponse, InvoiceUpdate
from app.services.normalization.service import parse_amount


def _invoice() -> Invoice:
    return Invoice(
        id=7,
        invoice_number="F-001",
        supplier_name="Proveedor Sintético",
        tax_id="B30142516",
        issue_date=date(2024, 3, 15),
        issue_date_raw="15/03/2024",
        subtotal=Decimal("100.10"),
        tax=Decimal("19.02"),
        total=Decimal("119.12"),
        original_filename="synthetic.pdf",
        drive_file_id=None,
        drive_folder=None,
        raw_json="{}",
        status="done",
        created_at=datetime(2024, 3, 15, 10, 0, tzinfo=UTC),
        updated_at=datetime(2024, 3, 15, 10, 0, tzinfo=UTC),
    )


def test_legacy_invoice_response_structure():
    response = InvoiceResponse.model_validate(_invoice()).model_dump(mode="json")

    assert set(response) == {
        "id",
        "invoice_number",
        "supplier_name",
        "supplier_nit",
        "issue_date",
        "subtotal",
        "tax",
        "total",
        "original_filename",
        "drive_file_id",
        "drive_folder",
        "status",
        "created_at",
    }
    assert response["supplier_nit"] == "B30142516"
    assert response["issue_date"] == "2024-03-15"
    assert response["subtotal"] == 100.1
    assert response["total"] == 119.12


@pytest.mark.parametrize(
    "input_val, expected",
    [
        ("1.451 EUR", Decimal("1451.00")),  # Prompt nuevo fuerza número puro
        ("1.451,50 EUR", Decimal("1451.50")),
        ("$1,451.50 USD", Decimal("1451.50")),
        ("$5,000 MXN", Decimal("5000.00")),
        (1451.50, Decimal("1451.50")),
        (None, None),
        ("", None),
        ("0", Decimal("0")),
        ("-500", Decimal("-500")),
        ("(500)", Decimal("-500")),
        ("1.234,56", Decimal("1234.56")),
        ("1,234.56", Decimal("1234.56")),
        ("123.456", Decimal("123456")),  # regla: fracción 3 dígitos = miles
        ("123,456", Decimal("123456")),  # misma regla con coma
    ],
)
def test_parse_amount_real_cases(input_val, expected):
    """Pruebas reales de parse_amount() desde la producción."""
    result = parse_amount(input_val)
    assert result == expected, (
        f"parse_amount({input_val!r}) esperaba {expected}, got {result}"
    )


def test_currency_format_examples_real():
    """Verificar formato de importes usando parse_amount() real (sin tautologías)."""
    # Estos son los ejemplos que el prompt nueva fuerza a que Gemma devuelva números
    # parse_amount recibirá números puros ya formateados por el prompt
    assert parse_amount(1451.50) == Decimal("1451.50")
    assert parse_amount(5000.00) == Decimal("5000.00")
    assert parse_amount(100.10) == Decimal("100.1")

    # Con strings que el prompt viejo podría generar (compatibilidad hacia atrás)
    assert parse_amount("1451.50") == Decimal("1451.50")
    assert parse_amount("1451,50") == Decimal("1451.50")
    assert parse_amount("$1,451.50") == Decimal("1451.50")
    assert parse_amount("$5,000") == Decimal("5000")


def test_legacy_list_response_structure():
    response = InvoiceListResponse(
        invoices=[InvoiceResponse.model_validate(_invoice())]
    ).model_dump(mode="json")

    assert set(response) == {"invoices"}
    assert len(response["invoices"]) == 1

def test_legacy_issue_date_raw_is_used_when_date_is_unknown():
    invoice = _invoice()
    invoice.issue_date = None

    response = InvoiceResponse.model_validate(invoice)

    assert response.issue_date == "15/03/2024"


def test_processed_status_is_mapped_to_done():
    body = InvoiceUpdate(status="processed")

    assert body.status == "done"


def test_invalid_status_is_rejected():
    with pytest.raises(ValidationError):
        InvoiceUpdate(status="cualquier-cosa")


def test_normalize_amount_with_float_int_null():
    """Test _normalize_amount function behavior."""
    from app.services.invoice.service import _normalize_amount

    assert _normalize_amount(1500.00) == 1500.0
    assert _normalize_amount(100) == 100.0
    assert _normalize_amount(None) is None
    assert _normalize_amount("invalid") is None


def test_normalize_number_preserves_decimals():
    """Test that _normalize_number preserves decimal values."""
    from app.services.invoice.service import _normalize_number

    assert _normalize_number(1.5) == 1.5
    assert _normalize_number(2.75) == 2.75
    assert _normalize_number(Decimal("3.25")) == 3.25
    assert _normalize_number(None) is None


def test_normalize_number_with_rate():
    """Test normal rates and tax values."""
    from app.services.invoice.service import _normalize_number

    assert _normalize_number(19.0) == 19.0
    assert _normalize_number(19) == 19.0
    assert _normalize_number(19.5) == 19.5
    assert _normalize_number(None) is None


def test_build_invoice_response_preserves_fields():
    """Test that _build_invoice_response preserves original fields."""
    from app.services.invoice.service import _build_invoice_response

    document = {
        "supplier": {"name": "Proveedor", "tax_id": "123"},
        "customer": {"name": "Cliente", "tax_id": "456"},
        "invoice": {
            "number": "FAC-001",
            "currency": "USD",
            "payment_method": "transfer",
            "purchase_order": "PO-123",
        },
        "amounts": {
            "subtotal": "1000.00",
            "discount": "100.00",
            "tax_total": "190.00",
            "total": "1090.00",
        },
        "taxes": [
            {"name": "IVA", "rate": 19, "amount": "190.00"},
        ],
        "items": [
            {
                "description": " producto 1",
                "quantity": 5,
                "unit_price": "200.00",
                "subtotal": "1000.00",
                "tax": "19.00",
            },
        ],
        "additional_fields": {"center_of_cost": "1"},
        "warnings": ["test warning"],
    }

    invoice = _invoice()
    response = _build_invoice_response(document, invoice)

    assert response["supplier"]["name"] == "Proveedor"
    assert response["customer"]["name"] == "Cliente"
    assert response["invoice"]["number"] == "FAC-001"
    assert response["invoice"]["currency"] == "USD"
    assert response["invoice"]["payment_method"] == "transfer"
    assert response["invoice"]["purchase_order"] == "PO-123"
    assert response["amounts"]["subtotal"] == 1000.0
    assert response["amounts"]["discount"] == 100.0
    assert response["amounts"]["tax_total"] == 190.0
    assert response["amounts"]["total"] == 1090.0
    assert response["taxes"][0]["name"] == "IVA"
    assert response["taxes"][0]["rate"] == 19.0
    assert response["taxes"][0]["amount"] == 190.0
    assert response["items"][0]["description"] == " producto 1"
    assert response["items"][0]["quantity"] == 5.0
    assert response["items"][0]["unit_price"] == 200.0
    assert response["items"][0]["subtotal"] == 1000.0
    assert response["additional_fields"]["center_of_cost"] == "1"
    assert response["warnings"] == ["test warning"]


def test_build_invoice_response_preserves_taxes_fields():
    """Test that additional fields in taxes are preserved."""
    from app.services.invoice.service import _build_invoice_response

    document = {
        "amounts": {"subtotal": 100.0},
        "taxes": [
            {"name": "IVA", "rate": 19, "amount": 19.0, "base": 100.0},
        ],
    }

    invoice = _invoice()
    response = _build_invoice_response(document, invoice)

    assert response["taxes"][0]["base"] == 100.0


def test_build_invoice_response_preserves_items_fields():
    """Test that additional fields in items are preserved."""
    from app.services.invoice.service import _build_invoice_response

    document = {
        "amounts": {"subtotal": 150.0},
        "items": [
            {
                "description": "producto",
                "quantity": 3,
                "unit_price": 50.0,
                "subtotal": 150.0,
                "tax": 15.0,
                "sku": "SKU-123",
                "category": "electronics",
            },
        ],
    }

    invoice = _invoice()
    response = _build_invoice_response(document, invoice)

    assert response["items"][0]["sku"] == "SKU-123"
    assert response["items"][0]["category"] == "electronics"


def test_build_invoice_response_preserves_additional_amounts():
    """Test that additional fields in amounts are preserved."""
    from app.services.invoice.service import _build_invoice_response

    document = {
        "amounts": {
            "subtotal": "1000.00",
            "total": "1190.00",
            "shipping": "50.00",
            "other_charges": "25.00",
        }
    }

    invoice = _invoice()
    response = _build_invoice_response(document, invoice)

    assert response["amounts"]["subtotal"] == 1000.0
    assert response["amounts"]["total"] == 1190.0
    assert response["amounts"]["shipping"] == "50.00"
    assert response["amounts"]["other_charges"] == "25.00"
    assert len(response["amounts"]) == 4


def test_merge_amounts_preserves_additional_fields():
    """Test that _merge_amounts preserves non-monetary amount fields."""
    from app.services.invoice.service import _merge_amounts

    result = _merge_amounts({
        "subtotal": "1000.00",
        "total": "1190.00",
        "shipping": "50.00",
        "other_charges": "25.00",
    })
    assert result == {
        "subtotal": 1000.0,
        "total": 1190.0,
        "shipping": "50.00",
        "other_charges": "25.00",
    }
