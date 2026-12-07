"""The e-mail that carries a code.

Uses its own SIGNIN_SMTP_* settings rather than Gramps' EMAIL_*. Setting those
would also switch on Gramps' public "Lost password?" mails, which anybody could
trigger until the day's quota was gone.
"""

import smtplib
from email.message import EmailMessage
from email.utils import formatdate, make_msgid, parseaddr

TEXT = """Your code for Our Family Tree is:

    {code}

Type it into the page where you asked for it. It works for 10 minutes.

If you didn't ask for a code, you can ignore this email.

Need help? Just reply to this email and Chris will get it.
"""

HTML = """<!doctype html><html lang="en"><body style="margin:0;background:#ffffff;color:#13263c;font:18px/1.5 Verdana,Arial,sans-serif">
<div style="max-width:30em;padding:24px">
<p style="margin:0 0 12px">Your code for <b>Our Family Tree</b> is:</p>
<p style="margin:0 0 16px;font:bold 40px/1.2 Arial,sans-serif;letter-spacing:6px;color:#0e3560">{code}</p>
<p style="margin:0 0 16px">Type it into the page where you asked for it. It works for 10 minutes.</p>
<p style="margin:0 0 16px;color:#4a5d73">If you didn&rsquo;t ask for a code, you can ignore this email.</p>
<p style="margin:0;color:#4a5d73">Need help? Just reply to this email and Chris will get it.</p>
</div></body></html>
"""


def build(config, to: str, code: str) -> EmailMessage:
    """Return the message."""
    sender = config["SIGNIN_FROM"]
    msg = EmailMessage()
    msg["Subject"] = f"{code} is your family tree code"
    msg["From"] = sender
    msg["To"] = to
    if config.get("SIGNIN_REPLY_TO"):
        msg["Reply-To"] = config["SIGNIN_REPLY_TO"]
    msg["Date"] = formatdate()
    msg["Message-ID"] = make_msgid(domain=parseaddr(sender)[1].rpartition("@")[2])
    msg["Auto-Submitted"] = "auto-generated"
    msg.set_content(TEXT.format(code=code))
    msg.add_alternative(HTML.format(code=code), subtype="html")
    return msg


def send(config, to: str, code: str) -> None:
    """Send the message. Raises on any failure."""
    host, port = config["SIGNIN_SMTP_HOST"], int(config.get("SIGNIN_SMTP_PORT", 465))
    # Plaintext exists only for the local test's mail catcher.
    plain = config.get("SIGNIN_SMTP_PLAINTEXT_FOR_TESTS") is True
    connect = smtplib.SMTP if plain else smtplib.SMTP_SSL
    with connect(host, port, timeout=15) as smtp:
        if config.get("SIGNIN_SMTP_USER"):
            smtp.login(config["SIGNIN_SMTP_USER"], config["SIGNIN_SMTP_PASSWORD"])
        smtp.send_message(build(config, to, code))
