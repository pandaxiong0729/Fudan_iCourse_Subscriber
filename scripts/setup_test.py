"""Manual setup checks. Log only check names and sanitized failure codes."""

import argparse
import os
import re
import smtplib
import ssl
from contextlib import redirect_stderr, redirect_stdout
from email.message import EmailMessage

from src.runtime import config


class CheckFailure(Exception):
    """Contains only a fixed, non-sensitive diagnostic code."""


def check(label, operation, *args):
    try:
        # The regular clients may print session diagnostics. Keep those out of CI.
        with open(os.devnull, "w") as sink, redirect_stdout(sink), redirect_stderr(sink):
            operation(*args)
    except Exception as error:
        if isinstance(error, CheckFailure):
            code = str(error)
        else:
            code = type(error).__name__
            stages = {
                "_get_auth_context": "UIS redirect",
                "_query_auth_methods": "UIS sign-in methods",
                "_get_public_key": "UIS public key",
                "_auth_execute": "UIS sign-in",
                "_authenticate_totp": "UIS second factor",
                "_get_cas_ticket": "UIS service ticket",
                "_establish_session": "WebVPN session",
                "authenticate_icourse": "iCourse CAS",
            }
            frame = error.__traceback__
            stage = None
            while frame:
                stage = stages.get(frame.tb_frame.f_code.co_name, stage)
                frame = frame.tb_next
            if stage:
                code += ", " + stage
                for key, value in re.findall(r"\b(code|status)=(\d{3,5})\b", str(error)):
                    code += f", {key} {value}"
                if str(error).startswith("WebVPN session cold"):
                    code += ", expired session"
            status = getattr(getattr(error, "response", None), "status_code", None)
            smtp_code = getattr(error, "smtp_code", None)
            if isinstance(status, int):
                code += f" HTTP {status}"
            if isinstance(smtp_code, int):
                code += f" SMTP {smtp_code}"
        print(f"FAIL {label} ({code})", flush=True)
        return False
    print(f"PASS {label}", flush=True)
    return True


def campus():
    from src.api.icourse import ICourseClient
    from src.api.webvpn import WebVPNSession

    vpn = WebVPNSession()
    client = ICourseClient(vpn)

    def login():
        if not all((config.STUDENT_ID, config.PASSWORD, config.TOTP_SECRET)):
            raise CheckFailure("MissingCampusCredentials")
        vpn.login()
        vpn.authenticate_icourse()
        if not client.get_userinfo().get("id"):
            raise CheckFailure("MissingAuthenticatedUser")

    def course_metadata(course_id):
        if not course_id.isascii() or not course_id.isdecimal():
            raise CheckFailure("InvalidCourseID")
        details = client.get_course_detail(course_id)
        if not details["title"] or details["title"] == "Unknown":
            raise CheckFailure("MissingCourseTitle")

    try:
        authenticated = check("Campus login", login)
        if not config.COURSE_IDS:
            print("FAIL Course metadata (MissingCourseIDs)")
            return False
        if not authenticated:
            print("SKIP Course metadata (CampusLoginFailed)")
            return False
        all_readable = True
        for index, course_id in enumerate(dict.fromkeys(config.COURSE_IDS), 1):
            if not check(f"Course metadata #{index}", course_metadata, course_id):
                all_readable = False
        return all_readable
    finally:
        vpn.session.close()


def deepseek():
    import requests

    provider = next((p for p in config.resolve_model_providers() if p["name"] == "deepseek"), None)
    if not provider or not provider["models"]:
        raise CheckFailure("MissingDeepSeekConfiguration")
    if not provider["base_url"].startswith("https://"):
        raise CheckFailure("HTTPSRequired")
    response = requests.post(
        provider["base_url"].rstrip("/") + "/chat/completions",
        headers={"Authorization": "Bearer " + provider["api_key"]},
        json={
            "model": provider["models"][0],
            "messages": [{"role": "user", "content": "Reply with OK."}],
            "thinking": {"type": "disabled"},
            "max_tokens": 16,
        },
        timeout=30,
        allow_redirects=False,
    )
    response.raise_for_status()
    content = response.json()["choices"][0]["message"].get("content")
    if not isinstance(content, str) or not content.strip():
        raise CheckFailure("EmptyCompletion")


def send_email():
    if not all((config.SMTP_EMAIL, config.SMTP_PASSWORD, config.RECEIVER_EMAIL)):
        raise CheckFailure("MissingMailConfiguration")
    message = EmailMessage()
    message["From"] = config.SMTP_EMAIL
    message["To"] = config.RECEIVER_EMAIL
    message["Subject"] = "[iCourse Subscriber] 配置测试邮件"
    message.set_content("这封邮件由手动运行的 Setup Test 工作流发送，用于验证课程订阅的邮件投递。")
    with smtplib.SMTP_SSL(
        config.SMTP_HOST, config.SMTP_PORT, context=ssl.create_default_context(), timeout=30
    ) as smtp:
        smtp.login(config.SMTP_EMAIL, config.SMTP_PASSWORD)
        smtp.send_message(message, from_addr=config.SMTP_EMAIL, to_addrs=[config.RECEIVER_EMAIL])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("service", choices=("campus", "deepseek", "email"))
    service = parser.parse_args().service
    if service == "campus":
        passed = campus()
    elif service == "deepseek":
        passed = check("DeepSeek completion", deepseek)
    else:
        passed = check("SMTP accepted setup test email", send_email)
    raise SystemExit(0 if passed else 1)
