from typing import Dict, Optional
from fastapi import APIRouter, Depends, Header, HTTPException, status
from pydantic import BaseModel, Field

from app.services.punch_service import decode_employee_punch_token

router = APIRouter(prefix="/api/punch", tags=["Mobile Punch (Disabled)"])


def get_current_employee_punch_user(authorization: Optional[str] = Header(default=None)) -> Dict[str, str]:
    if not authorization or not authorization.lower().startswith("bearer "):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Missing employee punch token.")
    token = authorization.split(" ", 1)[1].strip()
    return decode_employee_punch_token(token)


class OtpRequestPayload(BaseModel):
    phone: str = Field(..., min_length=10, max_length=24)


class OtpVerifyPayload(BaseModel):
    phone: str = Field(..., min_length=10, max_length=24)
    otp: str = Field(..., min_length=4, max_length=10)


class MobilePunchPayload(BaseModel):
    punch_type: str = Field(..., description="IN | OUT")
    lat: Optional[float] = Field(default=None, ge=-90, le=90)
    lng: Optional[float] = Field(default=None, ge=-180, le=180)
    accuracy_m: Optional[float] = Field(default=None, ge=0)
    altitude_m: Optional[float] = None
    location_consent: bool = False
    source: str = Field(default="mobile_web")


@router.post("/auth/request-otp")
def punch_request_otp(payload: OtpRequestPayload):
    raise HTTPException(
        status_code=status.HTTP_410_GONE,
        detail="Mobile web OTP punch is disabled. Please send IN or OUT on WhatsApp.",
    )


@router.post("/auth/verify-otp")
def punch_verify_otp(payload: OtpVerifyPayload):
    raise HTTPException(
        status_code=status.HTTP_410_GONE,
        detail="Mobile web OTP punch is disabled. Please send IN or OUT on WhatsApp.",
    )


@router.get("/me")
def punch_me(emp_ctx: Dict[str, str] = Depends(get_current_employee_punch_user)):
    raise HTTPException(
        status_code=status.HTTP_410_GONE,
        detail="Mobile web punch is disabled. Please send IN or OUT on WhatsApp.",
    )


@router.post("")
def record_mobile_punch(
    payload: MobilePunchPayload,
    emp_ctx: Dict[str, str] = Depends(get_current_employee_punch_user),
):
    raise HTTPException(
        status_code=status.HTTP_410_GONE,
        detail="Mobile web punch is disabled. Please send IN or OUT on WhatsApp.",
    )
