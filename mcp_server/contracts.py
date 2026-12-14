"""Wire contracts for validated evidence. No provider blobs in v3."""

import json
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, PositiveFloat, model_validator

Chain = Literal["ethereum", "bsc", "base", "solana"]
Version = Literal["v1", "v2", "v3"]
Address = Annotated[str, Field(min_length=1, max_length=128)]
Fraction = Annotated[float, Field(ge=0, le=1)]


def encode(value: object) -> bytes:
    return json.dumps(value, separators=(",", ":"), ensure_ascii=False, allow_nan=False).encode()


class Evidence(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", allow_inf_nan=False)


class Pool(Evidence):
    pool_address: Address
    liquidity_usd: PositiveFloat


class Security(Evidence):
    is_honeypot: bool | None = None
    cannot_sell_all: bool | None = None
    is_blacklisted: bool | None = None
    sell_tax: Fraction | None = None
    buy_tax: Fraction | None = None
    is_mintable: bool | None = None
    freezable: bool | None = None
    non_transferable: bool | None = None

    @model_validator(mode="after")
    def require_signal(self):
        if self.is_honeypot is None and self.non_transferable is None:
            raise ValueError("Missing security assessment")
        return self


class TVL(Evidence):
    protocol: Address
    tvl_usd: PositiveFloat


class Slippage(Pool):
    provider: Literal["geckoterminal", "dexscreener"]
    trade_usd: PositiveFloat
    price_impact: Fraction


SCHEMAS = {
    "get_pool_liquidity": Pool,
    "check_token_security": Security,
    "get_protocol_tvl": TVL,
    "simulate_slippage_risk": Slippage,
}
