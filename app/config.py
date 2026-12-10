"""运行参数：所有账号、签名、模板 ID 与密钥只从环境变量（含 .env 文件）读取。

本模块不包含任何默认凭据；缺失必填项时在进程启动阶段直接失败，
而不是带着空账号去调用短信网关。
"""
from __future__ import annotations

from functools import lru_cache
from zoneinfo import ZoneInfo

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

# 短链签名密钥的最小长度与黑名单片段：宁可启动失败，也不接受可猜或随仓库走的弱密钥
MANAGE_LINK_KEY_MIN_LENGTH = 32
MANAGE_LINK_KEY_BANNED_FRAGMENTS = ("test-manage-link", "changeme", "placeholder", "example")


def validate_manage_link_key(value: str, verify_code_key: str = "") -> str:
    """校验 MANAGE_LINK_KEY 的强度，不合格就报错并点名变量。

    拒绝：长度不足 32、全同字符、含演示/占位片段、与 VERIFY_CODE_KEY 相同。
    """
    key = (value or "").strip()
    if len(key) < MANAGE_LINK_KEY_MIN_LENGTH:
        raise RuntimeError(
            f"MANAGE_LINK_KEY 长度必须 >= {MANAGE_LINK_KEY_MIN_LENGTH} 字符，"
            "可用 openssl rand -hex 32 或 python -c \"import secrets;print(secrets.token_hex(32))\" 生成"
        )
    if len(set(key)) == 1:
        raise RuntimeError("MANAGE_LINK_KEY 不能是同一个字符重复，请改用随机值（openssl rand -hex 32）")
    lowered = key.lower()
    for fragment in MANAGE_LINK_KEY_BANNED_FRAGMENTS:
        if fragment in lowered:
            raise RuntimeError(f"MANAGE_LINK_KEY 含有演示/占位片段 '{fragment}'，请改用随机值（openssl rand -hex 32）")
    if verify_code_key and key == verify_code_key.strip():
        raise RuntimeError("MANAGE_LINK_KEY 不能与 VERIFY_CODE_KEY 相同，请为短链签名单独生成一个密钥")
    return key


class Settings(BaseSettings):
    """环境变量映射（大小写不敏感）。"""

    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore", case_sensitive=False)

    app_name: str = "visit-notify"
    app_timezone: str = "Asia/Shanghai"
    database_url: str
    db_schema: str = "visit"
    db_echo: bool = False

    # 对外站点与短链
    public_base_url: str = ""

    # 核验码：明文不落库，只存 HMAC 摘要（校验用），密钥来自环境
    verify_code_key: str = ""
    # 管理短链的 HMAC 签名密钥与有效期；必填，绝不回落到核验码密钥
    manage_link_key: str = ""
    manage_link_ttl_days: int = 30

    # 运维口（手动触发放提醒）
    admin_token: str = ""

    # 短信通道
    sms_provider: str = "mock"
    sms_sign_name: str = ""
    sms_template_booking_confirmed: str = ""
    sms_template_visit_reminder: str = ""
    sms_template_cancel_receipt: str = ""
    # 首次失败后最多再试几次；默认 3 次，即最多 4 次发送
    sms_max_retries: int = 3
    # 总发送次数硬上限：min(1 + SMS_MAX_RETRIES, SMS_MAX_ATTEMPTS)，默认 4
    sms_max_attempts: int = 4
    sms_retry_base_seconds: float = 1.0
    sms_retry_cap_seconds: float = 8.0

    # 国内服务商（阿里云短信）凭据：用 SecretStr 包住，repr/日志里只显示掩码
    aliyun_sms_access_key_id: SecretStr = SecretStr("")
    aliyun_sms_access_key_secret: SecretStr = SecretStr("")
    aliyun_sms_endpoint: str = "https://dysmsapi.aliyuncs.com/"
    aliyun_sms_region_id: str = "cn-hangzhou"

    # 常驻进程内定时器（默认关闭，生产用系统 cron 触发 CLI）
    enable_scheduler: bool = False

    @property
    def tz(self) -> ZoneInfo:
        return ZoneInfo(self.app_timezone)

    @property
    def max_attempts(self) -> int:
        """总发送次数 = min(首次 1 次 + 重试次数, sms_max_attempts 硬上限)。

        默认首次 1 次 + 最多重试 3 次 = 最多 4 次发送；即使把 SMS_MAX_RETRIES 配大，
        也不会超过 SMS_MAX_ATTEMPTS（默认 4）。
        """
        return min(1 + max(0, self.sms_max_retries), max(1, self.sms_max_attempts))

    @property
    def manage_signing_key(self) -> str:
        """管理短链签名密钥：必须单独配置且满足强度要求，不回落到核验码密钥。"""
        self.require("manage_link_key")
        return validate_manage_link_key(self.manage_link_key, self.verify_code_key)

    @property
    def aliyun_key_id(self) -> str:
        return self.aliyun_sms_access_key_id.get_secret_value()

    @property
    def aliyun_key_secret(self) -> str:
        return self.aliyun_sms_access_key_secret.get_secret_value()

    def value_of(self, name: str) -> str:
        """取配置项的真实值（SecretStr 也能取），用于校验与传参。"""
        value = getattr(self, name, "")
        if isinstance(value, SecretStr):
            return value.get_secret_value()
        return value

    def require(self, *names: str) -> None:
        """按需校验：只在真正要用到某项时检查，缺失即报错并点名环境变量。"""
        missing = [name for name in names if not self.value_of(name)]
        if missing:
            raise RuntimeError("缺少必需的环境变量: " + ", ".join(name.upper() for name in missing))


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
