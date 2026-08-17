import uuid

from pydantic import BaseModel, EmailStr


class LoginRequest(BaseModel):
    email: EmailStr
    password: str


class LoginResponse(BaseModel):
    session_token: str
    must_reset_password: bool


class ResetPasswordRequest(BaseModel):
    new_password: str


class UserResponse(BaseModel):
    id: uuid.UUID
    email: str
    name: str | None
    must_reset_password: bool
    is_platform_admin: bool
