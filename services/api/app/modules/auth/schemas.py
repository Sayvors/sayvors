from pydantic import BaseModel, EmailStr, Field, field_validator

# bcrypt reads at most 72 bytes: longer passwords would silently share a
# prefix, so they are refused where one is chosen (never at login, where the
# historical truncation must keep working).
BCRYPT_MAX_BYTES = 72


def _check_password_bytes(value: str) -> str:
    if len(value.encode()) > BCRYPT_MAX_BYTES:
        raise ValueError(f"Password must be at most {BCRYPT_MAX_BYTES} bytes")
    return value


class SignupRequest(BaseModel):
    first_name: str = Field(..., min_length=2, max_length=100)
    last_name: str = Field(..., min_length=2, max_length=100)
    email: EmailStr
    password: str = Field(..., min_length=8)
    business_type: str | None = None
    referral: str | None = None
    newsletter: bool = True
    language: str | None = Field(default=None, max_length=10)

    _password_bytes = field_validator("password")(_check_password_bytes)


class LoginRequest(BaseModel):
    email: EmailStr
    password: str


class GoogleVerifyRequest(BaseModel):
    id_token: str = Field(..., min_length=10, max_length=20000)


class FacebookVerifyRequest(BaseModel):
    access_token: str = Field(..., min_length=10, max_length=8000)


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    user: "UserResponse | None" = None


class UserResponse(BaseModel):
    id: str
    first_name: str
    last_name: str
    email: str
    email_verified: bool


class RefreshRequest(BaseModel):
    refresh_token: str


class ForgotPasswordRequest(BaseModel):
    email: EmailStr


class ResetPasswordRequest(BaseModel):
    token: str
    password: str = Field(..., min_length=8)

    _password_bytes = field_validator("password")(_check_password_bytes)


class VerifyEmailRequest(BaseModel):
    token: str


class VerifyOtpRequest(BaseModel):
    email: EmailStr
    code: str = Field(..., min_length=4, max_length=10)


class ChangePasswordRequest(BaseModel):
    current_password: str
    new_password: str = Field(..., min_length=8)

    _password_bytes = field_validator("new_password")(_check_password_bytes)


class LogoutRequest(BaseModel):
    refresh_token: str | None = None
    all_devices: bool = False


TokenResponse.model_rebuild()
