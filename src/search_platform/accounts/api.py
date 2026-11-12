"""Self-service account, agreement and prepaid-wallet HTTP endpoints."""

import logging
import smtplib
import ssl
from email.message import EmailMessage
from typing import Annotated, Any
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, Query, Request, Response
from sqlalchemy import Connection, text

from search_platform.accounts.contracts import (
    AcceptAgreement,
    ChangePassword,
    CreatePayment,
    EmailInput,
    Login,
    QuoteInput,
    RefreshInput,
    RefundPayment,
    ResetPassword,
    Signup,
    TokenInput,
)
from search_platform.accounts.pricing import (
    AGREEMENT_DIGEST,
    AGREEMENT_TEXT,
    AGREEMENT_VERSION,
    tariff,
)
from search_platform.accounts.security import (
    new_token,
    password_hash,
    password_matches,
    token_hash,
)
from search_platform.canonical_acceptance.api import authenticate, errors
from search_platform.contracts.errors import AcceptanceError
from search_platform.infrastructure.local_provision import issue_token
from search_platform.tenancy.authentication import Claims, authenticated_transaction

router = APIRouter(tags=["Accounts and prepaid billing"], responses=errors)
Authenticated = Annotated[Claims, Depends(authenticate)]
DUMMY_HASH = password_hash("not-a-customer-password")
logger = logging.getLogger(__name__)


def call(connection: Connection, expression: str, **parameters: Any) -> Any:
    return connection.execute(text("SELECT platform." + expression), parameters).scalar_one()


def auth_rate(request: Request, email: str = "") -> None:
    ip = request.client.host if request.client else "unknown"
    with request.app.state.engine.begin() as connection:
        allowed = call(connection, "customer_rate(:key,:lim)", key=token_hash("ip:" + ip), lim=200)
        if email:
            allowed = (
                call(
                    connection, "customer_rate(:key,:lim)", key=token_hash("email:" + email), lim=20
                )
                and allowed
            )
    if not allowed:
        raise AcceptanceError(429, "AUTH_RATE_LIMITED", "Too many attempts; retry in 15 minutes.")


def delivery_ready(request: Request) -> None:
    settings = request.app.state.settings
    if not settings.auth_mock_delivery_enabled and not settings.auth_smtp_host:
        raise AcceptanceError(
            503, "AUTH_DELIVERY_UNAVAILABLE", "Account email delivery is not configured."
        )


def challenge(request: Request, email: str, purpose: str) -> dict[str, Any]:
    delivery_ready(request)
    token = new_token()
    with request.app.state.engine.begin() as connection:
        issued = call(
            connection,
            "customer_challenge(:email,:purpose,:hash)",
            email=email,
            purpose=purpose,
            hash=token_hash(token),
        )
    result: dict[str, Any] = {
        "status": "accepted",
        "message": "If eligible, instructions have been sent.",
    }
    settings = request.app.state.settings
    if settings.auth_mock_delivery_enabled:
        result["delivery_mode"] = "mock"
        if issued:
            result["mock_token"] = token
    elif issued:
        message = EmailMessage()
        message["From"] = settings.auth_smtp_from
        message["To"] = email
        message["Subject"] = "Verify your account" if purpose == "verify" else "Reset your password"
        endpoint = "/v1/auth/email/verify" if purpose == "verify" else "/v1/auth/password/reset"
        message.set_content(
            f"Submit this one-time token to {endpoint}:\n{token}\n"
            "If you did not request this, ignore this message."
        )
        try:
            with smtplib.SMTP(settings.auth_smtp_host, settings.auth_smtp_port, timeout=10) as smtp:
                if settings.auth_smtp_starttls:
                    smtp.starttls(context=ssl.create_default_context())
                if settings.auth_smtp_username:
                    smtp.login(
                        settings.auth_smtp_username,
                        settings.auth_smtp_password.get_secret_value()
                        if settings.auth_smtp_password
                        else "",
                    )
                smtp.send_message(message)
        except (OSError, smtplib.SMTPException) as exc:
            raise AcceptanceError(
                503,
                "AUTH_DELIVERY_UNAVAILABLE",
                "Account email delivery failed; request a new token.",
            ) from exc
    return result


def public_account(account: dict[str, Any]) -> dict[str, Any]:
    return {
        key: account[key]
        for key in (
            "account_id",
            "tenant_id",
            "source_id",
            "email",
            "display_name",
            "verified_at",
            "created_at",
        )
    }


def tokens(request: Request, account: dict[str, Any], refresh: str) -> dict[str, Any]:
    return {
        "token_type": "bearer",
        "expires_in": 900,
        "access_token": issue_token(
            request.app.state.settings,
            account["tenant_id"],
            account["source_id"],
            account["principal_id"],
            account["credential_version"],
        ),
        "refresh_token": refresh,
        "account": public_account(account),
    }


def require_account(connection: Connection, claims: Claims) -> dict[str, Any]:
    row = (
        connection.execute(
            text("""SELECT tenant_id,account_id,source_id,principal_id,email,
      display_name,verified_at,created_at FROM platform.customer_account
      WHERE tenant_id=:tenant AND principal_id=:principal AND source_id=:source"""),
            {"tenant": claims.tenant_id, "principal": claims.sub, "source": claims.source_id},
        )
        .mappings()
        .one_or_none()
    )
    if row is None:
        raise AcceptanceError(
            403, "CUSTOMER_ACCOUNT_REQUIRED", "A customer owner account is required."
        )
    return dict(row)


def financial_result(value: dict[str, Any]) -> dict[str, Any]:
    if "error" in value:
        code = value["error"]
        statuses = {
            "RESOURCE_NOT_FOUND": 404,
            "AGREEMENT_REQUIRED": 403,
            "INSUFFICIENT_FUNDS": 402,
            "INVALID_REFUND": 400,
            "REQUEST_IN_PROGRESS": 409,
            "REQUEST_REFUNDED": 409,
            "IDEMPOTENCY_CONFLICT": 409,
        }
        raise AcceptanceError(
            statuses.get(code, 409),
            code,
            {
                "INSUFFICIENT_FUNDS": "Charge your prepaid wallet before searching or requesting this refund.",
                "AGREEMENT_REQUIRED": "Accept the current prepaid agreement first.",
                "IDEMPOTENCY_CONFLICT": "This idempotency key belongs to a different request.",
                "REQUEST_IN_PROGRESS": "This search is still running; retry the identical request later.",
                "REQUEST_REFUNDED": "This request was refunded; use a new idempotency key to try again.",
            }.get(code, "The requested financial operation cannot be completed."),
        )
    return value


def mock_payments(request: Request) -> None:
    if not request.app.state.settings.mock_payments_enabled:
        raise AcceptanceError(
            503, "MOCK_PAYMENTS_DISABLED", "Mock payments are disabled in this deployment."
        )


@router.post("/v1/auth/signup", status_code=201)
def signup(request: Request, body: Signup, response: Response) -> dict[str, Any]:
    response.headers["Cache-Control"] = "no-store"
    auth_rate(request, body.email)
    delivery_ready(request)
    with request.app.state.engine.begin() as connection:
        call(
            connection,
            "customer_signup(:email,:name,:hash,:tenant,CAST(:id AS uuid),:principal)",
            email=body.email,
            name=body.display_name,
            hash=password_hash(body.password),
            tenant="tenant-" + str(uuid4()),
            id=str(uuid4()),
            principal=str(uuid4()),
        )
    return {
        "status": "verification_required",
        "verification": challenge(request, body.email, "verify"),
    }


@router.post("/v1/auth/email/verification-request")
def verification_request(request: Request, body: EmailInput) -> dict[str, Any]:
    auth_rate(request, body.email)
    return challenge(request, body.email, "verify")


@router.post("/v1/auth/email/verify")
def verify_email(request: Request, body: TokenInput) -> dict[str, str]:
    auth_rate(request)
    with request.app.state.engine.begin() as connection:
        account = call(
            connection, "customer_redeem(:hash,'verify',NULL)", hash=token_hash(body.token)
        )
    if account is None:
        raise AcceptanceError(
            400, "INVALID_OR_EXPIRED_TOKEN", "Verification token is invalid or expired."
        )
    return {"status": "verified", "next": "/v1/auth/login"}


@router.post("/v1/auth/login")
def login(request: Request, body: Login, response: Response) -> dict[str, Any]:
    response.headers["Cache-Control"] = "no-store"
    auth_rate(request, body.email)
    with request.app.state.engine.begin() as connection:
        account = call(connection, "customer_by_email(:email)", email=body.email)
    valid = password_matches(body.password, account["password_hash"] if account else DUMMY_HASH)
    if not valid or account is None:
        raise AcceptanceError(401, "AUTHENTICATION_FAILED", "Email or password is incorrect.")
    if account["verified_at"] is None:
        raise AcceptanceError(
            403, "EMAIL_VERIFICATION_REQUIRED", "Verify your email before logging in."
        )
    refresh = new_token()
    with request.app.state.engine.begin() as connection:
        account = call(
            connection,
            "customer_login(:tenant,:observed,:hash)",
            tenant=account["tenant_id"],
            observed=account["password_hash"],
            hash=token_hash(refresh),
        )
    if account is None:
        raise AcceptanceError(
            401, "AUTHENTICATION_FAILED", "Account credentials changed; log in again."
        )
    return tokens(request, account, refresh)


@router.post("/v1/auth/refresh")
def refresh_token(request: Request, body: RefreshInput, response: Response) -> dict[str, Any]:
    response.headers["Cache-Control"] = "no-store"
    auth_rate(request)
    refresh = new_token()
    with request.app.state.engine.begin() as connection:
        account = call(
            connection,
            "customer_refresh(:old,:new)",
            old=token_hash(body.refresh_token),
            new=token_hash(refresh),
        )
    if account is None:
        raise AcceptanceError(
            401,
            "AUTHENTICATION_FAILED",
            "Refresh credential is expired, revoked, or reused. Log in again.",
        )
    return tokens(request, account, refresh)


@router.post("/v1/auth/logout", status_code=204)
@router.post("/v1/auth/sessions/revoke", status_code=204)
def logout(request: Request, claims: Authenticated) -> Response:
    with authenticated_transaction(request.app.state.engine, claims) as (connection, _):
        require_account(connection, claims)
        call(connection, "customer_credentials(NULL,NULL)")
    return Response(status_code=204)


@router.post("/v1/auth/password/forgot")
def forgot_password(request: Request, body: EmailInput) -> dict[str, Any]:
    auth_rate(request, body.email)
    return challenge(request, body.email, "reset")


@router.post("/v1/auth/password/reset")
def reset_password(request: Request, body: ResetPassword) -> dict[str, str]:
    auth_rate(request)
    with request.app.state.engine.begin() as connection:
        account = call(
            connection,
            "customer_redeem(:hash,'reset',:password)",
            hash=token_hash(body.token),
            password=password_hash(body.password),
        )
    if account is None:
        raise AcceptanceError(
            400, "INVALID_OR_EXPIRED_TOKEN", "Password reset token is invalid or expired."
        )
    return {"status": "password_reset", "next": "/v1/auth/login"}


@router.post("/v1/auth/password/change", status_code=204)
def change_password(request: Request, body: ChangePassword, claims: Authenticated) -> Response:
    auth_rate(request)
    with authenticated_transaction(request.app.state.engine, claims) as (connection, _):
        account = require_account(connection, claims)
        secret = call(connection, "customer_by_email(:email)", email=account["email"])
        if secret is None or not password_matches(body.current_password, secret["password_hash"]):
            raise AcceptanceError(401, "AUTHENTICATION_FAILED", "Current password is incorrect.")
        changed = call(
            connection,
            "customer_credentials(:new,:old)",
            new=password_hash(body.new_password),
            old=secret["password_hash"],
        )
        if not changed:
            raise AcceptanceError(409, "CREDENTIALS_CHANGED", "Credentials changed; log in again.")
    return Response(status_code=204)


@router.get("/v1/auth/me")
def me(request: Request, claims: Authenticated) -> dict[str, Any]:
    with authenticated_transaction(request.app.state.engine, claims) as (connection, _):
        return public_account(require_account(connection, claims))


@router.get("/v1/billing/tariff")
def current_tariff() -> dict[str, Any]:
    return tariff()


@router.get("/v1/agreements/current")
def current_agreement() -> dict[str, Any]:
    return {
        "version": AGREEMENT_VERSION,
        "digest": AGREEMENT_DIGEST,
        "text": AGREEMENT_TEXT,
        "billing_model": "prepaid_wallet",
        "currency": "IRR",
        "tariff": tariff(),
    }


@router.post("/v1/contracts", status_code=201)
def sign_contract(request: Request, body: AcceptAgreement, claims: Authenticated) -> dict[str, Any]:
    if body.version != AGREEMENT_VERSION or body.digest != AGREEMENT_DIGEST:
        raise AcceptanceError(
            409,
            "AGREEMENT_VERSION_CHANGED",
            "Read and accept the current agreement version and digest.",
        )
    with authenticated_transaction(request.app.state.engine, claims) as (connection, _):
        require_account(connection, claims)
        connection.execute(
            text("""INSERT INTO platform.agreement_acceptance
          (tenant_id,contract_id,version,digest,agreement_text,legal_name,principal_id,request_id,remote_address)
          VALUES(:tenant,:id,:version,:digest,:text,:name,:principal,:request,:remote)
          ON CONFLICT(tenant_id,version) DO NOTHING"""),
            {
                "tenant": claims.tenant_id,
                "id": uuid4(),
                "version": body.version,
                "digest": body.digest,
                "text": AGREEMENT_TEXT,
                "name": body.legal_name,
                "principal": claims.sub,
                "request": request.state.request_id,
                "remote": request.client.host if request.client else None,
            },
        )
        row = (
            connection.execute(
                text(
                    "SELECT * FROM platform.agreement_acceptance WHERE tenant_id=:t AND version=:v"
                ),
                {"t": claims.tenant_id, "v": body.version},
            )
            .mappings()
            .one()
        )
        if row["legal_name"] != body.legal_name:
            raise AcceptanceError(
                409,
                "CONTRACT_ALREADY_SIGNED",
                "This agreement was already accepted with a different legal name.",
            )
        return dict(row)


@router.get("/v1/contracts")
def contracts(request: Request, claims: Authenticated) -> list[dict[str, Any]]:
    with authenticated_transaction(request.app.state.engine, claims) as (connection, _):
        require_account(connection, claims)
        return [
            dict(r)
            for r in connection.execute(
                text(
                    "SELECT * FROM platform.agreement_acceptance WHERE tenant_id=:t ORDER BY accepted_at"
                ),
                {"t": claims.tenant_id},
            ).mappings()
        ]


@router.get("/v1/contracts/{contract_id}")
def contract(request: Request, contract_id: UUID, claims: Authenticated) -> dict[str, Any]:
    with authenticated_transaction(request.app.state.engine, claims) as (connection, _):
        require_account(connection, claims)
        row = (
            connection.execute(
                text(
                    "SELECT * FROM platform.agreement_acceptance WHERE tenant_id=:t AND contract_id=:id"
                ),
                {"t": claims.tenant_id, "id": contract_id},
            )
            .mappings()
            .one_or_none()
        )
        if row is None:
            raise AcceptanceError(404, "RESOURCE_NOT_FOUND", "Contract not found.")
        return dict(row)


@router.post("/v1/payments", status_code=201)
def create_payment(request: Request, body: CreatePayment, claims: Authenticated) -> dict[str, Any]:
    mock_payments(request)
    with authenticated_transaction(request.app.state.engine, claims) as (connection, _):
        require_account(connection, claims)
        return financial_result(
            call(
                connection,
                "customer_payment(:key,:amount,:agreement)",
                key=body.idempotency_key,
                amount=body.amount_rial,
                agreement=AGREEMENT_VERSION,
            )
        )


@router.post("/v1/payments/{payment_id}/mock-confirm")
def confirm_payment(request: Request, payment_id: UUID, claims: Authenticated) -> dict[str, Any]:
    mock_payments(request)
    with authenticated_transaction(request.app.state.engine, claims) as (connection, _):
        require_account(connection, claims)
        return financial_result(call(connection, "customer_confirm_payment(:id)", id=payment_id))


@router.post("/v1/payments/{payment_id}/mock-refunds", status_code=201)
def refund_payment(
    request: Request, payment_id: UUID, body: RefundPayment, claims: Authenticated
) -> dict[str, Any]:
    mock_payments(request)
    with authenticated_transaction(request.app.state.engine, claims) as (connection, _):
        require_account(connection, claims)
        return financial_result(
            call(
                connection,
                "customer_refund_payment(:id,:key,:amount)",
                id=payment_id,
                key=body.idempotency_key,
                amount=body.amount_rial,
            )
        )


@router.get("/v1/wallet")
def wallet(request: Request, claims: Authenticated) -> dict[str, Any]:
    with authenticated_transaction(request.app.state.engine, claims) as (connection, _):
        require_account(connection, claims)
        balance = call(connection, "customer_wallet_balance()")
        pending = connection.execute(
            text(
                "SELECT coalesce(sum(price),0) FROM platform.billed_search WHERE tenant_id=:t AND state='pending'"
            ),
            {"t": claims.tenant_id},
        ).scalar_one()
        return {
            "currency": "IRR",
            "balance_rial": balance,
            "reserved_rial": int(pending),
            "billing_model": "prepaid_wallet",
        }


# These names are server-owned constants, never client-supplied SQL identifiers.
HISTORY = {
    "payments": ("payment_intent", "created_at"),
    "transactions": ("wallet_transaction", "created_at"),
    "receipts": ("financial_receipt", "issued_at"),
}


def history(request: Request, claims: Claims, kind: str, page: int, size: int) -> dict[str, Any]:
    table, timestamp = HISTORY[kind]
    with authenticated_transaction(request.app.state.engine, claims) as (connection, _):
        require_account(connection, claims)
        rows = (
            connection.execute(
                text(
                    f"SELECT * FROM platform.{table} WHERE tenant_id=:t ORDER BY {timestamp} DESC,{ {'payments': 'payment_id', 'transactions': 'transaction_id', 'receipts': 'receipt_id'}[kind] } DESC LIMIT :limit OFFSET :offset"
                ),
                {"t": claims.tenant_id, "limit": size + 1, "offset": (page - 1) * size},
            )
            .mappings()
            .all()
        )
        return {
            "items": [dict(r) for r in rows[:size]],
            "page": page,
            "page_size": size,
            "has_more": len(rows) > size,
        }


@router.get("/v1/payments")
def payments(
    request: Request,
    claims: Authenticated,
    page: Annotated[int, Query(ge=1, le=10000)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 50,
) -> dict[str, Any]:
    return history(request, claims, "payments", page, page_size)


@router.get("/v1/payments/{payment_id}")
def payment(request: Request, payment_id: UUID, claims: Authenticated) -> dict[str, Any]:
    with authenticated_transaction(request.app.state.engine, claims) as (connection, _):
        require_account(connection, claims)
        row = (
            connection.execute(
                text("SELECT * FROM platform.payment_intent WHERE tenant_id=:t AND payment_id=:id"),
                {"t": claims.tenant_id, "id": payment_id},
            )
            .mappings()
            .one_or_none()
        )
        if row is None:
            raise AcceptanceError(404, "RESOURCE_NOT_FOUND", "Payment not found.")
        return dict(row)


@router.get("/v1/wallet/transactions")
def transactions(
    request: Request,
    claims: Authenticated,
    page: Annotated[int, Query(ge=1, le=10000)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 50,
) -> dict[str, Any]:
    return history(request, claims, "transactions", page, page_size)


@router.get("/v1/financial/receipts")
def receipts(
    request: Request,
    claims: Authenticated,
    page: Annotated[int, Query(ge=1, le=10000)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 50,
) -> dict[str, Any]:
    return history(request, claims, "receipts", page, page_size)


@router.get("/v1/financial/receipts/{receipt_id}")
def receipt(request: Request, receipt_id: UUID, claims: Authenticated) -> dict[str, Any]:
    with authenticated_transaction(request.app.state.engine, claims) as (connection, _):
        require_account(connection, claims)
        row = connection.execute(
            text(
                "SELECT document FROM platform.financial_receipt WHERE tenant_id=:t AND receipt_id=:id"
            ),
            {"t": claims.tenant_id, "id": receipt_id},
        ).scalar_one_or_none()
        if row is None:
            raise AcceptanceError(404, "RESOURCE_NOT_FOUND", "Receipt not found.")
        return dict(row)


@router.get("/v1/financial/summary")
def financial_summary(request: Request, claims: Authenticated) -> dict[str, Any]:
    with authenticated_transaction(request.app.state.engine, claims) as (connection, _):
        require_account(connection, claims)
        balance = call(connection, "customer_wallet_balance()")
        rows = connection.execute(
            text(
                "SELECT kind,sum(amount) AS amount,count(*) AS count FROM platform.wallet_transaction WHERE tenant_id=:t GROUP BY kind"
            ),
            {"t": claims.tenant_id},
        ).mappings()
        return {
            "currency": "IRR",
            "balance_rial": balance,
            "totals": {
                r["kind"]: {"amount_rial": int(r["amount"]), "count": r["count"]} for r in rows
            },
        }


@router.get("/v1/onboarding")
def onboarding(request: Request, claims: Authenticated) -> dict[str, Any]:
    with authenticated_transaction(request.app.state.engine, claims) as (connection, _):
        account = require_account(connection, claims)
        signed = connection.execute(
            text(
                "SELECT EXISTS(SELECT FROM platform.agreement_acceptance WHERE tenant_id=:t AND version=:v)"
            ),
            {"t": claims.tenant_id, "v": AGREEMENT_VERSION},
        ).scalar_one()
        balance = call(connection, "customer_wallet_balance()")
        generation = connection.execute(
            text(
                "SELECT generation_id FROM platform.search_generation WHERE tenant_id=:t AND state='active'"
            ),
            {"t": claims.tenant_id},
        ).scalar_one_or_none()
        next_action = (
            "accept_agreement"
            if not signed
            else "charge_wallet"
            if balance < 32
            else "ingest_publish_and_wait_for_index"
            if generation is None
            else "search"
        )
        return {
            "account": public_account(account),
            "agreement_accepted": signed,
            "wallet_balance_rial": balance,
            "currency": "IRR",
            "next_action": next_action,
            "search_generation_id": str(generation) if generation else None,
            "search_status_endpoint": "/v1/catalog/search-status",
        }


@router.post("/v1/billing/quote")
def price_quote(request: Request, body: QuoteInput, claims: Authenticated) -> dict[str, Any]:
    from search_platform.accounts.search_billing import request_quote

    with authenticated_transaction(request.app.state.engine, claims) as (connection, _):
        require_account(connection, claims)
        return request_quote(connection, claims, body.route, body.request)
