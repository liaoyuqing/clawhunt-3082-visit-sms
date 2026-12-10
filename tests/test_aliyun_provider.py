"""国内服务商适配器：RPC 签名、请求参数、错误分类与端点约束。"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
from urllib.parse import quote

import httpx
import pytest

from app.services.sms.aliyun import (
    AliyunSmsProvider,
    canonical_query,
    is_retryable_code,
    percent_encode,
    sign_params,
)
from app.services.sms.base import SmsError, SmsMessage

TEST_KEY_ID = "test-access-key-id"
TEST_SECRET = "test-access-key-secret-value"
ENDPOINT = "https://dysmsapi.aliyuncs.com/"


def _message() -> SmsMessage:
    return SmsMessage(
        phone="13800000001",
        sign_name="会员空间平台",
        template_id="SMS_000000001",
        params={
            "date": "2026年12月20日",
            "slot": "09:30-11:00",
            "code": "123456",
            "link": "https://member-space.example.com/m/abc12345",
        },
    )


def _encode(value: str) -> str:
    """独立实现：逐字符做 RFC3986 编码，不复用被测函数。"""
    chunks: list[str] = []
    for char in str(value):
        if char.isascii() and (char.isalnum() or char in "-_.~"):
            chunks.append(char)
        else:
            chunks.extend("%{:02X}".format(byte) for byte in char.encode("utf-8"))
    return "".join(chunks)


def _reference_signature(params: dict[str, str], secret: str) -> str:
    canonical = "&".join(f"{_encode(k)}={_encode(v)}" for k, v in sorted(params.items()))
    string_to_sign = f"GET&{_encode('/')}&{_encode(canonical)}"
    digest = hmac.new((secret + "&").encode("utf-8"), string_to_sign.encode("utf-8"), hashlib.sha1).digest()
    return base64.b64encode(digest).decode("ascii")


def _provider(handler, **overrides) -> AliyunSmsProvider:
    client = httpx.Client(transport=httpx.MockTransport(handler))
    kwargs = {
        "access_key_id": TEST_KEY_ID,
        "access_key_secret": TEST_SECRET,
        "endpoint": ENDPOINT,
        "client": client,
    }
    kwargs.update(overrides)
    return AliyunSmsProvider(**kwargs)


def test_percent_encode_matches_rpc_rules():
    assert percent_encode("a b+c*d~e") == "a%20b%2Bc%2Ad~e"
    assert percent_encode("/") == "%2F"
    assert percent_encode("会员空间平台") == quote("会员空间平台", safe="")
    assert canonical_query({"b": "2", "a": "1"}) == "a=1&b=2"


def test_signature_matches_independent_implementation():
    params = {"AccessKeyId": TEST_KEY_ID, "Action": "SendSms", "PhoneNumbers": "13800000001"}
    assert sign_params(params, TEST_SECRET) == _reference_signature(params, TEST_SECRET)


def test_send_builds_signed_rpc_request_and_returns_biz_id():
    captured: dict[str, httpx.Request] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["request"] = request
        return httpx.Response(200, json={"Code": "OK", "BizId": "biz-0001", "RequestId": "req-0001"})

    provider = _provider(handler)
    biz_id = provider.send(_message())

    assert biz_id == "biz-0001"
    request = captured["request"]
    params = dict(request.url.params)
    assert params["Action"] == "SendSms"
    assert params["Version"] == "2017-05-25"
    assert params["Format"] == "JSON"
    assert params["SignatureMethod"] == "HMAC-SHA1"
    assert params["SignatureVersion"] == "1.0"
    assert params["RegionId"] == "cn-hangzhou"
    assert params["SignName"] == "会员空间平台"
    assert params["TemplateCode"] == "SMS_000000001"
    assert params["PhoneNumbers"] == "13800000001"
    assert params["AccessKeyId"] == TEST_KEY_ID
    assert len(params["SignatureNonce"]) == 32
    assert params["Timestamp"].endswith("Z") and len(params["Timestamp"]) == 20
    assert json.loads(params["TemplateParam"]) == _message().params
    assert "2026年12月20日" in params["TemplateParam"], "模板变量里的中文保持原文，不被转义成 ASCII 码点"

    signed = {key: value for key, value in params.items() if key != "Signature"}
    assert params["Signature"] == _reference_signature(signed, TEST_SECRET)


def test_server_error_is_retryable():
    provider = _provider(lambda request: httpx.Response(502, text="bad gateway"))
    with pytest.raises(SmsError) as excinfo:
        provider.send(_message())
    assert excinfo.value.code == "HTTP_5XX"
    assert excinfo.value.retryable is True


def test_client_error_is_not_retryable():
    provider = _provider(lambda request: httpx.Response(400, text="bad request"))
    with pytest.raises(SmsError) as excinfo:
        provider.send(_message())
    assert excinfo.value.code == "HTTP_4XX"
    assert excinfo.value.retryable is False


def test_business_errors_carry_provider_code():
    provider = _provider(
        lambda request: httpx.Response(200, json={"Code": "isv.SMS_TEMPLATE_ILLEGAL", "Message": "模板不合法"})
    )
    with pytest.raises(SmsError) as excinfo:
        provider.send(_message())
    assert excinfo.value.code == "isv.SMS_TEMPLATE_ILLEGAL"
    assert excinfo.value.retryable is False

    throttled = _provider(lambda request: httpx.Response(200, json={"Code": "isv.BUSINESS_LIMIT_CONTROL"}))
    with pytest.raises(SmsError) as excinfo2:
        throttled.send(_message())
    assert excinfo2.value.retryable is True


def test_network_error_is_wrapped_as_retryable():
    def boom(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused")

    provider = _provider(boom)
    with pytest.raises(SmsError) as excinfo:
        provider.send(_message())
    assert excinfo.value.code == "NETWORK_ERROR"
    assert excinfo.value.retryable is True


def test_non_json_body_is_retryable():
    provider = _provider(lambda request: httpx.Response(200, text="<html>gateway</html>"))
    with pytest.raises(SmsError) as excinfo:
        provider.send(_message())
    assert excinfo.value.code == "BAD_RESPONSE"


def test_endpoint_must_stay_domestic():
    with pytest.raises(RuntimeError):
        _provider(lambda request: httpx.Response(200, json={}), endpoint="https://sms.example.net/")
    with pytest.raises(RuntimeError):
        _provider(
            lambda request: httpx.Response(200, json={}),
            endpoint="https://dysmsapi.aliyuncs.com.evil.example/",
        )
    assert _provider(lambda request: httpx.Response(200, json={})).name == "aliyun"


def test_repr_hides_credentials():
    text = repr(_provider(lambda request: httpx.Response(200, json={})))
    assert TEST_SECRET not in text
    assert TEST_KEY_ID not in text
    assert "aliyun" in text


def test_missing_credentials_named_in_error():
    with pytest.raises(RuntimeError) as excinfo:
        _provider(lambda request: httpx.Response(200, json={}), access_key_secret="")
    assert "ALIYUN_SMS_ACCESS_KEY_SECRET" in str(excinfo.value)


def test_retryable_classifier():
    assert is_retryable_code("isv.SYSTEM_BUSY") is True
    assert is_retryable_code("isv.BUSINESS_LIMIT_CONTROL") is True
    assert is_retryable_code("isv.SMS_TEMPLATE_ILLEGAL") is False


def test_params_include_no_secret_material():
    provider = _provider(lambda request: httpx.Response(200, json={"Code": "OK", "BizId": "x"}))
    params = provider.build_params(_message())
    assert params["AccessKeyId"] == TEST_KEY_ID
    assert TEST_SECRET not in json.dumps(params, ensure_ascii=False)
    assert "Signature" not in params
