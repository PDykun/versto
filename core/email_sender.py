import contextlib
import os
import smtplib
import socket
import threading
import time
from email.message import EmailMessage

from core.i18n import tr
from core.logger import get_logger, trace_action
from core.updater import _build_ssl_context

logger = get_logger("email_sender")

MAX_EMAIL_ATTACHMENTS_BYTES = 20 * 1024 * 1024  # 20 МБ на одно письмо (запас под base64/MIME)
_SMTP_RETRY_DELAYS = (1.5, 3.0)
_ORIG_SMTP = smtplib.SMTP
_ORIG_SMTP_SSL = smtplib.SMTP_SSL


class EmailCancelledError(Exception):
    """Исключение при отмене отправки писем пользователем."""


class EmailPartialDeliveryError(RuntimeError):
    """Исключение при частичной доставке: часть файлов отправлена, остальные не доставлены."""

    def __init__(self, message, *, sent_files=None, remaining_files=None, original_error=None):
        super().__init__(message)
        self.sent_files = list(sent_files or [])
        self.remaining_files = list(remaining_files or [])
        self.original_error = original_error


def _is_retryable_smtp_error(exc):
    """Возвращает True для временных сетевых/SMTP-сбоев (4xx, разрыв соединения, таймаут)."""
    if isinstance(exc, (EmailCancelledError, smtplib.SMTPAuthenticationError)):
        return False
    if isinstance(exc, smtplib.SMTPResponseException):
        try:
            code = int(exc.smtp_code)
        except (TypeError, ValueError):
            return False
        return 400 <= code < 500
    return isinstance(exc, (smtplib.SMTPServerDisconnected, TimeoutError, OSError))


def _normalize_smtp_security(raw_value):
    val = str(raw_value or "ssl").strip().lower()
    if val == "tls":
        return "starttls"
    if val in ("ssl", "starttls", "none"):
        return val
    raise ValueError(f"Unsupported smtp_security value: {raw_value!r}")


def _is_insecure_smtp_auth_allowed(app_settings):
    raw = app_settings.get("allow_insecure_smtp_auth", False)
    if isinstance(raw, bool):
        return raw
    return str(raw or "").strip().lower() in ("1", "true", "yes")


def _has_unsafe_header_chars(value):
    return any(ch in str(value or "") for ch in ("\r", "\n", "\x00"))


def _validate_email_header_value(label, value):
    raw = str(value or "")
    if _has_unsafe_header_chars(raw):
        raise ValueError(f"Invalid control character in {label}")
    return raw.strip()


def is_smtp_configured(app_settings):
    """Проверяет, заполнены ли обязательные параметры SMTP (независимо от автоотправки)."""
    raw_host = app_settings.get("smtp_host", "")
    raw_to = app_settings.get("email_to", "")
    raw_from = app_settings.get("email_from", "")
    raw_user = app_settings.get("smtp_user", "")
    if any(_has_unsafe_header_chars(v) for v in (raw_host, raw_to, raw_from, raw_user)):
        return False
    smtp_host = str(raw_host).strip()
    smtp_port = str(app_settings.get("smtp_port", "")).strip()
    email_to = str(raw_to).strip()
    sender = (str(raw_from) or str(raw_user)).strip()
    if not (smtp_host and smtp_port.isdigit() and email_to and sender and "@" in email_to):
        return False
    port_num = int(smtp_port)
    return 1 <= port_num <= 65535


def is_email_auto_send_ready(app_settings):
    auto_enabled = str(app_settings.get("email_auto_send", "false")).lower() == "true"
    return bool(auto_enabled and is_smtp_configured(app_settings))


def find_oversized_email_files(file_paths, max_bytes=None):
    """Возвращает список (filepath, size_bytes) для файлов, чей размер превышает max_bytes."""
    limit = MAX_EMAIL_ATTACHMENTS_BYTES if max_bytes is None else max_bytes
    oversized = []
    for fp in (file_paths or []):
        try:
            fsize = os.path.getsize(fp)
        except OSError:
            continue
        if fsize > limit:
            oversized.append((fp, fsize))
    return oversized


def split_files_into_email_batches(file_paths, max_bytes=None, reject_oversized=False):
    """Разбивает список файлов на порции так, чтобы суммарный размер вложений не превышал max_bytes."""
    limit = MAX_EMAIL_ATTACHMENTS_BYTES if max_bytes is None else max_bytes
    if reject_oversized:
        oversized = find_oversized_email_files(file_paths, max_bytes=limit)
        if oversized:
            names = ", ".join(f"{os.path.basename(p)} ({sz / (1024 * 1024):.1f} MB)" for p, sz in oversized)
            limit_mb = limit / (1024 * 1024)
            raise ValueError(f"Attachment exceeds email size limit ({limit_mb:.0f} MB): {names}")

    batches = []
    current_batch = []
    current_size = 0

    for fp in file_paths:
        try:
            fsize = os.path.getsize(fp)
        except OSError:
            fsize = 0

        if current_batch and (current_size + fsize > limit):
            batches.append(current_batch)
            current_batch = [fp]
            current_size = fsize
        else:
            current_batch.append(fp)
            current_size += fsize

    if current_batch:
        batches.append(current_batch)
    return batches


def _build_email_message(email_from, email_to, subject, batch_files, app_name, app_version):
    safe_from = _validate_email_header_value("From", email_from)
    safe_to = _validate_email_header_value("To", email_to)
    safe_subject = _validate_email_header_value("Subject", subject)
    msg = EmailMessage()
    msg["Subject"] = safe_subject
    msg["From"] = safe_from
    msg["To"] = safe_to
    file_names = "\n".join(f"• {os.path.basename(p)}" for p in batch_files)
    msg.set_content(tr("converter.email_body", app=app_name, ver=app_version, files=file_names))

    for fp in batch_files:
        with open(fp, "rb") as f:
            data = f.read()
        safe_fname = os.path.basename(fp).replace("\r", "").replace("\n", "").replace("\x00", "")
        msg.add_attachment(
            data,
            maintype="application",
            subtype="octet-stream",
            filename=safe_fname or "book.bin"
        )
    return msg


def _abort_smtp_socket(server):
    sock = getattr(server, "sock", None)
    if sock is not None:
        try:
            sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        try:
            sock.close()
        except OSError:
            pass


def _run_with_cancel_watcher(cancel_event, close_fn, fn, *, cancel_msg="Email sending cancelled"):
    if cancel_event is None:
        return fn()
    if cancel_event.is_set():
        raise EmailCancelledError(cancel_msg)
    done_ev = threading.Event()

    def _watch():
        while not done_ev.is_set():
            if cancel_event.wait(0.05):
                try:
                    close_fn()
                except Exception as exc:
                    logger.debug("Ошибка закрытия SMTP-соединения при отмене: %s", exc)
                return

    watcher = threading.Thread(target=_watch, name="SmtpCancelWatcher", daemon=True)
    watcher.start()
    try:
        return fn()
    except (OSError, smtplib.SMTPException):
        if cancel_event.is_set():
            raise EmailCancelledError(cancel_msg) from None
        raise
    finally:
        done_ev.set()
        watcher.join(timeout=0.5)


def send_converted_files_via_email(
    app_settings, file_paths, app_name, app_version, progress_callback=None, cancel_event=None
):
    if not file_paths:
        return
    if cancel_event is not None and cancel_event.is_set():
        raise EmailCancelledError("Email sending cancelled")
    if not is_smtp_configured(app_settings):
        raise ValueError(tr("settings.email_test_incomplete"))

    smtp_host = app_settings.get("smtp_host", "").strip()
    smtp_port = int(str(app_settings.get("smtp_port", "465")).strip())
    smtp_sec = _normalize_smtp_security(app_settings.get("smtp_security", "ssl"))
    smtp_user = app_settings.get("smtp_user", "").strip()
    smtp_password = app_settings.get("smtp_password", "")
    email_from = (app_settings.get("email_from", "") or smtp_user).strip()
    email_to = app_settings.get("email_to", "").strip()

    if smtp_sec == "none" and smtp_user:
        if not _is_insecure_smtp_auth_allowed(app_settings):
            raise ValueError(
                "SMTP-авторизация без шифрования (smtp_security='none') запрещена. "
                "Включите SSL/STARTTLS или явно разрешите allow_insecure_smtp_auth."
            )
        logger.warning(
            "SMTP-авторизация для %s:%s выполняется без шифрования (smtp_security='none')",
            smtp_host,
            smtp_port,
        )

    oversized = find_oversized_email_files(file_paths)
    if oversized:
        names = ", ".join(f"{os.path.basename(p)} ({sz / (1024 * 1024):.1f} MB)" for p, sz in oversized)
        limit_mb = MAX_EMAIL_ATTACHMENTS_BYTES / (1024 * 1024)
        raise ValueError(f"Attachment exceeds email size limit ({limit_mb:.0f} MB): {names}")

    if progress_callback:
        progress_callback(15, tr("converter.progress_email_prep"))

    batches = split_files_into_email_batches(file_paths)
    total_batches = len(batches)
    base_subject = tr("converter.email_subject", app=app_name, count=len(file_paths))

    if cancel_event is not None and cancel_event.is_set():
        raise EmailCancelledError("Email sending cancelled")
    if progress_callback:
        progress_callback(45, tr("converter.progress_email_connect", host=smtp_host))

    ssl_ctx = _build_ssl_context() if smtp_sec in ("ssl", "starttls") else None
    sent_files = []
    session_stack = None
    server = None

    def _close_session():
        nonlocal session_stack, server
        if session_stack is not None:
            try:
                session_stack.close()
            except Exception as exc:
                logger.debug("Ошибка закрытия SMTP-сессии: %s", exc)
        session_stack = None
        server = None

    active_server_ref = [None]

    def _abort_active():
        srv = active_server_ref[0] or server
        if srv is not None:
            _abort_smtp_socket(srv)

    def _open_session():
        nonlocal session_stack, server
        _close_session()
        stack = contextlib.ExitStack()
        try:
            def _connect_and_login():
                if smtp_sec == "ssl":
                    if smtplib.SMTP_SSL is _ORIG_SMTP_SSL:
                        raw_srv = smtplib.SMTP_SSL(timeout=30, context=ssl_ctx)
                        active_server_ref[0] = raw_srv
                        raw_srv.connect(smtp_host, smtp_port)
                        srv = stack.enter_context(raw_srv)
                    else:
                        srv = stack.enter_context(
                            smtplib.SMTP_SSL(smtp_host, smtp_port, timeout=30, context=ssl_ctx)
                        )
                        active_server_ref[0] = srv
                else:
                    if smtplib.SMTP is _ORIG_SMTP:
                        raw_srv = smtplib.SMTP(timeout=30)
                        active_server_ref[0] = raw_srv
                        raw_srv.connect(smtp_host, smtp_port)
                        srv = stack.enter_context(raw_srv)
                    else:
                        srv = stack.enter_context(smtplib.SMTP(smtp_host, smtp_port, timeout=30))
                        active_server_ref[0] = srv
                    srv.ehlo()
                    if smtp_sec == "starttls":
                        srv.starttls(context=ssl_ctx)
                        srv.ehlo()
                if smtp_user:
                    srv.login(smtp_user, smtp_password)
                return srv

            srv = _run_with_cancel_watcher(
                cancel_event,
                _abort_active,
                _connect_and_login,
                cancel_msg="Email sending cancelled",
            )
        except Exception:
            active_server_ref[0] = None
            try:
                stack.close()
            except Exception as exc:
                logger.debug("Ошибка закрытия стека SMTP-сессии при сбое: %s", exc)
            raise
        session_stack = stack
        server = srv
        return srv

    def _wait_retry_delay(delay_sec):
        if cancel_event is not None:
            if cancel_event.wait(delay_sec):
                raise EmailCancelledError("Email sending cancelled")
        else:
            time.sleep(delay_sec)

    with trace_action(
        logger,
        "email.send",
        host=smtp_host,
        port=smtp_port,
        security=smtp_sec,
        files=len(file_paths),
        batches=total_batches,
        to=email_to,
    ) as tr_mail:
        try:
            for idx, batch in enumerate(batches, start=1):
                if cancel_event is not None and cancel_event.is_set():
                    tr_mail.cancel()
                    raise EmailCancelledError("Email sending cancelled")
                subj = f"{base_subject} ({idx}/{total_batches})" if total_batches > 1 else base_subject
                msg = _build_email_message(email_from, email_to, subj, batch, app_name, app_version)
                if progress_callback:
                    pct = 50 + int(45 * (idx - 1) / max(1, total_batches))
                    progress_callback(pct, tr("converter.progress_email_send", email=email_to))

                max_attempts = len(_SMTP_RETRY_DELAYS) + 1
                for attempt in range(max_attempts):
                    if cancel_event is not None and cancel_event.is_set():
                        tr_mail.cancel()
                        raise EmailCancelledError("Email sending cancelled")
                    try:
                        if server is None:
                            _open_session()
                        if cancel_event is not None and cancel_event.is_set():
                            tr_mail.cancel()
                            raise EmailCancelledError("Email sending cancelled")
                        _run_with_cancel_watcher(
                            cancel_event,
                            _abort_active,
                            lambda m=msg: server.send_message(m),
                            cancel_msg="Email sending cancelled",
                        )
                        sent_files.extend(batch)
                        tr_mail.step("batch_sent", batch=idx, files=len(batch))
                        break
                    except EmailCancelledError:
                        tr_mail.cancel()
                        raise
                    except Exception as exc:
                        active_server_ref[0] = None
                        _close_session()
                        if cancel_event is not None and cancel_event.is_set():
                            tr_mail.cancel()
                            raise EmailCancelledError("Email sending cancelled") from None
                        if _is_retryable_smtp_error(exc) and attempt < len(_SMTP_RETRY_DELAYS):
                            delay = _SMTP_RETRY_DELAYS[attempt]
                            logger.warning(
                                "Временный сбой SMTP на батче %d/%d (%s), повтор через %.1fs",
                                idx,
                                total_batches,
                                exc,
                                delay,
                            )
                            _wait_retry_delay(delay)
                            continue
                        if sent_files:
                            remaining = [fp for b in batches[idx - 1 :] for fp in b]
                            raise EmailPartialDeliveryError(
                                f"Отправлено файлов: {len(sent_files)}, не доставлено: {len(remaining)} ({exc})",
                                sent_files=sent_files,
                                remaining_files=remaining,
                                original_error=exc,
                            ) from exc
                        raise
            tr_mail.set(sent=len(sent_files))
        finally:
            _close_session()

    if progress_callback:
        progress_callback(100, tr("converter.progress_email_done"))


def send_test_email(app_settings, app_name, app_version, *, cancel_event=None, timeout=10):
    """Отправляет короткое тестовое письмо для проверки параметров SMTP."""
    if cancel_event is not None and cancel_event.is_set():
        raise EmailCancelledError("Email test cancelled")
    if not is_smtp_configured(app_settings):
        raise ValueError(tr("settings.email_test_incomplete"))

    smtp_host = app_settings.get("smtp_host", "").strip()
    smtp_port = int(str(app_settings.get("smtp_port", "465")).strip())
    smtp_sec = _normalize_smtp_security(app_settings.get("smtp_security", "ssl"))
    smtp_user = app_settings.get("smtp_user", "").strip()
    smtp_password = app_settings.get("smtp_password", "")
    email_from = (app_settings.get("email_from", "") or smtp_user).strip()
    email_to = app_settings.get("email_to", "").strip()

    if smtp_sec == "none" and smtp_user:
        if not _is_insecure_smtp_auth_allowed(app_settings):
            raise ValueError(
                "SMTP-авторизация без шифрования (smtp_security='none') запрещена. "
                "Включите SSL/STARTTLS или явно разрешите allow_insecure_smtp_auth."
            )
        logger.warning(
            "SMTP-авторизация для %s:%s выполняется без шифрования (smtp_security='none')",
            smtp_host,
            smtp_port,
        )

    msg = EmailMessage()
    msg["Subject"] = _validate_email_header_value("Subject", tr("settings.email_test_subject", app=app_name))
    msg["From"] = _validate_email_header_value("From", email_from)
    msg["To"] = _validate_email_header_value("To", email_to)
    msg.set_content(
        tr(
            "settings.email_test_body",
            app=app_name,
            ver=app_version,
            host=smtp_host,
            port=smtp_port,
        )
    )

    def _dispatch(server):
        if cancel_event is not None and cancel_event.is_set():
            raise EmailCancelledError("Email test cancelled")
        if smtp_user:
            server.login(smtp_user, smtp_password)
        if cancel_event is not None and cancel_event.is_set():
            raise EmailCancelledError("Email test cancelled")
        server.send_message(msg)

    def _run_with_cancel_watcher(server, fn):
        if cancel_event is None:
            return fn(server)
        done_ev = threading.Event()

        def _watch():
            while not done_ev.is_set():
                if cancel_event.wait(0.05):
                    sock = getattr(server, "sock", None)
                    if sock is not None:
                        try:
                            sock.close()
                        except OSError:
                            pass
                    return

        watcher = threading.Thread(target=_watch, name="SmtpCancelWatcher", daemon=True)
        watcher.start()
        try:
            return fn(server)
        except OSError:
            if cancel_event.is_set():
                raise EmailCancelledError("Email test cancelled") from None
            raise
        finally:
            done_ev.set()
            watcher.join(timeout=0.5)

    eff_timeout = max(1, int(timeout or 10))
    ssl_ctx = _build_ssl_context() if smtp_sec in ("ssl", "starttls") else None
    if smtp_sec == "ssl":
        with smtplib.SMTP_SSL(smtp_host, smtp_port, timeout=eff_timeout, context=ssl_ctx) as server:
            _run_with_cancel_watcher(server, _dispatch)
    else:
        with smtplib.SMTP(smtp_host, smtp_port, timeout=eff_timeout) as server:
            def _plain_dispatch(srv):
                srv.ehlo()
                if smtp_sec == "starttls":
                    srv.starttls(context=ssl_ctx)
                    srv.ehlo()
                _dispatch(srv)

            _run_with_cancel_watcher(server, _plain_dispatch)
