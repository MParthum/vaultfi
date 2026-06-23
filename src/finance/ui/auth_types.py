from __future__ import annotations

from dataclasses import dataclass


@dataclass
class AuthResult:
    session_key: bytes
    demo_mode: bool = False