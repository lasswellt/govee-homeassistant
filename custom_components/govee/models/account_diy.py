"""DIY scenes from the Govee account (``appsku/v1/diys/groups-diys``, #314, #298).

The Developer API's DIY list can miss scenes made in the Govee app; the app's
own list has them, each with the effect data the app sends to start it.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class AccountDiy:
    """One DIY scene from the account list.

    Attributes:
        code: The DIY's code (the app's id for it).
        name: Its name in the app.
        effect: The app's effect data (``diyOpCodeBase64``), base64, or None.
        effect_type: The app's ``effectType``, or None.
    """

    code: int
    name: str
    effect: str | None = None
    effect_type: int | None = None
