"""422 keeps the limits (`ctx`) so screens can say «не меньше 0», and never echoes the rejected input (password, 21.10)."""
from decimal import Decimal

from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import BaseModel, Field

from app.main import _validation_item, validation_error_without_input
from fastapi.exceptions import RequestValidationError


class Body(BaseModel):
    good_quantity: int = Field(ge=0)
    coefficient: float = Field(gt=0)
    character: str = Field(max_length=5)
    password: str = ""
    amount: Decimal = Field(default=Decimal("1"), gt=Decimal("0"))


def _client() -> TestClient:
    app = FastAPI()
    app.add_exception_handler(RequestValidationError, validation_error_without_input)

    @app.post("/x")
    def post(body: Body) -> dict:
        return {}

    return TestClient(app)


def test_422_carries_limits_and_no_input():
    response = _client().post("/x", json={"good_quantity": -1, "coefficient": 0, "character": "abcdefg", "password": "secret"})
    assert response.status_code == 422
    by_field = {item["loc"][-1]: item for item in response.json()["detail"]}
    assert by_field["good_quantity"]["ctx"] == {"ge": 0}
    assert by_field["coefficient"]["ctx"] == {"gt": 0}
    assert by_field["character"]["ctx"] == {"max_length": 5}
    assert all("input" not in item for item in response.json()["detail"])
    assert "secret" not in response.text


def test_ctx_values_are_plain():
    response = _client().post("/x", json={"good_quantity": "x", "coefficient": 1, "character": "a"})
    for item in response.json()["detail"]:
        for value in item.get("ctx", {}).values():
            assert isinstance(value, (int, float, str))


def test_decimal_limit_becomes_string():
    response = _client().post("/x", json={"good_quantity": 1, "coefficient": 1, "character": "a", "amount": "-1"})
    item = response.json()["detail"][0]
    assert item["ctx"] == {"gt": "0"}


def test_non_finite_float_limit_becomes_string():
    item = _validation_item({"type": "x", "loc": ["body"], "msg": "m", "ctx": {"le": float("inf"), "gt": float("nan"), "ge": 2.5}})
    assert item["ctx"] == {"le": "inf", "gt": "nan", "ge": 2.5}
