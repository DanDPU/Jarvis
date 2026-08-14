"""Inbound SMS webhook: approve or dismiss incident fixes by texting back.

Twilio POSTs here when the user replies to a Jarvis alert. Because a text
reply can trigger shell-command execution, this endpoint is deliberately
paranoid:

- Requests must carry a valid X-Twilio-Signature for the configured public
  webhook URL. No public URL configured -> every request is rejected (fail
  closed). SMS_ALLOW_UNSIGNED=true skips this for local development only.
- Only messages from USER_PHONE_NUMBER are acted on; anything else gets no
  reply at all (no information leak to strangers).
- Approval runs only the exact command stored on an *open* incident --
  the reply can never introduce a new command to execute.
"""
from __future__ import annotations

import logging

from jarvis.approvals import ApprovalHandler
from jarvis.config import Config
from jarvis.storage import Storage

logger = logging.getLogger("jarvis.sms")


def create_app(config: Config, storage: Storage, channel):
    """Build the Flask app. Imports are local so the module stays importable
    (for parse/handler tests) without Flask installed."""
    from flask import Flask, request
    from twilio.request_validator import RequestValidator
    from twilio.twiml.messaging_response import MessagingResponse

    app = Flask("jarvis-sms")
    handler = ApprovalHandler(storage, channel)
    validator = RequestValidator(config.twilio_auth_token or "")

    if config.sms_allow_unsigned:
        logger.warning(
            "SMS_ALLOW_UNSIGNED is enabled: webhook signature validation is OFF. "
            "Never run this way outside local development."
        )

    def request_is_authentic() -> bool:
        if config.sms_allow_unsigned:
            return True
        if not config.sms_webhook_public_url or not config.twilio_auth_token:
            logger.error(
                "Rejecting webhook request: SMS_WEBHOOK_PUBLIC_URL/TWILIO_AUTH_TOKEN "
                "not configured, failing closed."
            )
            return False
        signature = request.headers.get("X-Twilio-Signature", "")
        return validator.validate(config.sms_webhook_public_url, request.form, signature)

    @app.get("/health")
    def health():
        return {"status": "ok"}

    @app.post("/sms")
    def sms():
        if not request_is_authentic():
            return "Forbidden", 403
        reply = handler.handle(request.form.get("From", ""), request.form.get("Body", ""))
        response = MessagingResponse()
        if reply:
            response.message(reply)
        return str(response), 200, {"Content-Type": "application/xml"}

    return app


def run_sms_server(config: Config, storage: Storage, channel) -> None:
    from waitress import serve

    app = create_app(config, storage, channel)
    logger.info("SMS webhook listening on %s:%s", config.sms_webhook_host, config.sms_webhook_port)
    serve(app, host=config.sms_webhook_host, port=config.sms_webhook_port)
