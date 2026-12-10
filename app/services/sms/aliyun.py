"""国内短信服务商适配器（阿里云短信 SendSms，RPC 签名 v1.0）。

只允许国内网关域名（*.aliyuncs.com），拒绝把短信内容与手机号发往境外端点。
AccessKey 只从 Settings（环境变量）注入，类内不出现任何字面量凭据；
类不实现 __repr__ 泄漏，打印出来只有区域名。
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import uuid
from datetime import datetime, timezone
from urllib.parse import quote, urlparse

import httpx

from app.services.sms.base import SmsError, SmsMessage, SmsProvider

DOMESTIC_DOMAIN_SUFFIX = ".aliyuncs.com"
RETRYABLE_MARKERS = ("SYSTEM", "BUSY", "LIMIT", "THROTTL")


def percent_encode(value: str) -> str:
    """阿里云 RPC 签名要求的百分号编码（RFC3986，空格为 %20，星号为 %2A，波浪号不编码）。"""
    return quote(str(value), safe="").replace("+", "%20").replace("*", "%2A").replace("%7E", "~")


def canonical_query(params: dict[str, str]) -> str:
    return "&".join(f"{percent_encode(k)}={percent_encode(v)}" for k, v in sorted(params.items()))


def sign_params(params: dict[str, str], access_key_secret: str, method: str = "GET") -> str:
    string_to_sign = f"{method}&{percent_encode('/')}&{percent_encode(canonical_query(params))}"
    digest = hmac.new(
        (access_key_secret + "&").encode("utf-8"), string_to_sign.encode("utf-8"), hashlib.sha1
    ).digest()
    return base64.b64encode(digest).decode("ascii")


def is_retryable_code(code: str) -> bool:
    if not code:
        return True
    upper = code.upper()
    return any(marker in upper for marker in RETRYABLE_MARKERS)


class AliyunSmsProvider(SmsProvider):
    name = "aliyun"

    def __init__(
        self,
        *,
        access_key_id: str,
        access_key_secret: str,
        endpoint: str,
        region_id: str = "cn-hangzhou",
        client: httpx.Client | None = None,
        timeout: float = 10.0,
    ) -> None:
        if not access_key_id or not access_key_secret:
            raise RuntimeError(
                "阿里云短信凭据缺失：请设置 ALIYUN_SMS_ACCESS_KEY_ID 与 ALIYUN_SMS_ACCESS_KEY_SECRET"
            )
        host = (urlparse(endpoint).hostname or "").lower()
        if host != "dysmsapi.aliyuncs.com" and not host.endswith(DOMESTIC_DOMAIN_SUFFIX):
            raise RuntimeError(f"拒绝使用非国内短信网关: {host or endpoint}")
        self._key_id = access_key_id
        self._secret = access_key_secret
        self._endpoint = endpoint
        self._region = region_id
        self._client = client or httpx.Client()
        self._timeout = timeout

    def __repr__(self) -> str:
        return f"<AliyunSmsProvider region={self._region} endpoint={self._endpoint}>"

    def build_params(
        self,
        message: SmsMessage,
        *,
        nonce: str | None = None,
        timestamp: datetime | None = None,
    ) -> dict[str, str]:
        """组装请求参数（不含 Signature），时间戳取 UTC 秒级。"""
        stamp = timestamp or datetime.now(timezone.utc)
        if stamp.tzinfo is None:
            stamp = stamp.replace(tzinfo=timezone.utc)
        return {
            "AccessKeyId": self._key_id,
            "Action": "SendSms",
            "Format": "JSON",
            "PhoneNumbers": message.phone,
            "RegionId": self._region,
            "SignName": message.sign_name,
            "SignatureMethod": "HMAC-SHA1",
            "SignatureNonce": nonce or uuid.uuid4().hex,
            "SignatureVersion": "1.0",
            "TemplateCode": message.template_id,
            "TemplateParam": json.dumps(
                message.params, ensure_ascii=False, separators=(",", ":"), sort_keys=True
            ),
            "Timestamp": stamp.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "Version": "2017-05-25",
        }

    def send(self, message: SmsMessage) -> str:
        params = self.build_params(message)
        params["Signature"] = sign_params(params, self._secret)
        try:
            response = self._client.get(self._endpoint, params=params, timeout=self._timeout)
        except httpx.HTTPError as exc:
            raise SmsError(f"network error: {type(exc).__name__}", code="NETWORK_ERROR", retryable=True) from None

        if response.status_code >= 500:
            raise SmsError(f"provider http {response.status_code}", code="HTTP_5XX", retryable=True)
        if response.status_code >= 400:
            raise SmsError(f"provider http {response.status_code}", code="HTTP_4XX", retryable=False)
        try:
            payload = response.json()
        except ValueError:
            raise SmsError("provider returned non-json body", code="BAD_RESPONSE", retryable=True) from None

        code = str(payload.get("Code") or "")
        if code == "OK":
            return str(payload.get("BizId") or payload.get("RequestId") or "")
        detail = str(payload.get("Message") or "")[:200]
        raise SmsError(f"{code}: {detail}" if detail else code, code=code or "UNKNOWN", retryable=is_retryable_code(code))
